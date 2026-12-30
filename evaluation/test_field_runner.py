"""Synthetic field-pair reports; no draft binary or worker is launched."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import page_runner
from evaluation.test_pages import report_for, wire
from evaluation.test_skew import wrapper


def fixture():
    page = Image.new("L", (20, 40), 255)
    boxes = [[1, 1, 9, 2], [3, 8, 9, 3], [6, 12, 10, 3], [3, 23, 9, 3], [6, 27, 10, 3]]
    lines, uncovered = [], []
    bottom = 0
    for number, (x, y, w, h) in enumerate(boxes, 1):
        page.paste(42, (x, y, x + w, y + h))
        uncovered.extend(([0, bottom, 20, y - bottom], [0, y, x, h], [x + w, y, 20 - x - w, h]))
        bottom = y + h
        key = f"line-{number}"
        lines.append(dict(id=key, pixel_bounds=[x, y, w, h], column=1, cell=None,
                          region=dict(id=key, kind="print", bbox=[x * 500, y * 250, w * 500, h * 250]),
                          status="manual", action="manual", text=None, attempts=[], engines=[],
                          missing=["apple_vision"], detection="primary", policy="local-lines-v1", origin="detected"))
    uncovered.append([0, bottom, 20, 40 - bottom])
    pairs = [dict(id="field-1", label_line_id="line-2", value_line_id="line-3", column=1,
                  pixel_bounds=[3, 8, 13, 7], reason="repeated_indent"),
             dict(id="field-2", label_line_id="line-4", value_line_id="line-5", column=1,
                  pixel_bounds=[3, 23, 13, 7], reason="repeated_indent")]
    return page, report_for(page, layout_status="Scanned", reason=None, detected=boxes,
                            lines=lines, uncovered=uncovered, field_pairs_version=1, field_pairs=pairs)


class FieldRunnerTests(unittest.TestCase):
    def setUp(self):
        self.page, self.report = fixture()
        self.capture = self.enterContext(patch.object(page_runner, "_capture"))

    def invoke(self, report, **options):
        self.capture.return_value = wire(report)
        return page_runner.invoke(Path("/fake"), self.page, None, **options)[0]

    def test_opt_in_requires_both_fields_and_integer_version(self):
        plain = {k: v for k, v in self.report.items() if k not in ("field_pairs", "field_pairs_version")}
        self.assertEqual(self.invoke(plain), plain)
        self.assertNotIn("--field-pairs", self.capture.call_args.args[0])
        self.assertEqual(self.invoke(self.report, field_pairs=True), self.report)
        self.assertEqual(self.capture.call_args.args[0].count("--field-pairs"), 1)
        for version in (True, 1.0, 2, "1"):
            with self.subTest(version=version), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(dict(self.report, field_pairs_version=version), field_pairs=True)
        for report in (plain, dict(plain, field_pairs=[]), dict(plain, field_pairs_version=1)):
            with self.subTest(keys=report.keys()), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(report, field_pairs=True)
        for report in (self.report, dict(plain, field_pairs=[]), dict(plain, field_pairs_version=1)):
            with self.subTest(keys=report.keys()), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(report)
        self.capture.reset_mock()
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(plain, field_pairs=1)
        self.capture.assert_not_called()

    def test_deskew_accepts_field_pairs_only_in_inner_draft(self):
        report = wrapper(self.page, self.report)
        self.assertEqual(self.invoke(report, deskew=True, field_pairs=True), report)
        self.assertEqual(self.capture.call_args.args[0][-2:], ["--deskew", "--field-pairs"])
        for corrupt in (dict(report, field_pairs=[]), dict(report, field_pairs_version=1),
                        dict(report, draft=dict(self.report, field_pairs=[self.report["field_pairs"][0]]))):
            with self.subTest(keys=corrupt.keys()), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(corrupt, deskew=True, field_pairs=True)
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(report, deskew=True)

    def test_dispatch_composes_with_other_draft_options(self):
        empty = report_for(self.page, field_pairs_version=1, field_pairs=[], paragraphs_version=1, paragraphs=[])
        for mode, baseline in (("classify_script", "script-slant-v2"), ("compare_lines", "compare-lines-v2")):
            with self.subTest(mode=mode):
                report = dict(empty, baseline=baseline)
                self.capture.return_value = wire(report)
                workers = (dict(revcity=Path("/revcity"), revcity_pin="a" * 64) if mode == "compare_lines" else {})
                with patch.object(page_runner, "_worker_digest", return_value="a" * 64):
                    actual, _ = page_runner.invoke(Path("/fake"), self.page, Path("/vision"),
                                                   field_pairs=True, paragraphs=True, **{mode: True}, **workers)
                self.assertEqual(actual, report)
                self.assertIn("--" + mode.replace("_", "-"), self.capture.call_args.args[0])
                self.assertEqual(self.capture.call_args.args[0][-2:], ["--paragraphs", "--field-pairs"])

    def test_rejects_malformed_entries_and_bad_references(self):
        first, second = self.report["field_pairs"]
        cases = [None, {}, [first], [first, None], [first, first, second],
                 [{k: v for k, v in first.items() if k != "reason"}, second]]
        cases.extend([dict(first, **{key: value}), second] for key, value in (
            ("id", "field-2"), ("label_line_id", []), ("label_line_id", "line-0"),
            ("label_line_id", "line-5"), ("value_line_id", "line-2"), ("value_line_id", "line-1"),
            ("value_line_id", "line-4"), ("value_line_id", "line-6"),
            ("column", True), ("column", 1.0), ("column", 2),
            ("pixel_bounds", [3, 8, 13.0, 7]), ("pixel_bounds", [3, 8, 12, 7]),
            ("pixel_bounds", [3, 8, 18, 7]), ("pixel_bounds", [3, 8, 13, 7, 0]),
            ("reason", "vertical_gap"), ("text", None), ("label_text", "synthetic"),
        ))
        for pairs in cases:
            with self.subTest(pairs=pairs), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(dict(self.report, field_pairs=pairs), field_pairs=True)

    def test_rejects_reordered_and_reused_lines_even_with_sequential_pair_ids(self):
        first, second = self.report["field_pairs"]
        reverse = [dict(second, id="field-1"), dict(first, id="field-2")]
        reused = [dict(first, label_line_id="line-1", value_line_id="line-2", pixel_bounds=[1, 1, 11, 10]),
                  dict(first, id="field-2")]
        for pairs in (reverse, reused):
            with self.subTest(pairs=pairs), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(dict(self.report, field_pairs=pairs), field_pairs=True)

    def test_rejects_nonempty_pairs_on_grid_pages(self):
        grid = dict(horizontal=[[31, 32], [34, 35], [38, 39]], vertical=[[0, 1], [9, 10], [19, 20]])
        for y, end in grid["horizontal"]:
            self.page.paste(42, (0, y, 20, end))
        for x, end in grid["vertical"]:
            self.page.paste(42, (x, 31, end, 39))
        grid_report = dict(self.report, grid=grid, page_sha256=sha256(self.page.tobytes()).hexdigest())
        empty = dict(grid_report, field_pairs=[])
        self.assertEqual(self.invoke(empty, field_pairs=True), empty)
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(grid_report, field_pairs=True)

    def test_pair_geometry_is_checked_independently_of_layout(self):
        for change, bounds in ((dict(column=2), [3, 8, 13, 7]),
                               (dict(pixel_bounds=[3, 12, 10, 3]), [3, 8, 10, 7]),
                               (dict(pixel_bounds=[2, 12, 10, 3]), [2, 8, 10, 7]),
                               (dict(pixel_bounds=[12, 12, 7, 3]), [3, 8, 16, 7]),
                               (dict(pixel_bounds=[6, 10, 10, 3]), [3, 8, 13, 5])):
            report = deepcopy(self.report)
            report["lines"][2].update(change)
            report["field_pairs"][0]["pixel_bounds"] = bounds
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "invalid draft"):
                page_runner._validate_field_pairs(report["field_pairs"], report["lines"])

    def test_an_intervening_line_breaks_repetition(self):
        pairs, lines = self.report["field_pairs"], self.report["lines"]
        lines.insert(3, dict(lines[0], id="extra", pixel_bounds=[1, 18, 9, 2]))
        with self.assertRaisesRegex(ValueError, "invalid draft"):
            page_runner._validate_field_pairs(pairs, lines)

    def test_repetition_is_required_in_each_participating_column(self):
        pairs, lines = self.report["field_pairs"], self.report["lines"]
        page_runner._validate_field_pairs(pairs, lines)
        lines[3]["column"] = lines[4]["column"] = pairs[1]["column"] = 2
        with self.assertRaisesRegex(ValueError, "invalid draft"):
            page_runner._validate_field_pairs(pairs, lines)
