"""Portable draft-page tests: synthetic pixels, no executables or OCR models."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from threading import Event
import unittest
from unittest.mock import patch

from consumer.draft import DraftPermit, draft_page
from consumer.permit import PagePermit


VISION = "apple_vision"
TEXT = "  Synthetic\tline é\n"
WAIT = 10


def layout_reply(width, height, lines=(), status="Scanned", faint=(), gutter=None):
    """Tile the fixture complement by row bands, independent of reading order."""
    edges = sorted({0, height} | {edge for _, y, _, h in lines for edge in (y, y + h)})
    gaps, by_x = [], sorted(lines)
    for top, bottom in zip(edges, edges[1:]):
        end = 0
        for x, y, w, h in by_x:
            if y <= top < y + h:
                if x > end:
                    gaps.append([end, top, x - end, bottom - top])
                end = x + w
        if end < width:
            gaps.append([end, top, width - end, bottom - top])
    return dict(status=status, lines=list(lines), uncovered=gaps, faint=list(faint), gutter=gutter)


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
        return [args["layout"], str(args["width"]), str(args["height"]), "--draft-print-v4"]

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

    def set_columns(self, *, width=289, height=32, gutter=(49, 74), left=None, right=None,
                    faint_indices=(1, -1)):
        le, rs = gutter
        if left is None:
            left = [[0, 2, le, 5], [4, 9, le - 4, 5], [3, 17, le - 3, 5]]
        if right is None:
            right = [[rs, 3, min(51, width - rs), 5], [rs, 10, 31, 5], [rs, 20, 32, 5]]
        boxes = left + right
        pixels = bytearray([208]) * (width * height)
        faint = [boxes[i] for i in faint_indices]
        for i, (x, y, w, h) in enumerate(boxes):
            ink = 207 - i if boxes[i] in faint else 100 - i
            for row in range(y, y + h):
                start = row * width + x
                pixels[start:start + w] = bytes([ink]) * w
        self.inputs.update(width=width, height=height, pixels=bytes(pixels))
        self.layout = layout_reply(width, height, boxes, faint=faint, gutter=list(gutter))

    def assert_report(self, report, reason=None):
        self.assertIsNotNone(report)
        self.assertIs(report["review_required"], True)
        self.assertEqual(report["baseline"], "print-columns-v4")
        self.assertEqual(report["gutter"], self.layout["gutter"])
        self.assertEqual(report["page_sha256"], sha256(self.inputs["pixels"]).hexdigest())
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
            self.assertEqual(line["column"], 1)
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

    def test_two_columns_keep_reading_order_crops_and_provenance(self):
        self.set_columns()
        boxes = self.layout["lines"]
        self.assertGreater(len(self.layout["uncovered"]), 3 * len(boxes) + 1)
        self.ocr_reply = lambda i: dict(version=1, status="text", text=f"line source {i}")
        report = self.draft()
        self.assert_report(report)
        self.assert_ocr_dispatch(6)
        ids = [f"line-{i}" for i in range(1, 7)]
        self.assertEqual([region["id"] for region in self.plans[0]["regions"]], ids)
        self.assertEqual([line["id"] for line in report["lines"]], ids)
        self.assertEqual([line["pixel_bounds"] for line in report["lines"]], boxes)
        self.assertEqual([line["column"] for line in report["lines"]], [1, 1, 1, 2, 2, 2])
        for i, (line, crop, box) in enumerate(zip(report["lines"], self.crops, boxes, strict=True)):
            self.assertEqual(line["origin"], "detected")
            self.assertEqual(line["policy"], "local-lines-v1")
            self.assertEqual(line["text"], f"line source {i}")
            w, h, pixels, _ = crop
            self.assertEqual((w, h), (box[2] + 24, box[3] + 24))
            self.assertEqual(pixels[12 * w + 12], (207 if i in (1, 5) else 100) - i)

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
                          b'"uncovered":[[0,0,13,11]],"faint":[],"gutter":null}'),
            ("duplicate faint key", b'{"status":"Scanned","lines":[],"uncovered":[[0,0,13,11]],'
                                    b'"faint":[],"faint":[],"gutter":null}'),
            ("duplicate gutter key", b'{"status":"Scanned","lines":[],"uncovered":[[0,0,13,11]],'
                                     b'"faint":[],"gutter":null,"gutter":null}'),
            ("missing faint", {key: value for key, value in valid.items() if key != "faint"}),
            ("missing gutter", {key: value for key, value in valid.items() if key != "gutter"}),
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
            ("equal area but overlapping gaps", layout_reply(13, 11, [first]) | dict(
                uncovered=[[0, 0, 13, 1], [0, 1, 2, 2], [9, 1, 3, 2], [0, 3, 13, 8]])),
        ):
            with self.subTest(case=label):
                self.layout = reply
                self.invoke.reset_mock()
                self.assertIsNone(self.draft())
                self.assert_layout_only(self.invoke)

    def test_invalid_two_column_replies_fail_closed(self):
        self.set_columns()
        valid = self.layout
        left, right = valid["lines"][:3], valid["lines"][3:]
        cross = [[3, 2, 47, 5], *left[1:]] + right
        overlap = [left[0], [1, 6, 2, 5], left[2]] + right
        first, *rest = valid["uncovered"]
        x, y, w, h = first
        fragmented = [[col, y, 1, h] for col in range(x, x + w)] + rest
        for label, reply in (
            ("missing column transition", valid | dict(gutter=None)),
            ("gutter object", valid | dict(gutter={"left": 49, "right": 74})),
            ("gutter length", valid | dict(gutter=[49, 74, 75])),
            ("gutter bool", valid | dict(gutter=[True, 74])),
            ("gutter float", valid | dict(gutter=[49, 74.0])),
            ("gutter reversed", valid | dict(gutter=[74, 49])),
            ("gutter too narrow by ceiling", valid | dict(gutter=[49, 73])),
            ("line enters gutter", layout_reply(289, 32, cross, gutter=[49, 74])),
            ("right before left", valid | dict(lines=right + left, faint=[])),
            ("interleaved", valid | dict(lines=left[:1] + right + left[1:], faint=[])),
            ("left out of order", valid | dict(lines=left[::-1] + right, faint=[])),
            ("right out of order", valid | dict(lines=left + right[::-1], faint=[])),
            ("within-column y overlap", layout_reply(289, 32, overlap, gutter=[49, 74])),
            ("faint passed as primary", valid | dict(faint=[])),
            ("too few primary left lines", valid | dict(faint=left[1:])),
            ("too few primary right lines", valid | dict(faint=right[1:])),
            ("two-column complement hole", valid | dict(uncovered=rest)),
            ("too many exact-cover gaps", valid | dict(uncovered=fragmented)),
        ):
            with self.subTest(case=label):
                self.layout = reply
                self.invoke.reset_mock()
                self.assertIsNone(self.draft())
                self.assert_layout_only(self.invoke)
        self.assertEqual(self.plans, [])
        self.assertEqual(self.crops, [])

    def test_two_column_gutter_minimum_width_and_side_margins(self):
        for width, gutter in ((120, (49, 72)), (289, (48, 74)), (289, (215, 241))):
            with self.subTest(width=width, gutter=gutter):
                self.set_columns(width=width, gutter=gutter)
                self.invoke.reset_mock()
                self.assertIsNone(self.draft())
                self.assert_layout_only(self.invoke)

    def test_faint_lines_cannot_make_primary_column_extents_overlap(self):
        self.set_columns(right=[[74, 3, 30, 5], [74, 14, 31, 5], [74, 20, 32, 5]],
                         faint_indices=(2, 3))
        self.assertIsNone(self.draft())
        self.assert_layout_only(self.invoke)

    def test_supported_dark_pixel_cannot_be_reported_as_faint(self):
        self.set_columns()
        x, y, _, _ = self.layout["faint"][0]
        pixels = bytearray(self.inputs["pixels"])
        pixels[y * self.inputs["width"] + x] = 10
        self.inputs["pixels"] = bytes(pixels)
        self.assertIsNone(self.draft())
        self.assert_layout_only(self.invoke)

    def test_two_column_gutter_requires_whitespace_and_ink_on_both_sides(self):
        self.set_columns()
        original = self.inputs["pixels"]
        width, height = self.inputs["width"], self.inputs["height"]
        left_end, right_start = self.layout["gutter"]
        for case in ("ink at gutter start", "ink before gutter end", "blank left", "blank right"):
            with self.subTest(case=case):
                pixels = bytearray(original)
                if case == "ink at gutter start":
                    pixels[left_end] = 207
                elif case == "ink before gutter end":
                    pixels[(height - 1) * width + right_start - 1] = 207
                else:
                    start, end = (0, left_end) if case == "blank left" else (right_start, width)
                    for row in range(height):
                        offset = row * width
                        pixels[offset + start:offset + end] = bytes([208]) * (end - start)
                self.inputs["pixels"] = bytes(pixels)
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
            ("UnresolvedColumns", "unresolved_columns", 13, 11, []),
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

    def test_incomplete_and_unresolved_layouts_cannot_claim_a_gutter(self):
        self.set_columns()
        for status in ("Unsplit", "LimitReached", "UnresolvedColumns"):
            with self.subTest(status=status):
                self.layout = layout_reply(289, 32, status=status, gutter=[49, 74])
                self.invoke.reset_mock()
                self.assertIsNone(self.draft())
                self.assert_layout_only(self.invoke)

    def test_unresolved_columns_require_no_lines_and_full_uncovered(self):
        valid = layout_reply(13, 11, status="UnresolvedColumns")
        for label, reply in (
            ("proposals", layout_reply(13, 11, [[1, 1, 1, 1]], status="UnresolvedColumns")),
            ("partial uncovered", valid | dict(uncovered=[[0, 0, 13, 10]])),
            ("faint proposal", valid | dict(faint=[[1, 1, 1, 1]])),
        ):
            with self.subTest(case=label):
                self.layout = reply
                self.invoke.reset_mock()
                self.assertIsNone(self.draft())
                self.assert_layout_only(self.invoke)

    def test_two_column_attempt_budget_is_combined_including_faint(self):
        for right_count in (16, 17):
            with self.subTest(total=16 + right_count):
                left = [[0, 2 * i, 49, 1] for i in range(16)]
                right = [[74, 2 * i, 50, 1] for i in range(right_count)]
                self.set_columns(height=33, left=left, right=right, faint_indices=(-1,))
                self.invoke.reset_mock()
                self.crops.clear()
                report = self.draft()
                if right_count == 16:
                    self.assert_report(report)
                    self.assert_ocr_dispatch(32)
                    self.assertEqual(len(report["lines"]), 32)
                else:
                    self.assert_report(report, "attempt_limit")
                    self.assert_layout_only(self.invoke)
                    self.assertEqual(report["lines"], [])
                    self.assertEqual(self.crops, [])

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
