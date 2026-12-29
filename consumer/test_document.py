"""Exercise the reviewed-page host without running binaries or models."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from consumer.document import _padded_crop, _worker_digest, run_page
from consumer.permit import PagePermit


VISION, REVCITY = "apple_vision", "revcity"
FULL = (0, 0, 10000, 10000)
FRACTIONAL = (1251, 1667, 6250, 6666)
TEXT = "  Synthetic\tline é\n"
PIN = "0123456789ABCDEF" * 4


def region(id_, kind="print", bbox=FULL, origin="detected"):
    return dict(id=id_, kind=kind, bbox=list(bbox), origin=origin)


def reply(status="text", text=TEXT):
    return json.dumps(dict(version=1, status=status, text=text)).encode() + b"\n"


class DocumentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.planner, self.recognizer = root / "plan", root / "recognize"
        self.workers = {engine: root / engine for engine in (VISION, REVCITY)}
        for engine, path in self.workers.items():
            path.write_bytes(f"#!/bin/sh\n# {engine}\n".encode())
            path.chmod(0o700)
        self.calls = []
        self.events = []
        self.requests = []
        self.stale = False
        self.responses = {VISION: reply(), REVCITY: reply("no_text", None)}
        invoke = patch("consumer.host.invoke", side_effect=self.dispatch)
        self.invoke = invoke.start()
        self.addCleanup(invoke.stop)
        verifier = patch("consumer.document.verify_revcity", side_effect=self.verify)
        self.verifier = verifier.start()
        self.addCleanup(verifier.stop)

    def verify(self, worker, pin, *, permit):
        self.assertIsInstance(permit, PagePermit)
        self.assertEqual(Path(worker), self.workers[REVCITY])
        self.assertEqual(pin, PIN.lower())
        self.events.append("verify")
        return True

    def dispatch(self, argv, data, limit, timeout=5, *, permit=None, disconnect=False):
        self.assertIsInstance(permit, PagePermit)
        # Model admission, not IO or process cleanup (covered by host tests).
        with permit.authorized():
            pass
        if Path(argv[0]) == self.planner:
            self.assertIs(disconnect, False)
            if argv[1:] == ["--version"]:
                return b"inkroute 0.1.0\n"
            self.assertEqual(argv[1:], ["plan"])
            request = json.loads(data)
            self.requests.append(request)
            routes = {"print": ("recognize", [VISION]),
                      "cursive_line": ("recognize", [REVCITY]),
                      "unknown_line": ("compare", [VISION, REVCITY]),
                      "mixed": ("segment", []), "non_text": ("skip", [])}
            steps = []
            for item in request["regions"]:
                action, engines = routes[item["kind"]]
                missing = [engine for engine in engines if engine not in request["available"]]
                steps.append(dict(region=item, action="manual" if missing else action,
                                  engines=[] if missing else engines, missing=missing))
            return json.dumps(dict(version=1, policy="local-lines-v1", review_required=True,
                                   page=request["page"] + self.stale, steps=steps)).encode()

        self.assertEqual(Path(argv[0]), self.recognizer)
        self.assertIs(disconnect, True)
        self.assertEqual(len(argv), 12)
        self.assertEqual(argv[-1], "--cancel-on-disconnect")
        flags = dict(zip(argv[1:-1:2], argv[2:-1:2]))
        self.assertEqual(set(flags),
                         {"--worker", "--width", "--height", "--timeout-ms", "--parent-pid"})
        self.assertEqual(flags["--parent-pid"], str(os.getpid()))
        self.assertEqual(flags["--timeout-ms"], "90000")
        self.assertGreater(timeout, 90)
        self.assertGreater(limit, 0)
        worker = Path(flags["--worker"])
        self.assertEqual(worker, self.workers[worker.name])
        self.calls.append((worker.name, int(flags["--width"]), int(flags["--height"]), data))
        self.events.append(worker.name)
        response = self.responses[worker.name]
        if isinstance(response, Exception):
            raise response
        return response

    def fixture_args(self, regions, **changes):
        args = dict(planner=self.planner, recognizer=str(self.recognizer), workers=self.workers,
                    page=7, width=8, height=6, pixels=bytes(range(48)), regions=regions,
                    revcity_pin=PIN)
        args.update(changes)
        return args

    @staticmethod
    def fixture_permit(args):
        return PagePermit(**{key: value for key, value in args.items()
                             if key not in ("enabled", "permit")})

    def run_fixture(self, regions, **changes):
        args = self.fixture_args(regions, **changes)
        args.setdefault("enabled", True)
        if "permit" not in args:
            args["permit"] = self.fixture_permit(args)
        return run_page(**args)

    def test_order_provenance_and_identical_inward_crops(self):
        regions = [region("a", "unknown_line", FRACTIONAL), region("b", origin="manual")]
        permit = self.fixture_permit(self.fixture_args(regions))
        report = self.run_fixture(regions, permit=permit)
        for call in self.invoke.call_args_list + self.verifier.call_args_list:
            self.assertIs(call.kwargs["permit"], permit)
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertEqual({key: value for key, value in report.items() if key != "steps"},
                         dict(version=1, policy="local-lines-v1", review_required=True, page=7,
                              width=8, height=6, page_sha256=sha256(bytes(range(48))).hexdigest()))
        compare, recognize = report["steps"]
        source_regions = [{key: val for key, val in item.items() if key != "origin"}
                          for item in regions]
        self.assertEqual(self.requests[0]["regions"], source_regions)
        self.assertCountEqual(self.requests[0]["available"], self.workers)
        self.assertEqual([step["region"] for step in report["steps"]], source_regions)
        self.assertEqual([step["origin"] for step in report["steps"]], ["detected", "manual"])
        self.assertEqual((compare["action"], compare["engines"], compare["missing"]),
                         ("compare", [VISION, REVCITY], []))
        self.assertEqual((recognize["action"], recognize["engines"], recognize["missing"]),
                         ("recognize", [VISION], []))

        # On the 8×6 page the fractional rectangle contains exactly these pixels.
        white = b"\xff" * 12
        padded = white * 28 + white + bytes(range(18, 22)) + white
        padded += white + bytes(range(26, 30)) + white + white * 28
        self.assertEqual(self.calls[:2], [(VISION, 28, 26, padded), (REVCITY, 28, 26, padded)])
        self.assertEqual([(e, w, h) for e, w, h, _ in self.calls],
                         [(VISION, 28, 26), (REVCITY, 28, 26), (VISION, 32, 30)])
        self.assertEqual(compare["pixel_bounds"], [2, 2, 4, 2])
        self.assertEqual(compare["padding"], 12)
        self.assertEqual(compare["crop_sha256"], sha256(padded).hexdigest())
        expected = [dict(engine=engine, status=status, text=text,
                         worker_sha256=sha256(self.workers[engine].read_bytes()).hexdigest(),
                         runtime_sha256=PIN.lower() if engine == REVCITY else None)
                    for engine, status, text in [(VISION, "text", TEXT), (REVCITY, "no_text", None)]]
        self.assertEqual(compare["attempts"], expected)
        self.assertEqual(recognize["attempts"], expected[:1])
        self.assertNotIn(str(self.planner.parent), json.dumps(report))

    def test_verification_brackets_each_attempt_even_without_text(self):
        self.responses[REVCITY] = TimeoutError()
        report = self.run_fixture([region("a", "unknown_line"), region("b", "cursive_line"),
                                   region("c")])
        self.assertEqual(self.events, [VISION, "verify", REVCITY, "verify",
                                       "verify", REVCITY, "verify", VISION])
        for step in report["steps"][:2]:
            attempt = step["attempts"][-1]
            self.assertEqual((attempt["status"], attempt["runtime_sha256"]),
                             ("failed", PIN.lower()))

    def test_missing_or_bad_pin_refuses_before_planning(self):
        class PinSubclass(str):
            pass

        rows = [region("a"), region("b", "unknown_line")]
        with patch.dict(os.environ, {"INKROUTE_REVCITY_PIN": PIN}):
            args = self.fixture_args(rows)
            args.pop("revcity_pin")
            self.assertIsNone(run_page(**args, enabled=True, permit=self.fixture_permit(args)))
        for pin in (None, True, PIN.encode(), PinSubclass(PIN), PIN[:-1], PIN + "\n",
                    " " + PIN[1:], "g" + PIN[1:], "０" + PIN[1:]):
            with self.subTest(pin=pin):
                self.assertIsNone(self.run_fixture(rows, revcity_pin=pin))
        self.invoke.assert_not_called()
        self.verifier.assert_not_called()

    def test_invalid_verification_discards_the_page_and_stops(self):
        rows = [region("a", "unknown_line"), region("b", "cursive_line"), region("c")]
        for index, (result, dispatched) in enumerate([
            (False, [VISION]), (1, [VISION, REVCITY]),
            (None, [VISION, REVCITY]), ("true", [VISION, REVCITY, REVCITY]),
        ]):
            with self.subTest(check=index, result=result):
                self.calls.clear()
                self.verifier.reset_mock()
                self.verifier.side_effect = [True] * index + [result]
                self.assertIsNone(self.run_fixture(rows))
                self.assertEqual([item[0] for item in self.calls], dispatched)
                self.assertEqual(self.verifier.call_count, index + 1)

        self.verifier.side_effect = self.verify
        self.calls.clear()
        self.assertIsNotNone(self.run_fixture([region("a", "cursive_line")]))
        self.assertEqual([item[0] for item in self.calls], [REVCITY])

    def test_changes_during_verification_discard_the_page(self):
        for check in (1, 2):
            for target in ("region", "worker mapping", REVCITY, VISION):
                with self.subTest(check=check, target=target):
                    rows = [region("a", "unknown_line"), region("b")]
                    workers = self.workers.copy()
                    self.events.clear()
                    self.verifier.reset_mock()

                    def edit_during_verify(worker, pin, *, permit):
                        self.verify(worker, pin, permit=permit)
                        if self.verifier.call_count == check:
                            if target == "region":
                                rows[0]["origin"] = "manual"
                            elif target == "worker mapping":
                                workers.pop(VISION)
                            else:
                                self.workers[target].write_bytes(b"# modified launcher\n")
                        return True

                    self.verifier.side_effect = edit_during_verify
                    try:
                        self.assertIsNone(self.run_fixture(rows, workers=workers))
                        self.assertEqual(self.events, [VISION, "verify"] +
                                         ([REVCITY, "verify"] if check == 2 else []))
                    finally:
                        if target in self.workers:
                            self.workers[target].write_bytes(f"#!/bin/sh\n# {target}\n".encode())

    def test_launcher_edit_during_ocr_discards_even_the_last_attempt(self):
        for engine, kind in ((VISION, "print"), (REVCITY, "cursive_line")):
            with self.subTest(engine=engine):
                self.events.clear()

                def edit_during_ocr(argv, *args, **kwargs):
                    response = self.dispatch(argv, *args, **kwargs)
                    if Path(argv[0]) == self.recognizer:
                        self.workers[engine].write_bytes(b"# modified launcher\n")
                    return response

                self.invoke.side_effect = edit_during_ocr
                self.assertIsNone(self.run_fixture([region("a", kind)]))
                self.assertEqual(self.events, [engine] if engine == VISION else
                                 ["verify", REVCITY, "verify"])

    def test_launcher_edit_between_attempts_prevents_next_dispatch(self):
        for engine, kind in ((VISION, "print"), (REVCITY, "cursive_line")):
            with self.subTest(engine=engine):
                self.calls.clear()

                def edit_on_next_crop(*args):
                    if self.calls:
                        self.workers[engine].write_bytes(b"# modified launcher\n")
                    return _padded_crop(*args)

                with patch("consumer.document._padded_crop", side_effect=edit_on_next_crop):
                    self.assertIsNone(self.run_fixture([region("a", kind), region("b", kind)]))
                self.assertEqual([item[0] for item in self.calls], [engine])

    def test_manual_skip_and_segment_do_not_dispatch(self):
        report = self.run_fixture([region("a", "unknown_line"), region("b", "non_text"),
                                   region("c", "mixed")], workers={VISION: self.workers[VISION]},
                                  revcity_pin=None)
        self.assertEqual([(s["action"], s["engines"], s["missing"], s["attempts"])
                          for s in report["steps"]],
                         [("manual", [], [REVCITY], []), ("skip", [], [], []), ("segment", [], [], [])])
        self.assertEqual(self.calls, [])
        self.verifier.assert_not_called()

    def test_credential_free_smoke(self):
        rows = [region("printed"), region("script", "unknown_line"),
                region("filing", origin="manual")]
        # No pin, runtime or external OCR service. The mocked CLI provides the
        # same typed reports on platforms with and without a Vision launcher.
        for available in (False, True):
            with self.subTest(vision=available):
                workers = {VISION: self.workers[VISION]} if available else {}
                with patch("consumer.host.subprocess.Popen",
                           side_effect=AssertionError("smoke must not launch a process")):
                    report = self.run_fixture(rows, workers=workers, revcity_pin=None)
                self.assertTrue(report["review_required"])
                self.assertEqual([step["action"] for step in report["steps"]],
                                 ["recognize", "manual", "recognize"] if available
                                 else ["manual"] * 3)
                attempts = [a for step in report["steps"] for a in step["attempts"]]
                self.assertEqual([(a["engine"], a["text"], a["runtime_sha256"])
                                  for a in attempts], [(VISION, TEXT, None)] * (2 * available))
        self.verifier.assert_not_called()

    def test_missing_revcity_launcher_is_fatal_only_when_planned(self):
        self.workers[REVCITY].unlink()
        self.assertIsNone(self.run_fixture([region("a", "cursive_line"), region("b")]))
        self.assertEqual(self.calls, [])
        step, = self.run_fixture([region("a")], revcity_pin=None)["steps"]
        self.assertEqual(step["attempts"][0]["status"], "text")
        step, = self.run_fixture([region("a", "unknown_line")], revcity_pin=None,
                                 workers={REVCITY: self.workers[REVCITY]})["steps"]
        self.assertEqual((step["action"], step["missing"], step["attempts"]),
                         ("manual", [VISION], []))
        self.assertEqual([item[0] for item in self.calls], [VISION])
        self.verifier.assert_not_called()

    def test_failed_comparison_is_not_retried_or_substituted(self):
        self.responses[VISION] = TimeoutError()
        self.responses[REVCITY] = reply()
        step, = self.run_fixture([region("a", "unknown_line")])["steps"]
        self.assertEqual([call[0] for call in self.calls], [VISION, REVCITY])
        self.assertEqual([(a["engine"], a["status"], a["text"]) for a in step["attempts"]],
                         [(VISION, "failed", None), (REVCITY, "text", TEXT)])

    def test_revcity_busy_does_not_block_other_page_or_vision(self):
        entered, release = Event(), Event()

        def hold_revcity(argv, *args, **kwargs):
            response = self.dispatch(argv, *args, **kwargs)
            if (Path(argv[0]) == self.recognizer
                    and argv[argv.index("--worker") + 1] == str(self.workers[REVCITY])):
                entered.set()
                self.assertTrue(release.wait(5), "RevCity test attempt was not released")
            return response

        self.invoke.side_effect = hold_revcity
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.run_fixture, [region("a", "cursive_line")])
            try:
                self.assertTrue(entered.wait(5), "RevCity test attempt did not start")
                second = pool.submit(self.run_fixture, [region("b", "unknown_line")], page=8)
                step, = second.result(timeout=2)["steps"]
                self.assertEqual(step["engines"], [VISION, REVCITY])
                self.assertEqual([(a["engine"], a["status"], a["text"]) for a in step["attempts"]],
                                 [(VISION, "text", TEXT), (REVCITY, "unavailable", None)])
                self.assertIsNone(step["attempts"][1]["runtime_sha256"])
                self.assertEqual(self.verifier.call_count, 1)
            finally:
                release.set()
            step, = first.result(timeout=5)["steps"]
            self.assertEqual(step["attempts"][0]["status"], "no_text")
        step, = self.run_fixture([region("c", "cursive_line")])["steps"]
        self.assertEqual(step["attempts"][0]["status"], "no_text")
        self.assertEqual([call[0] for call in self.calls], [REVCITY, VISION, REVCITY])
        self.assertEqual(self.verifier.call_count, 4)

    def test_revcity_gate_releases_on_unexpected_exception(self):
        rows = [region("a", "cursive_line")]
        self.responses[REVCITY] = RuntimeError("synthetic invocation error")
        with self.assertRaisesRegex(RuntimeError, "synthetic invocation error"):
            self.run_fixture(rows)
        self.responses[REVCITY] = reply("no_text", None)
        step, = self.run_fixture(rows)["steps"]
        self.assertEqual(step["attempts"][0]["status"], "no_text")
        self.assertEqual([call[0] for call in self.calls], [REVCITY, REVCITY])

    def test_only_revcity_checks_padded_aspect_ratio_in_both_orientations(self):
        for width, height in ((376, 1), (1, 376), (377, 1), (1, 377)):
            with self.subTest(width=width, height=height):
                self.calls.clear()
                self.verifier.reset_mock()
                admitted = max(width, height) == 376
                step, = self.run_fixture([region("a", "unknown_line")], width=width,
                                         height=height, pixels=bytes(width * height))["steps"]
                self.assertEqual(step["action"], "compare")
                self.assertEqual([(a["engine"], a["status"], a["text"]) for a in step["attempts"]],
                                 [(VISION, "text", TEXT),
                                  (REVCITY, "no_text" if admitted else "unavailable", None)])
                self.assertEqual([(e, w, h) for e, w, h, _ in self.calls],
                                 [(e, width + 24, height + 24)
                                  for e in ([VISION, REVCITY] if admitted else [VISION])])
                self.assertEqual(self.verifier.call_count, 2 if admitted else 0)
                self.assertEqual(step["attempts"][1]["runtime_sha256"],
                                 PIN.lower() if admitted else None)
                if admitted:
                    self.assertEqual(self.calls[0][3], self.calls[1][3])

    def test_revcity_aspect_refusal_does_not_fall_back(self):
        step, = self.run_fixture([region("a", "cursive_line")], width=377, height=1,
                                 pixels=bytes(377))["steps"]
        self.assertEqual([(a["engine"], a["status"], a["text"]) for a in step["attempts"]],
                         [(REVCITY, "unavailable", None)])
        self.assertEqual(self.calls, [])
        self.verifier.assert_not_called()
        self.assertIsNone(step["attempts"][0]["runtime_sha256"])

    def test_unreadable_launcher_is_not_dispatched(self):
        self.workers[VISION].unlink()
        step, = self.run_fixture([region("a", "unknown_line")])["steps"]
        self.assertEqual([call[0] for call in self.calls], [REVCITY])
        self.assertEqual(step["attempts"][0], dict(engine=VISION, status="unavailable", text=None,
                                                  worker_sha256=None, runtime_sha256=None))

    def test_lost_execute_permission_discards_page(self):
        def revoke_execute(argv, *args, **kwargs):
            response = self.dispatch(argv, *args, **kwargs)
            if Path(argv[0]) == self.recognizer:
                self.workers[VISION].chmod(0o600)
            return response

        self.invoke.side_effect = revoke_execute
        self.assertIsNone(self.run_fixture([region("a"), region("b")]))
        self.assertEqual(self.events, [VISION])

    def test_sparse_oversized_launcher_is_not_dispatched(self):
        with self.workers[VISION].open("r+b") as launcher:
            launcher.truncate(64 * 1024 * 1024 + 1)
        step, = self.run_fixture([region("a", "unknown_line")])["steps"]
        self.assertEqual([call[0] for call in self.calls], [REVCITY])
        self.assertEqual(step["attempts"][0], dict(engine=VISION, status="unavailable", text=None,
                                                  worker_sha256=None, runtime_sha256=None))

    def test_invalid_responses_never_surface_text(self):
        good = b'{"version":1,"status":"text","text":"partial"}\n'
        for invalid in (good[:-4], good.replace(b":1", b":2"), good.replace(b":1", b":true"),
                        b'{"version":1,' + good[1:], b'{"extra":0,' + good[1:],
                        reply("no_text", "partial"), reply("text", None), reply("unknown", None)):
            with self.subTest(invalid=invalid):
                self.responses[VISION] = invalid
                step, = self.run_fixture([region("a")])["steps"]
                attempt, = step["attempts"]
                self.assertEqual((attempt["status"], attempt["text"]), ("malformed", None))

    def test_opt_in_is_explicit(self):
        args = self.fixture_args([region("a")])
        self.assertIsNone(run_page(**args, permit=self.fixture_permit(args)))
        self.assertIsNone(run_page(**args, enabled=1, permit=self.fixture_permit(args)))
        self.invoke.assert_not_called()

    def test_missing_mismatched_or_revoked_permit_refuses_before_probe(self):
        rows = [region("a")]
        args = self.fixture_args(rows)
        revoked = self.fixture_permit(args)
        revoked.revoke()
        wrong_page = self.fixture_permit(dict(args, page=args["page"] + 1))
        self.assertIsNone(run_page(**args, enabled=True))
        for permit in (None, object(), wrong_page, revoked):
            with self.subTest(permit=permit):
                self.assertIsNone(self.run_fixture(rows, permit=permit))
        self.invoke.assert_not_called()
        self.verifier.assert_not_called()

    def test_claimed_permit_cannot_be_reused(self):
        rows = [region("a")]
        permit = self.fixture_permit(self.fixture_args(rows))
        self.assertIsNotNone(self.run_fixture(rows, permit=permit))
        self.invoke.reset_mock()
        self.assertIsNone(self.run_fixture(rows, permit=permit))
        self.invoke.assert_not_called()

    def test_inflight_claim_and_revocation_are_isolated_from_another_page(self):
        rows = [region("a"), region("later")]
        permit = self.fixture_permit(self.fixture_args(rows))
        entered, release = Event(), Event()

        def hold_first_ocr(argv, *args, **kwargs):
            response = self.dispatch(argv, *args, **kwargs)
            if Path(argv[0]) == self.recognizer and kwargs["permit"] is permit:
                entered.set()
                self.assertTrue(release.wait(5), "OCR test attempt was not released")
                if permit.revoked():
                    raise PermissionError("revoked during OCR")
            return response

        self.invoke.side_effect = hold_first_ocr
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.run_fixture, rows, permit=permit)
            try:
                self.assertTrue(entered.wait(5), "first OCR attempt did not start")
                reused = pool.submit(self.run_fixture, rows, permit=permit)
                self.assertIsNone(reused.result(timeout=5))
                permit.revoke()
                separate = pool.submit(self.run_fixture, [region("independent")], page=8)
                step, = separate.result(timeout=5)["steps"]
                self.assertEqual(step["attempts"][0]["text"], TEXT)
            finally:
                release.set()
            self.assertIsNone(first.result(timeout=5))
        self.assertEqual([request["page"] for request in self.requests], [7, 8])
        self.assertEqual(self.events, [VISION, VISION])

    def test_revocation_during_dispatch_discards_page_and_stops(self):
        rows = [region("first"), region("compare", "unknown_line"), region("later")]
        trace = ["--version", "plan", VISION, VISION, "pre-verify", REVCITY, "post-verify"]
        # The first Vision result is complete before any attempt-level cancellation.
        for stop in (1, 2, 4, 5, 6, 7):
            with self.subTest(stage=trace[stop - 1]):
                seen = []
                permit = self.fixture_permit(self.fixture_args(rows))

                def observe(stage, forwarded):
                    self.assertIs(forwarded, permit)
                    seen.append(stage)
                    if len(seen) == stop:
                        permit.revoke()

                def dispatch(argv, *args, **kwargs):
                    result = self.dispatch(argv, *args, **kwargs)
                    stage = (argv[1] if Path(argv[0]) == self.planner
                             else Path(argv[2]).name)
                    observe(stage, kwargs["permit"])
                    return result

                def verify(worker, pin, *, permit):
                    result = self.verify(worker, pin, permit=permit)
                    observe("post-verify" if seen[-1] == REVCITY else "pre-verify", permit)
                    return result

                self.invoke.side_effect = dispatch
                self.verifier.side_effect = verify
                self.assertIsNone(self.run_fixture(rows, permit=permit))
                self.assertTrue(permit.revoked())
                self.assertEqual(seen, trace[:stop])

                if stop >= 5:
                    self.invoke.side_effect = self.dispatch
                    self.verifier.side_effect = self.verify
                    step, = self.run_fixture([region("fresh", "cursive_line")])["steps"]
                    self.assertEqual(step["attempts"][0]["status"], "no_text")

    def test_revcity_cancel_error_skips_postverification_and_releases_gate(self):
        rows = [region("a", "cursive_line"), region("later")]
        permit = self.fixture_permit(self.fixture_args(rows))

        def cancel_ocr(argv, *args, **kwargs):
            response = self.dispatch(argv, *args, **kwargs)
            if Path(argv[0]) == self.recognizer:
                permit.revoke()
                raise PermissionError("revoked during OCR")
            return response

        self.invoke.side_effect = cancel_ocr
        self.assertIsNone(self.run_fixture(rows, permit=permit))
        self.assertEqual(self.events, ["verify", REVCITY])
        self.invoke.side_effect = self.dispatch
        step, = self.run_fixture([region("fresh", "cursive_line")])["steps"]
        self.assertEqual(step["attempts"][0]["status"], "no_text")
        self.assertEqual(self.events, ["verify", REVCITY, "verify", REVCITY, "verify"])

    def test_revocation_during_launcher_hash_stops_remaining_work(self):
        rows = [region("a", "unknown_line")]
        # Stop during the first baseline hash or the first pre-OCR recheck;
        # neither case may hash the other worker or dispatch OCR after revoke.
        for stop, planner_calls in ((1, 0), (3, 2)):
            with self.subTest(hash_number=stop):
                permit = self.fixture_permit(self.fixture_args(rows))
                self.invoke.reset_mock()

                def revoke_during_hash(path):
                    if digest.call_count == stop:
                        permit.revoke()
                    return _worker_digest(path)

                with patch("consumer.document._worker_digest",
                           side_effect=revoke_during_hash) as digest:
                    self.assertIsNone(self.run_fixture(rows, permit=permit))
                self.assertEqual(digest.call_count, stop)
                self.assertEqual(self.invoke.call_count, planner_calls)
                self.assertEqual(self.calls, [])
                self.verifier.assert_not_called()

    def test_refuses_review_edits_during_planning(self):
        for field in ("bbox", "origin", "regions", "worker path", "worker removal"):
            with self.subTest(field=field):
                regions = [region("a", bbox=FRACTIONAL, origin="manual")]
                workers = self.workers.copy()

                def edit_during_plan(argv, *args, **kwargs):
                    response = self.dispatch(argv, *args, **kwargs)
                    if Path(argv[0]) == self.planner and argv[1] == "plan":
                        if field == "bbox":
                            regions[0]["bbox"][:] = FULL
                        elif field == "origin":
                            regions[0]["origin"] = "detected"
                        elif field == "regions":
                            regions.clear()
                        elif field == "worker path":
                            workers[VISION] = workers[REVCITY]
                        else:
                            workers.pop(VISION)
                    return response

                self.invoke.side_effect = edit_during_plan
                self.assertIsNone(self.run_fixture(regions, workers=workers))
                self.assertEqual(self.calls, [])

    def test_review_change_during_launcher_hash_prevents_dispatch(self):
        workers = self.workers.copy()

        def remove_pin(path):
            workers.pop(VISION)
            return sha256(Path(path).read_bytes()).hexdigest()

        with patch("consumer.document._worker_digest", side_effect=remove_pin):
            self.assertIsNone(self.run_fixture([region("a")], workers=workers))
        self.assertEqual(self.calls, [])

    def test_review_change_during_attempt_stops_dispatch_and_discards_report(self):
        for kind in ("print", "unknown_line"):
            with self.subTest(kind=kind):
                self.calls.clear()
                regions = [region("a", kind)]

                def edit_during_attempt(argv, *args, **kwargs):
                    response = self.dispatch(argv, *args, **kwargs)
                    if Path(argv[0]) == self.recognizer:
                        regions[0]["origin"] = "manual"
                    return response

                self.invoke.side_effect = edit_during_attempt
                self.assertIsNone(self.run_fixture(regions))
                self.assertEqual([call[0] for call in self.calls], [VISION])

    def test_planner_failure_stops_without_retry_or_partial_report(self):
        rows = [region("a", "unknown_line"), region("b")]
        for stage in ("--version", "plan"):
            with self.subTest(stage=stage):
                self.invoke.reset_mock()

                def fail_planner(argv, *args, **kwargs):
                    response = self.dispatch(argv, *args, **kwargs)
                    if argv[1] == stage:
                        raise OSError("synthetic planner failure")
                    return response

                self.invoke.side_effect = fail_planner
                self.assertIsNone(self.run_fixture(rows))
                self.assertEqual([call.args[0][1] for call in self.invoke.call_args_list],
                                 ["--version"] if stage == "--version" else ["--version", "plan"])
                self.assertEqual(self.calls, [])
                self.verifier.assert_not_called()

    def test_rejects_stale_plan_without_dispatch(self):
        self.stale = True
        self.assertIsNone(self.run_fixture([region("a")]))
        self.assertEqual(self.calls, [])

    def test_caps_and_geometry_refuse_the_entire_page(self):
        for label, regions, changes in [
            ("relative worker", [region("a")], dict(workers={VISION: "worker"})),
            ("worker cap", [region("a")], dict(workers={**self.workers, "extra": self.planner})),
            ("bbox length", [region("a", bbox=(*FULL, 0))], {}),
            ("out of page", [region("a", bbox=(1, 0, 10000, 10000))], {}),
            ("short pixels", [region("a")], dict(pixels=b"\0")),
            ("page cap", [region("a")], dict(width=4194305, height=1, pixels=bytes(4194305))),
            ("region cap", [region(str(i), "non_text") for i in range(513)], {}),
            ("attempt cap", [region(str(i), "unknown_line") for i in range(17)], {}),
            ("later collapsed crop", [region("a"), region("b", bbox=(1, 1, 1, 1))], {}),
            ("later oversized padded crop", [region("a", bbox=(0, 0, 5000, 5000)), region("b")],
             dict(width=2048, height=2048, pixels=bytes(4194304))),
        ]:
            with self.subTest(label=label):
                self.assertIsNone(self.run_fixture(regions, **changes))
                self.invoke.assert_not_called()


if __name__ == "__main__":
    unittest.main()
