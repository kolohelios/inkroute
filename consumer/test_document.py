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

from consumer.document import run_page


VISION, REVCITY = "apple_vision", "revcity"
FULL = (0, 0, 10000, 10000)
FRACTIONAL = (1251, 1667, 6250, 6666)
TEXT = "  Synthetic\tline é\n"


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
        self.requests = []
        self.stale = False
        self.responses = {VISION: reply(), REVCITY: reply("no_text", None)}
        invoke = patch("consumer.host.invoke", side_effect=self.dispatch)
        self.invoke = invoke.start()
        self.addCleanup(invoke.stop)

    def dispatch(self, argv, data, limit, timeout=5):
        if Path(argv[0]) == self.planner:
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
        flags = dict(zip(argv[1::2], argv[2::2]))
        self.assertEqual(len(argv), 11)
        self.assertEqual(set(flags),
                         {"--worker", "--width", "--height", "--timeout-ms", "--parent-pid"})
        self.assertEqual(flags["--parent-pid"], str(os.getpid()))
        self.assertEqual(flags["--timeout-ms"], "90000")
        self.assertGreater(timeout, 90)
        self.assertGreater(limit, 0)
        worker = Path(flags["--worker"])
        self.assertEqual(worker, self.workers[worker.name])
        self.calls.append((worker.name, int(flags["--width"]), int(flags["--height"]), data))
        response = self.responses[worker.name]
        if isinstance(response, Exception):
            raise response
        return response

    def run_fixture(self, regions, **changes):
        args = dict(planner=self.planner, recognizer=str(self.recognizer), workers=self.workers,
                    page=7, width=8, height=6, pixels=bytes(range(48)), regions=regions,
                    enabled=True)
        args.update(changes)
        return run_page(**args)

    def test_order_provenance_and_identical_inward_crops(self):
        regions = [region("a", "unknown_line", FRACTIONAL), region("b", origin="manual")]
        report = self.run_fixture(regions)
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
                         worker_sha256=sha256(self.workers[engine].read_bytes()).hexdigest())
                    for engine, status, text in [(VISION, "text", TEXT), (REVCITY, "no_text", None)]]
        self.assertEqual(compare["attempts"], expected)
        self.assertEqual(recognize["attempts"], expected[:1])
        self.assertNotIn(str(self.planner.parent), json.dumps(report))

    def test_manual_skip_and_segment_do_not_dispatch(self):
        report = self.run_fixture([region("a", "unknown_line"), region("b", "non_text"),
                                   region("c", "mixed")], workers={VISION: self.workers[VISION]})
        self.assertEqual([(s["action"], s["engines"], s["missing"], s["attempts"])
                          for s in report["steps"]],
                         [("manual", [], [REVCITY], []), ("skip", [], [], []), ("segment", [], [], [])])
        self.assertEqual(self.calls, [])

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
            finally:
                release.set()
            step, = first.result(timeout=5)["steps"]
            self.assertEqual(step["attempts"][0]["status"], "no_text")
        step, = self.run_fixture([region("c", "cursive_line")])["steps"]
        self.assertEqual(step["attempts"][0]["status"], "no_text")
        self.assertEqual([call[0] for call in self.calls], [REVCITY, VISION, REVCITY])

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
                if admitted:
                    self.assertEqual(self.calls[0][3], self.calls[1][3])

    def test_revcity_aspect_refusal_does_not_fall_back(self):
        step, = self.run_fixture([region("a", "cursive_line")], width=377, height=1,
                                 pixels=bytes(377))["steps"]
        self.assertEqual([(a["engine"], a["status"], a["text"]) for a in step["attempts"]],
                         [(REVCITY, "unavailable", None)])
        self.assertEqual(self.calls, [])

    def test_unreadable_launcher_is_not_dispatched(self):
        self.workers[VISION].unlink()
        step, = self.run_fixture([region("a", "unknown_line")])["steps"]
        self.assertEqual([call[0] for call in self.calls], [REVCITY])
        self.assertEqual(step["attempts"][0], dict(engine=VISION, status="unavailable", text=None,
                                                  worker_sha256=None))

    def test_sparse_oversized_launcher_is_not_dispatched(self):
        with self.workers[VISION].open("r+b") as launcher:
            launcher.truncate(64 * 1024 * 1024 + 1)
        step, = self.run_fixture([region("a", "unknown_line")])["steps"]
        self.assertEqual([call[0] for call in self.calls], [REVCITY])
        self.assertEqual(step["attempts"][0], dict(engine=VISION, status="unavailable", text=None,
                                                  worker_sha256=None))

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
        args = dict(planner=self.planner, recognizer=self.recognizer, workers=self.workers,
                    page=7, width=8, height=6, pixels=bytes(48), regions=[region("a")])
        self.assertIsNone(run_page(**args))
        self.assertIsNone(run_page(**args, enabled=1))
        self.invoke.assert_not_called()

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
