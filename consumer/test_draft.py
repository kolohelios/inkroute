"""Portable draft-page tests: synthetic pixels, no executables or OCR models."""

from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
import unittest
from unittest.mock import patch

from consumer.draft import DraftPermit, draft_page
from consumer.permit import PagePermit


VISION = "apple_vision"
TEXT = "  Synthetic\tline é\n"
WAIT = 10


def layout_reply(width, height, lines=(), status="Scanned", faint=()):
    """Build fixture gaps for top-to-bottom lines on distinct row bands."""
    gaps, above = [], 0
    for x, y, w, h in lines:
        if y > above:
            gaps.append([0, above, width, y - above])
        if x:
            gaps.append([0, y, x, h])
        if x + w < width:
            gaps.append([x + w, y, width - x - w, h])
        above = y + h
    if above < height:
        gaps.append([0, above, width, height - above])
    return dict(status=status, lines=list(lines), uncovered=gaps, faint=list(faint))


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.inputs = dict(page=7, width=13, height=11, pixels=bytes(range(143)),
                           planner="/synthetic-draft/plan", layout="/synthetic-draft/layout",
                           recognizer="/synthetic-draft/recognize", vision="/synthetic-draft/vision")
        self.layout = layout_reply(13, 11, [[2, 1, 8, 2], [7, 9, 6, 2]],
                                   faint=[[7, 9, 6, 2]])
        self.plans, self.crops = [], []
        self.ocr_reply = lambda _: dict(version=1, status="text", text=TEXT)
        self.layout_hook = lambda: None
        invoke = patch("consumer.host.invoke", side_effect=self.dispatch)
        digest = patch("consumer.document._worker_digest", return_value="a" * 64)
        self.invoke = invoke.start()
        self.addCleanup(invoke.stop)
        digest.start()
        self.addCleanup(digest.stop)

    def layout_argv(self):
        args = self.inputs
        return [args["layout"], str(args["width"]), str(args["height"]), "--draft-print"]

    def assert_layout_only(self, invoke):
        invoke.assert_called_once()
        self.assertEqual(invoke.call_args.args[0], self.layout_argv())

    def assert_ocr_dispatch(self, count):
        argv = [call.args[0] for call in self.invoke.call_args_list]
        # A planner version probe is not a planning or recognition attempt.
        version = [self.inputs["planner"], "--version"]
        commands = [[str(args[0]), *args[1:]] for args in argv]
        commands = [args for args in commands if args != version]
        self.assertEqual(commands[:2], [self.layout_argv(), [self.inputs["planner"], "plan"]])
        self.assertEqual([args[0] for args in commands[2:]], [self.inputs["recognizer"]] * count)

    def dispatch(self, argv, data, limit, timeout=5, *, permit=None, disconnect=False):
        stage = str(argv[0])
        args = self.inputs
        self.assertGreater(limit, 0)
        self.assertIsInstance(permit, DraftPermit if stage == args["layout"] else PagePermit)
        with permit.authorized():
            pass  # Emulate admission, but never hold the lock while waiting for IO.
        if stage == args["layout"]:
            self.assertEqual(argv, self.layout_argv())
            self.assertEqual(data, args["pixels"])
            self.layout_hook()
            reply = self.layout
        elif stage == args["planner"]:
            if argv[1:] == ["--version"]:
                return b"inkroute 0.1.0\n"
            self.assertEqual(argv[1:], ["plan"])
            request = json.loads(data)
            self.plans.append(request)
            self.assertEqual(request["page"], args["page"])
            engines = [VISION] if args["vision"] else []
            self.assertEqual(request["available"], engines)
            steps = []
            for region in request["regions"]:
                self.assertEqual(region["kind"], "print")
                steps.append(dict(region=region, action="recognize" if engines else "manual",
                                  engines=engines, missing=[] if engines else [VISION]))
            reply = dict(version=1, policy="local-lines-v1", page=request["page"],
                         review_required=True, steps=steps)
        else:
            self.assertEqual(stage, args["recognizer"])
            self.assertTrue(disconnect)
            flags = dict(zip(argv[1:-1:2], argv[2:-1:2]))
            self.assertEqual(str(flags["--worker"]), args["vision"])
            self.crops.append((int(flags["--width"]), int(flags["--height"]), data, permit))
            reply = self.ocr_reply(len(self.crops) - 1)
        return reply if isinstance(reply, bytes) else json.dumps(reply).encode()

    def draft(self):
        return draft_page(**self.inputs, enabled=True, permit=DraftPermit(**self.inputs))

    def assert_report(self, report, reason=None):
        self.assertIsNotNone(report)
        self.assertIs(report["review_required"], True)
        self.assertEqual(report["baseline"], "single-column-print-v2")
        self.assertEqual(report["layout_status"], self.layout["status"])
        self.assertEqual(report["detected"], self.layout["lines"])
        self.assertEqual(report["uncovered"], self.layout["uncovered"])
        self.assertEqual(report["faint"], self.layout["faint"])
        self.assertEqual(report["reason"], reason)
        for line in report["lines"]:
            self.assertEqual(line["detection"],
                             "faint" if line["pixel_bounds"] in self.layout["faint"] else "primary")

    def test_odd_page_roundtrips_exact_pixels_and_verbatim_text(self):
        permit = DraftPermit(**self.inputs)
        report = draft_page(**self.inputs, enabled=True, permit=permit)
        self.assertIs(self.invoke.call_args_list[0].kwargs["permit"], permit)
        self.assert_report(report)
        self.assert_ocr_dispatch(2)
        self.assertEqual(len(self.plans), 1)
        self.assertEqual(len(self.plans[0]["regions"]), len(self.layout["lines"]))
        self.assertEqual(len(report["lines"]), len(self.layout["lines"]))
        self.assertEqual(len(self.crops), len(self.layout["lines"]))
        for i, (line, box, crop) in enumerate(zip(report["lines"], self.layout["lines"], self.crops), 1):
            self.assertEqual(line["id"], f"line-{i}")
            self.assertEqual(self.plans[0]["regions"][i - 1]["id"], line["id"])
            self.assertEqual(line["pixel_bounds"], box)
            self.assertEqual((line["status"], line["text"]), ("text", TEXT))
            attempt, = line["attempts"]
            self.assertEqual((attempt["engine"], attempt["status"], attempt["text"]),
                             (VISION, "text", TEXT))
            x, y, w, h = box
            side = b"\xff" * 12
            border = side * (w + 24)
            pixels = self.inputs["pixels"]
            rows = [pixels[row * 13 + x:row * 13 + x + w] for row in range(y, y + h)]
            self.assertEqual(crop[:3], (w + 24, h + 24,
                                        border + b"".join(side + row + side for row in rows) + border))

    def test_manual_lines_without_vision(self):
        self.inputs["vision"] = None
        report = self.draft()
        self.assert_report(report)
        self.assertEqual([line["pixel_bounds"] for line in report["lines"]], self.layout["lines"])
        for line in report["lines"]:
            self.assertEqual((line["status"], line["text"], line["attempts"]), ("manual", None, []))
        self.assertEqual(self.crops, [])

    def test_off_missing_stale_and_used_permits(self):
        args = self.inputs
        permit = DraftPermit(**args)
        self.assertIsNone(draft_page(**args, permit=permit))
        self.assertIsNone(draft_page(**args, enabled=1, permit=permit))
        self.assertIsNone(draft_page(**args, enabled=True, permit=None))
        changed_paths = [{key: args[key] + "-other"}
                         for key in ("planner", "layout", "recognizer", "vision")]
        for change in (dict(page=8), dict(width=11, height=13), dict(pixels=bytes(143)),
                       dict(vision=None), *changed_paths):
            with self.subTest(fields=tuple(change)):
                self.assertIsNone(draft_page(**(args | change), enabled=True, permit=permit))
        self.invoke.assert_not_called()
        self.assertIsNotNone(draft_page(**args, enabled=True, permit=permit))
        self.invoke.reset_mock()
        self.assertIsNone(draft_page(**args, enabled=True, permit=permit))
        revoked = DraftPermit(**args)
        revoked.revoke()
        revoked.revoke()
        self.assertIsNone(draft_page(**args, enabled=True, permit=revoked))
        self.invoke.assert_not_called()

    def test_derivation_requires_matching_detected_print_and_is_one_shot(self):
        inputs = self.inputs | dict(width=100, height=100, pixels=bytes(10000))
        grant = DraftPermit(**inputs)
        region = dict(id="line-1", kind="print", origin="detected", bbox=[100, 200, 300, 400])
        reviewed = {k: inputs[k] for k in ("page", "width", "height", "pixels", "planner", "recognizer")}
        reviewed.update(workers={VISION: inputs["vision"]}, regions=[region])
        detected = [[1, 2, 3, 4]]
        self.assertIsNone(grant._derive(detected=detected, **reviewed))
        self.assertIsNotNone(grant._claim(**inputs))
        for change in (dict(id="other"), dict(kind="mixed"), dict(origin="manual"),
                       dict(bbox=[100, 200, 400, 400])):
            self.assertIsNone(grant._derive(detected=detected,
                                            **(reviewed | dict(regions=[region | change]))))
        child = grant._derive(detected=detected, **reviewed)
        self.assertIsNone(grant._derive(detected=detected, **reviewed))
        self.assertTrue(child.claim(**reviewed))
        grant.revoke()
        self.assertTrue(child.revoked())
        self.invoke.assert_not_called()

    def test_invalid_inputs_never_dispatch(self):
        class BytesSubclass(bytes):
            pass

        for change in (dict(page=True), dict(width=0), dict(height=True), dict(pixels=b""),
                       dict(pixels=bytearray(143)), dict(pixels=BytesSubclass(143)),
                       dict(width=10001, height=1, pixels=bytes(10001)),
                       dict(width=1, height=10001, pixels=bytes(10001)),
                       dict(width=4097, height=1024, pixels=bytes(4097 * 1024)),
                       *({key: "relative"} for key in ("planner", "layout", "recognizer", "vision"))):
            with self.subTest(fields=tuple(change)):
                args = self.inputs | change
                self.assertIsNone(draft_page(**args, enabled=True, permit=DraftPermit(**args)))
        self.invoke.assert_not_called()

    def test_invalid_layout_replies_fail_closed(self):
        valid = self.layout
        first, second = valid["lines"]
        for label, reply in (
            ("utf8", b"\xff"), ("trailing", json.dumps(valid).encode() + b" {}"),
            ("duplicate", b'{"status":"Scanned","lines":[],"lines":[],'
                          b'"uncovered":[[0,0,13,11]],"faint":[]}'),
            ("duplicate faint key", b'{"status":"Scanned","lines":[],"uncovered":[[0,0,13,11]],'
                                    b'"faint":[],"faint":[]}'),
            ("missing faint", {key: value for key, value in valid.items() if key != "faint"}),
            ("unknown field", valid | dict(extra=0)), ("status", valid | dict(status="Other")),
            ("partial scan", valid | dict(status="LimitReached")),
            ("unsplit proposals", valid | dict(status="Unsplit")),
            ("whole page", layout_reply(13, 11, [[0, 0, 13, 11]])),
            ("overlap", valid | dict(lines=[first, [3, 1, 1, 1], second])),
            ("outside", valid | dict(lines=[first, [7, 9, 7, 2]], faint=[first])),
            ("negative", valid | dict(lines=[[-1, 1, 8, 2], second])),
            ("empty", valid | dict(lines=[[2, 1, 0, 2], second])),
            ("short", valid | dict(lines=[[2, 1, 8], second])),
            ("bool", valid | dict(lines=[[2, True, 8, 2], second])),
            ("float", valid | dict(lines=[[2, 1.0, 8, 2], second])),
            ("hole", valid | dict(uncovered=valid["uncovered"][1:])),
            ("line marked uncovered", valid | dict(uncovered=valid["uncovered"] + [first])),
            ("equal area but overlapping gaps", dict(status="Scanned", lines=[], faint=[],
                                                      uncovered=[[0, 0, 7, 11], [6, 0, 6, 11]])),
        ):
            with self.subTest(case=label):
                self.layout = reply
                self.invoke.reset_mock()
                self.assertIsNone(self.draft())
                self.assert_layout_only(self.invoke)

    def test_invalid_faint_provenance_fails_closed(self):
        valid = self.layout
        first, second = valid["lines"]
        for label, faint in (
            ("not an array", None),
            ("unlisted box", [[0, 0, 1, 1]]),
            ("contained but not identical", [[2, 1, 7, 2]]),
            ("duplicate box", [second, second]),
            ("out of order", [second, first]),
            ("short box", [first[:3]]),
            ("bool equals integer", [[2, True, 8, 2]]),
            ("float equals integer", [[2, 1.0, 8, 2]]),
        ):
            with self.subTest(case=label):
                self.layout = valid | dict(faint=faint)
                self.invoke.reset_mock()
                self.assertIsNone(self.draft())
                self.assert_layout_only(self.invoke)
                self.assertEqual(self.plans, [])
                self.assertEqual(self.crops, [])

    def test_layout_transport_failures(self):
        for failure in (OSError, TimeoutError, ValueError):
            with (self.subTest(error=failure.__name__),
                  patch("consumer.host.invoke", side_effect=failure) as invoke):
                self.assertIsNone(self.draft())
                self.assert_layout_only(invoke)

    def test_no_ocr_for_blank_partial_or_over_budget_layout(self):
        for status, reason, width, height, lines in (
            ("Scanned", "no_lines", 10000, 1, []),
            ("Unsplit", "unsplit", 13, 11, []),
            ("LimitReached", "layout_limit", 13, 11, []),
            ("Scanned", "attempt_limit", 3, 67, [[1, y, 1, 1] for y in range(1, 66, 2)]),
            ("Scanned", "crop_limit", 2048, 2048, [[0, 1, 2048, 2047]]),
        ):
            with self.subTest(reason=reason):
                self.inputs.update(width=width, height=height, pixels=b"\xff" * (width * height))
                # At the attempt limit, 32 primary lines plus one faint line must not run.
                faint = lines[-1:] if reason == "attempt_limit" else []
                self.layout = layout_reply(width, height, lines, status, faint=faint)
                self.invoke.reset_mock()
                report = self.draft()
                self.assert_report(report, reason)
                self.assertEqual(report["lines"], [])
                self.assert_layout_only(self.invoke)

    def test_attempt_budget_is_inclusive_and_keeps_failure_statuses(self):
        self.inputs.update(height=65, pixels=bytes(13 * 65))
        boxes = [[1, y, 4, 1] for y in range(1, 64, 2)]
        self.layout = layout_reply(13, 65, boxes, faint=boxes[::2])
        statuses = ["no_text", "unavailable", "timeout", "malformed", "truncated", "failed", "cancelled"]

        def reply(index):
            if index == len(statuses):
                raise TimeoutError
            if index == len(statuses) + 1:
                return b'{"version":1,"status":"text","text":null}'
            return dict(version=1, status=statuses[index % len(statuses)], text=None)

        self.ocr_reply = reply
        report = self.draft()
        self.assert_report(report)
        expected = [statuses[i % len(statuses)] for i in range(32)]
        expected[len(statuses):len(statuses) + 2] = ["failed", "malformed"]
        self.assert_ocr_dispatch(32)
        self.assertEqual(len(self.crops), 32)
        self.assertEqual(len(self.plans[0]["regions"]), 32)
        self.assertEqual([line["pixel_bounds"] for line in report["lines"]], boxes)
        self.assertEqual([line["status"] for line in report["lines"]], expected)
        for line in report["lines"]:
            attempt, = line["attempts"]
            self.assertEqual(attempt["status"], line["status"])
            self.assertIsNone(attempt["text"])
            self.assertIsNone(line["text"])

    def test_revocation_during_layout_or_ocr_discards_report_and_stops(self):
        for during in ("layout", "ocr"):
            with self.subTest(stage=during):
                entered, release = Event(), Event()
                permit = DraftPermit(**self.inputs)

                def block():
                    entered.set()
                    self.assertTrue(release.wait(WAIT))

                def recognize(_):
                    block()
                    self.assertTrue(self.crops[0][3].revoked())
                    return dict(version=1, status="text", text=TEXT)

                self.invoke.reset_mock()
                if during == "layout":
                    self.layout_hook = block
                else:
                    self.layout_hook = lambda: None
                    self.ocr_reply = recognize
                with ThreadPoolExecutor(max_workers=2) as pool:
                    pending = pool.submit(draft_page, **self.inputs, enabled=True, permit=permit)
                    try:
                        self.assertTrue(entered.wait(WAIT))
                        if during == "layout":
                            competing = pool.submit(draft_page, **self.inputs, enabled=True, permit=permit)
                            self.assertIsNone(competing.result(timeout=WAIT))
                        pool.submit(permit.revoke).result(timeout=WAIT)
                    finally:
                        release.set()
                    self.assertIsNone(pending.result(timeout=WAIT))
                if during == "layout":
                    self.assert_layout_only(self.invoke)
                else:
                    self.assert_ocr_dispatch(1)
                    self.assertEqual(len(self.plans), 1)
                    self.assertEqual(len(self.crops), 1)


if __name__ == "__main__":
    unittest.main()
