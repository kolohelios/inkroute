"""Synthetic paragraph reports; no draft binary or OCR process is launched."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image, ImageOps

from evaluation import page_runner
from evaluation.test_pages import report_for, wire
from evaluation.test_skew import wrapper

VISION = "apple_vision"
DIGEST = "a" * 64


def fixture():
    page = Image.new("L", (20, 20), 255)
    boxes = [[4, 2, 8, 3], [2, 5, 12, 4], [3, 13, 7, 3]]
    uncovered = [[0, 0, 20, 2], [0, 9, 20, 4], [0, 16, 20, 4]]
    lines = []
    for i, (x, y, w, h) in enumerate(boxes, 1):
        page.paste(42, (x, y, x + w, y + h))
        uncovered.extend(([0, y, x, h], [x + w, y, 20 - x - w, h]))
        key = f"line-{i}"
        lines.append(dict(id=key, pixel_bounds=boxes[i - 1], column=1, cell=None,
                          region=dict(id=key, kind="print", bbox=[500 * n for n in (x, y, w, h)]),
                          status="manual", action="manual", text=None, attempts=[], engines=[],
                          missing=[VISION], detection="primary", policy="local-lines-v1", origin="detected"))
    # This is a valid partition even though the runner does not judge whether
    # the reported second boundary is what a grouping heuristic would choose.
    paragraphs = [dict(id="paragraph-1", line_ids=["line-1", "line-2"], pixel_bounds=[2, 2, 12, 7],
                       column=1, cell=None, start_reason="page_start", text=None),
                  dict(id="paragraph-2", line_ids=["line-3"], pixel_bounds=boxes[2], column=1, cell=None,
                       start_reason="short_lead", text=None)]
    return page, report_for(page, layout_status="Scanned", reason=None, lines=lines, detected=boxes,
                            uncovered=uncovered, paragraphs_version=1, paragraphs=paragraphs)


class ParagraphRunnerTests(unittest.TestCase):
    def setUp(self):
        self.page, self.report = fixture()
        self.capture = self.enterContext(patch.object(page_runner, "_capture"))

    def invoke(self, report, **options):
        self.capture.return_value = wire(report)
        return page_runner.invoke(Path("/fake"), self.page, None, **options)[0]

    def test_opt_in_is_strict_and_defaults_leave_wire_unchanged(self):
        plain = {k: v for k, v in self.report.items() if k not in ("paragraphs", "paragraphs_version")}
        self.assertEqual(self.invoke(plain), plain)
        self.assertNotIn("--paragraphs", self.capture.call_args.args[0])
        self.assertEqual(self.invoke(self.report, paragraphs=True), self.report)
        self.assertEqual(self.capture.call_args.args[0].count("--paragraphs"), 1)
        for report, enabled in ((plain, True), (self.report, False),
                                (dict(self.report, paragraphs_version=True), True),
                                (dict(self.report, paragraphs_version=1.0), True)):
            with self.subTest(enabled=enabled), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(report, paragraphs=enabled)
        self.capture.reset_mock()
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(plain, paragraphs=1)
        self.capture.assert_not_called()

    def test_deskew_accepts_paragraphs_only_in_inner_draft(self):
        report = wrapper(self.page, self.report)
        self.assertEqual(self.invoke(report, deskew=True, paragraphs=True), report)
        self.assertEqual(self.capture.call_args.args[0][-2:], ["--deskew", "--paragraphs"])
        for corrupt in (dict(report, paragraphs=[]), dict(report, paragraphs_version=1),
                        dict(report, draft=dict(self.report, paragraphs=[]))):
            with self.subTest(keys=corrupt.keys()), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(corrupt, deskew=True, paragraphs=True)

    def test_script_and_compare_dispatch_keep_their_baselines(self):
        empty = report_for(self.page, paragraphs_version=1, paragraphs=[])
        script = dict(empty, baseline="script-slant-v2")
        self.assertEqual(self.invoke(script, classify_script=True, paragraphs=True), script)
        self.assertIn("--classify-script", self.capture.call_args.args[0])
        comparison = dict(empty, baseline="compare-lines-v2")
        self.capture.return_value = wire(comparison)
        with patch.object(page_runner, "_worker_digest", return_value=DIGEST):
            report, _ = page_runner.invoke(Path("/fake"), self.page, Path("/vision"), compare_lines=True,
                                           revcity=Path("/revcity"), revcity_pin=DIGEST, paragraphs=True)
        self.assertEqual(report, comparison)
        self.assertIn("--compare-lines", self.capture.call_args.args[0])
        self.assertIn("--paragraphs", self.capture.call_args.args[0])

    def test_empty_report_has_empty_paragraphs(self):
        empty = report_for(self.page, paragraphs_version=1, paragraphs=[])
        self.assertEqual(self.invoke(empty, paragraphs=True), empty)
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(dict(empty, paragraphs=self.report["paragraphs"]), paragraphs=True)

    def test_rejects_corrupt_shape_order_coverage_bounds_reasons_and_text(self):
        first, second = self.report["paragraphs"]
        cases = (None, {}, [first], [second, first], [first, first], [first, None])
        cases += tuple([dict(first, **{field: value}), second] for field, value in (
            ("id", "paragraph-2"), ("extra", None), ("line_ids", "line-1"), ("line_ids", []),
            ("line_ids", ["line-1", "line-1"]), ("line_ids", ["line-2", "line-1"]),
            ("line_ids", ["line-1", "line-3"]), ("pixel_bounds", [2, 2, 13, 7]),
            ("pixel_bounds", [2, 2, 12.0, 7]), ("column", True), ("cell", [1, 1]),
            ("start_reason", "vertical_gap"), ("text", "invented"),
        ))
        cases += ([{k: v for k, v in first.items() if k != "text"}, second],)
        cases += tuple([first, dict(second, start_reason=reason)]
                       for reason in ("page_start", "PageStart", "invented", []))
        for groups in cases:
            with self.subTest(groups=groups), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(dict(self.report, paragraphs=groups), paragraphs=True)

    def test_members_must_share_column_and_cell_and_not_overlap_in_y(self):
        # Test partition invariants in isolation from the separate layout validator.
        for change, bounds in ((dict(column=2), [2, 2, 12, 7]),
                               (dict(cell=[1, 1]), [2, 2, 12, 7]),
                               (dict(pixel_bounds=[12, 4, 4, 4]), [4, 2, 12, 6])):
            report = deepcopy(self.report)
            report["lines"][1].update(change)
            report["paragraphs"][0]["pixel_bounds"] = bounds
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "invalid draft"):
                page_runner._validate_paragraphs(report["paragraphs"], report["lines"])

    def test_text_is_joined_verbatim_or_null_using_rust_whitespace(self):
        def validate(report):
            return page_runner._validate(wire(report), self.page, self.page.tobytes(), True, DIGEST,
                                         paragraphs=True)

        for status, text, joined in (("text", "\tsecond  ", " first  \tsecond  "),
                                     ("text", "\u2003\u0085\u3000", None),
                                     ("text", "\x1c", " first  \x1c"),
                                     ("failed", None, None)):
            report = deepcopy(self.report)
            for line, outcome, candidate in zip(report["lines"], ("text", status, "failed"),
                                                (" first ", text, None), strict=True):
                x, y, w, h = line["pixel_bounds"]
                crop = ImageOps.expand(self.page.crop((x, y, x + w, y + h)), 12, fill=255)
                line.update(status=outcome, text=candidate, action="recognize", engines=[VISION], missing=[],
                            padding=12, crop_sha256=sha256(crop.tobytes()).hexdigest(),
                            attempts=[dict(engine=VISION, status=outcome, text=candidate,
                                           worker_sha256=DIGEST, runtime_sha256=None)])
            paragraph = report["paragraphs"][0]
            paragraph["text"] = joined
            with self.subTest(status=status, text=text):
                self.assertEqual(validate(report), report)
                paragraph["text"] = "first second" if joined is not None else " first "
                with self.assertRaisesRegex(ValueError, "invalid draft"):
                    validate(report)
