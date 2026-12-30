"""Portable draft-page tests: synthetic pixels, no executables or OCR models."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from threading import Event
import unittest
from unittest.mock import patch

from consumer.draft import DraftPermit, _validate_layout, draft_page
from consumer.permit import MAX_PIXELS, PADDING, PagePermit


VISION = "apple_vision"
TEXT = "  Synthetic\tline é\n"
WAIT = 10


def layout_reply(width, height, lines=(), status="Scanned", faint=(), gutter=None, grid=None):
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
    return dict(status=status, lines=list(lines), uncovered=gaps, faint=list(faint),
                gutter=gutter, grid=grid)


def prepared_reply(layout, width, height, mode="print", labels=None):
    """Build a synthetic private-helper reply without validating the inner layout."""
    baseline = {"print": "print-grid-v6", "script": "script-slant-v2",
                "compare": "compare-lines-v2"}[mode]
    boxes = layout.get("lines")
    boxes = boxes if isinstance(boxes, list) else []
    # Keep the outer region schema usable even for malformed inner rectangles.
    boxes = [box if (isinstance(box, list) and len(box) == 4
                     and all(type(v) is int for v in box)
                     and 0 <= box[0] < box[0] + box[2] <= width
                     and 0 <= box[1] < box[1] + box[3] <= height)
             else [0, 0, 1, 1] for box in boxes]
    status = layout.get("status")
    blocking_statuses = {"Unsplit": "unsplit", "LimitReached": "layout_limit",
                         "UnresolvedColumns": "unresolved_columns", "UnresolvedGrid": "unresolved_grid"}
    reason = blocking_statuses.get(status) if isinstance(status, str) else None
    if reason is None:
        if not boxes:
            reason = "no_lines"
        elif len(boxes) > (16 if mode == "compare" else 32):
            reason = "attempt_limit"
        elif any((w + 2 * PADDING) * (h + 2 * PADDING) > MAX_PIXELS for _, _, w, h in boxes):
            reason = "crop_limit"
    regions, labels = [], labels or []
    if reason is not None:
        labels = []
    else:
        for i, (x, y, w, h) in enumerate(boxes, 1):
            kind = "unknown_line" if mode == "compare" else "print"
            if mode == "script":
                kind = labels[i - 1]["kind"] if i <= len(labels) else "unknown"
                if kind == "unknown":
                    kind = "mixed"
            left, top = x * 10_000 // width, y * 10_000 // height
            right = ((x + w) * 10_000 + width - 1) // width
            bottom = ((y + h) * 10_000 + height - 1) // height
            regions.append(dict(id=f"line-{i}", kind=kind, origin="detected",
                                bbox=[left, top, right - left, bottom - top]))
    return dict(layout=layout, baseline=baseline, reason=reason, regions=regions,
                classifications=labels)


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
        return [args["layout"], str(args["width"]), str(args["height"]), "--prepare-print-v1"]

    def prepare(self, layout):
        return prepared_reply(layout, self.inputs["width"], self.inputs["height"])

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
            self.assertEqual(limit, 128 * 1024)
            self.assertEqual(argv, self.layout_argv())
            self.assertEqual(data, args["pixels"])
            self.layout_hook()
            reply = self.layout if isinstance(self.layout, bytes) else self.prepare(self.layout)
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

    def set_grid(self, *, width=72, height=38, grid=None, lines=(), faint=()):
        if grid is None:
            grid = dict(horizontal=[[5, 8], [16, 19], [28, 31]],
                        vertical=[[18, 21], [34, 37], [51, 54]])
        horizontal, vertical = grid["horizontal"], grid["vertical"]
        top, bottom = horizontal[0][0], horizontal[-1][1]
        left, right = vertical[0][0], vertical[-1][1]
        pixels = bytearray([208]) * (width * height)

        def draw(x, y, w, h, ink):
            for row in range(y, y + h):
                start = row * width + x
                pixels[start:start + w] = bytes([ink]) * w

        # The strokes stop one pixel short of the perpendicular rules' outer edges.
        for start, end in horizontal:
            draw(left + 1, start, right - left - 2, end - start, 207)
        for start, end in vertical:
            draw(start, top + 1, end - start, bottom - top - 2, 207)
        for box in lines:
            draw(*box, 180 if box in faint else 100)
        self.inputs.update(width=width, height=height, pixels=bytes(pixels))
        self.layout = layout_reply(width, height, lines, faint=faint, grid=grid)

    def assert_report(self, report, reason=None):
        self.assertIsNotNone(report)
        self.assertIs(report["review_required"], True)
        self.assertEqual(report["baseline"], "print-grid-v6")
        self.assertEqual(report["gutter"], self.layout["gutter"])
        self.assertEqual(report["grid"], self.layout["grid"])
        self.assertEqual(report["page_sha256"], sha256(self.inputs["pixels"]).hexdigest())
        self.assertEqual(report["layout_status"], self.layout["status"])
        self.assertEqual(report["detected"], self.layout["lines"])
        self.assertEqual(report["uncovered"], self.layout["uncovered"])
        self.assertEqual(report["faint"], self.layout["faint"])
        self.assertEqual(report["reason"], reason)
        for line in report["lines"]:
            if report["grid"] is None:
                self.assertIsNone(line["cell"])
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

    def test_grid_reading_order_and_empty_cells(self):
        boxes = [[1, 2, 55, 3], [21, 9, 13, 2], [22, 12, 3, 3],
                 [37, 8, 14, 3], [39, 21, 12, 4], [0, 31, 18, 2]]
        self.set_grid(lines=boxes, faint=[boxes[2]])
        cells = [None, [1, 1], [1, 1], [1, 2], [2, 2], None]
        self.assertEqual(_validate_layout(json.dumps(self.layout).encode(), 72, 38, self.inputs["pixels"]),
                         ("Scanned", boxes, self.layout["uncovered"], [boxes[2]], None,
                          [1] * len(boxes), self.layout["grid"], cells))
        report = self.draft()
        self.assert_report(report)
        self.assert_ocr_dispatch(len(boxes))
        self.assertEqual([line["cell"] for line in report["lines"]], cells)
        self.assertEqual([line["column"] for line in report["lines"]], [1] * len(boxes))
        self.assertEqual([line["pixel_bounds"] for line in report["lines"]], boxes)
        self.assertEqual(report["grid"]["horizontal"], [[5, 8], [16, 19], [28, 31]])
        self.assertEqual(report["grid"]["vertical"], [[18, 21], [34, 37], [51, 54]])

    def assert_invalid_layout(self, reply):
        self.layout = reply
        self.invoke.reset_mock()
        self.assertIsNone(self.draft())
        self.assert_layout_only(self.invoke)

    def test_malformed_grid_rejected_before_planning(self):
        self.set_grid()
        valid, grid = self.layout, self.layout["grid"]
        h = grid["horizontal"]
        for label, bad in (
            ("not an object", []), ("missing axis", {"horizontal": h}),
            ("extra field", grid | dict(extra=[])), ("axis type", grid | dict(vertical={})),
            ("too few rules", grid | dict(horizontal=h[:2])),
            ("unordered", grid | dict(horizontal=h[::-1])),
            ("overlap", grid | dict(horizontal=[h[0], [7, 19], h[2]])),
            ("no interior gap", grid | dict(horizontal=[h[0], [8, 19], h[2]])),
            ("negative", grid | dict(horizontal=[[-1, 8], *h[1:]])),
            ("outside", grid | dict(horizontal=[*h[:2], [28, 39]])),
            ("empty rule", grid | dict(horizontal=[*h[:2], [28, 28]])),
            ("short rule", grid | dict(horizontal=[*h[:2], [28]])),
            ("bool", grid | dict(horizontal=[[False, 8], *h[1:]])),
            ("float", grid | dict(horizontal=[[5.0, 8], *h[1:]])),
        ):
            with self.subTest(case=label):
                self.assert_invalid_layout(valid | dict(grid=bad))
        raw = json.dumps(self.prepare(valid))
        raw = raw.replace('"horizontal":', f'"horizontal": {h}, "horizontal":', 1)
        self.assert_invalid_layout(raw.encode())
        self.assert_invalid_layout(valid | dict(gutter=[24, 48]))
        for status in ("Unsplit", "LimitReached", "UnresolvedColumns", "UnresolvedGrid"):
            with self.subTest(status=status):
                self.assert_invalid_layout(valid | dict(status=status))
        self.set_grid(width=73)  # A span of 36 pixels is no longer half the page.
        self.assert_invalid_layout(self.layout)
        self.assertEqual(self.plans, [])
        self.assertEqual(self.crops, [])

    def test_grid_requires_ink_across_every_rule(self):
        self.set_grid(lines=[[23, 10, 5, 2]])
        valid, original = self.layout, self.inputs["pixels"]
        for x, y, w, h in ((28, 16, 1, 3), (34, 10, 3, 1), (19, 16, 1, 3),
                            (28, 16, 1, 1), (34, 10, 1, 1)):
            with self.subTest(gap=(x, y, w, h)):
                pixels = bytearray(original)
                for row in range(y, y + h):
                    start = row * 72 + x
                    pixels[start:start + w] = bytes([208]) * w
                self.inputs["pixels"] = bytes(pixels)
                self.assert_invalid_layout(valid)

    def test_grid_rejects_crossing_beside_or_disordered_lines(self):
        self.set_grid()
        grid = self.layout["grid"]
        above, left, right, lower, below = ([2, 2, 4, 2], [22, 10, 4, 2], [37, 8, 4, 2],
                                            [22, 20, 4, 2], [2, 31, 4, 2])
        for label, lines in (
            ("crosses outer horizontal", [[22, 4, 2, 5]]),
            ("crosses inner horizontal", [[22, 15, 2, 5]]),
            ("crosses inner vertical", [[33, 10, 5, 2]]),
            ("crosses outer vertical", [[17, 10, 5, 2]]),
            ("beside grid", [[2, 10, 4, 2]]),
            ("on rule", [[22, 16, 4, 1]]),
            ("above after cell", [left, above]),
            ("below before cell", [below, left]),
            ("column order", [right, left]),
            ("row order", [lower, right]),
            ("same cell reversed", [[22, 13, 4, 2], left]),
            ("same cell overlapping y", [left, [27, 11, 4, 2]]),
        ):
            with self.subTest(case=label):
                self.assert_invalid_layout(layout_reply(72, 38, lines, grid=grid))
        self.assert_invalid_layout(layout_reply(72, 38, [left], grid=grid) | dict(uncovered=[]))
        self.assertEqual(self.plans, [])
        self.assertEqual(self.crops, [])

    def test_split_headings_only_across_columns_in_last_band(self):
        headings = [[21, 1, 3, 2], [48, 1, 3, 2]]
        self.set_grid(lines=headings)
        grid = self.layout["grid"]
        self.assertEqual(self.draft()["detected"], headings)
        for boxes in (headings[::-1], headings + [[21, 4, 2, 1]],
                      [headings[0], [47, 1, 3, 2]], [headings[0], [48, 2, 3, 2]]):
            self.assert_invalid_layout(layout_reply(72, 38, boxes, grid=grid))

    def test_grid_column_and_cell_limits(self):
        for rows, cols in ((32, 16), (33, 16), (2, 17)):
            with self.subTest(rows=rows, cols=cols):
                grid = dict(horizontal=[[2 * i + 1, 2 * i + 2] for i in range(rows + 1)],
                            vertical=[[2 * i + 1, 2 * i + 2] for i in range(cols + 1)])
                self.set_grid(width=43, height=73, grid=grid)
                self.invoke.reset_mock()
                if (rows, cols) == (32, 16):
                    self.assert_report(self.draft(), "no_lines")
                else:
                    self.assertIsNone(self.draft())
                self.assert_layout_only(self.invoke)

    def test_grid_uncovered_and_layout_byte_limits(self):
        self.set_grid(width=4097, grid=dict(horizontal=[[5, 8], [16, 19], [28, 31]],
                                            vertical=[[18, 21], [2100, 2103], [4070, 4073]]))
        gaps = [[x, 0, 1, 38] for x in range(4097)]
        valid = self.layout | dict(uncovered=[[0, 0, 2, 38], *gaps[2:]])
        payload = json.dumps(self.prepare(valid)).encode()
        self.assertLess(len(payload), 128 * 1024)
        raw = payload.ljust(128 * 1024)
        self.layout = raw
        report = self.draft()
        self.layout = valid
        self.assert_report(report, "no_lines")
        self.assert_layout_only(self.invoke)
        self.assert_invalid_layout(raw + b" ")
        self.assert_invalid_layout(valid | dict(uncovered=gaps))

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
        raw = json.dumps(self.prepare(valid))
        for label, reply in (
            ("utf8", b"\xff"), ("trailing", raw.encode() + b" {}"),
            *((f"duplicate {key} key",
               raw.replace(f'"{key}":', f'"{key}": {json.dumps(valid[key])}, "{key}":', 1).encode())
              for key in ("lines", "faint", "gutter", "grid")),
            *((f"missing {key}", {k: v for k, v in valid.items() if k != key})
              for key in ("faint", "gutter", "grid")),
            ("unknown field", valid | dict(extra=0)), ("status", valid | dict(status="Other")),
            ("status type", valid | dict(status=[])), ("lines type", valid | dict(lines=None)),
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
                self.assert_invalid_layout(reply)

    def test_tampered_prepared_replies_fail_closed_before_planning(self):
        ready = self.prepare(self.layout)
        blocked = self.prepare(layout_reply(13, 11, status="Unsplit"))
        first, second = ready["regions"]
        moved, = self.prepare(layout_reply(13, 11, [[3, 1, 8, 2]]))["regions"]
        x, y, w, h = first["bbox"]
        # This still rounds inward to the same pixel rectangle, but is not canonical.
        noncanonical = [x - 1, y, w + 1, h]
        labels = [dict(kind="print", reason="upright_strokes", slant=0) for _ in ready["regions"]]
        for label, reply in (
            ("unexpected envelope status", ready | dict(status="Scanned")),
            ("status disagrees with reason", blocked | dict(layout=layout_reply(13, 11))),
            ("unexpected reason", ready | dict(reason="no_lines")),
            ("invalid reason type", ready | dict(reason=False)),
            ("omitted blocking reason", blocked | dict(reason=None)),
            ("wrong baseline", ready | dict(baseline="script-slant-v2")),
            ("moved region", ready | dict(regions=[moved, second])),
            ("reordered regions", ready | dict(regions=[second, first])),
            ("extra region", ready | dict(regions=[first, second, moved | dict(id="line-3")])),
            ("noncanonical bbox", ready | dict(regions=[first | dict(bbox=noncanonical), second])),
            ("wrong kind", ready | dict(regions=[first | dict(kind="unknown_line"), second])),
            ("unexpected labels in print mode", ready | dict(classifications=labels)),
            ("invalid labels type", ready | dict(classifications=None)),
            ("blocked with regions", blocked | dict(regions=[first])),
            ("blocked with labels", blocked | dict(classifications=labels)),
        ):
            with self.subTest(case=label):
                self.assert_invalid_layout(json.dumps(reply).encode())
        self.assertEqual(self.plans, [])
        self.assertEqual(self.crops, [])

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
            ("UnresolvedGrid", "unresolved_grid", 13, 11, []),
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
        for status in ("Unsplit", "LimitReached", "UnresolvedColumns", "UnresolvedGrid"):
            with self.subTest(status=status):
                self.layout = layout_reply(289, 32, status=status, gutter=[49, 74])
                self.invoke.reset_mock()
                self.assertIsNone(self.draft())
                self.assert_layout_only(self.invoke)

    def test_unresolved_layouts_require_no_lines_and_full_uncovered(self):
        for status in ("UnresolvedColumns", "UnresolvedGrid"):
            valid = layout_reply(13, 11, status=status)
            for label, reply in (
                ("proposals", layout_reply(13, 11, [[1, 1, 1, 1]], status=status)),
                ("partial uncovered", valid | dict(uncovered=[[0, 0, 13, 10]])),
                ("faint proposal", valid | dict(faint=[[1, 1, 1, 1]])),
            ):
                with self.subTest(status=status, case=label):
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

    def test_revocation_during_column_validation_stops_before_planning(self):
        self.set_columns()
        permit = DraftPermit(**self.inputs)
        from consumer.draft import _band_ink

        def revoke(*args):
            permit.revoke()
            return _band_ink(*args)

        with patch("consumer.draft._band_ink", side_effect=revoke):
            self.assertIsNone(draft_page(**self.inputs, enabled=True, permit=permit))
        self.assertTrue(permit.revoked())
        self.assert_layout_only(self.invoke)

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
