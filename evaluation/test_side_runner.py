"""Synthetic side-field reports; no draft binary or OCR worker is launched."""

from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import page_runner
from evaluation.test_pages import report_for, wire
from evaluation.test_skew import wrapper


def fixture(first_value_top=8, *, extra_label_top=None):
    page = Image.new("L", (100, 100), 255)
    labels = [[10, 10, 22, 6], [10, 35, 22, 6], [10, 65, 22, 6]]
    label_indices = [1, 2, 3]
    annotations = dict(side_fields_version=1)
    if extra_label_top is not None:
        extra = [10, extra_label_top, 22, 6]
        labels = sorted([*labels, extra], key=lambda box: box[1])
        missing = labels.index(extra) + 1
        label_indices = [index for index in range(1, 5) if index != missing]
        annotations.update(side_fields_version=2, unpaired_label_line_id=f"line-{missing}")
    boxes = labels + [[62, first_value_top, 32, 4], [62, 36, 32, 8], [62, 65, 32, 6]]
    lines = []
    for number, (x, y, w, h) in enumerate(boxes, 1):
        page.paste(42, (x, y, x + w, y + h))
        key = f"line-{number}"
        lines.append(dict(id=key, column=1 if number <= len(labels) else 2, cell=None,
                          pixel_bounds=[x, y, w, h],
                          region=dict(id=key, kind="print", bbox=[100 * n for n in (x, y, w, h)]),
                          status="manual", action="manual", text=None, attempts=[], engines=[],
                          missing=["apple_vision"], detection="primary", policy="local-lines-v1", origin="detected"))
    edges = sorted({0, 100} | {edge for _, y, _, h in boxes for edge in (y, y + h)})
    uncovered = []
    for top, bottom in zip(edges, edges[1:]):
        spans = sorted((x, x + w) for x, y, w, h in boxes if y <= top < y + h)
        for (_, left), (right, _) in zip([(0, 0), *spans], [*spans, (100, 100)]):
            uncovered.append([left, top, right - left, bottom - top])
    unions = ([10, first_value_top, 84, 16 - first_value_top], [10, 35, 84, 9], [10, 65, 84, 6])
    side_fields = [dict(id=f"side-{i}", label_line_id=f"line-{label}",
                        value_line_id=f"line-{i + len(labels)}", pixel_bounds=box, reason="aligned_columns")
                   for i, (label, box) in enumerate(zip(label_indices, unions), 1)]
    return page, report_for(page, layout_status="Scanned", reason=None, detected=boxes,
                            lines=lines, uncovered=uncovered, gutter=[32, 62],
                            side_fields=side_fields, **annotations)


class SideRunnerTests(unittest.TestCase):
    def setUp(self):
        self.page, self.report = fixture()
        self.capture = self.enterContext(patch.object(page_runner, "_capture"))

    def invoke(self, report, vision=None, **options):
        self.capture.return_value = wire(report)
        return page_runner.invoke(Path("/fake"), self.page, vision, **options)[0]

    def test_opt_in_is_additive_and_strict(self):
        plain = {k: v for k, v in self.report.items() if k not in ("side_fields", "side_fields_version")}
        self.assertEqual(self.invoke(plain), plain)
        self.assertNotIn("--side-fields", self.capture.call_args.args[0])
        self.assertEqual(self.invoke(self.report, side_fields=True), self.report)
        self.assertEqual(self.capture.call_args.args[0].count("--side-fields"), 1)
        empty = dict(self.report, side_fields=[])
        self.assertEqual(self.invoke(empty, side_fields=True), empty)
        partial_headers = (dict(plain, side_fields_version=1), dict(plain, side_fields=[]))
        for report in (plain, *partial_headers,
                       *(dict(self.report, side_fields_version=v) for v in (True, 1.0, 2, "1"))):
            with self.subTest(report=report.keys(), version=report.get("side_fields_version")), \
                    self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(report, side_fields=True)
        for report in (self.report, *partial_headers):
            with self.subTest(report=report.keys()), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(report)
        self.capture.reset_mock()
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(plain, side_fields=1)
        self.capture.assert_not_called()

    def test_missing_value_opt_in_and_equal_counts(self):
        options = dict(side_fields=True, allow_missing_value=True)
        v2 = dict(self.report, side_fields_version=2, unpaired_label_line_id=None)
        for report in (v2, dict(v2, side_fields=[])):
            self.assertEqual(self.invoke(report, **options), report)
        self.assertEqual(self.capture.call_args.args[0][-2:], ["--side-fields", "--allow-missing-value"])
        self.assertEqual(self.invoke(self.report, side_fields=True, allow_missing_value=False), self.report)
        self.assertNotIn("--allow-missing-value", self.capture.call_args.args[0])
        for corrupt in (self.report, {k: v for k, v in v2.items() if k != "unpaired_label_line_id"},
                        *(dict(v2, side_fields_version=v) for v in (True, 1, 2.0, "2")),
                        *(dict(v2, unpaired_label_line_id=v) for v in (False, 3, [], "line-2"))):
            with self.subTest(report=corrupt), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(corrupt, **options)
        for corrupt in (v2, dict(self.report, unpaired_label_line_id=None)):
            with self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(corrupt, side_fields=True)
        self.capture.reset_mock()
        for invalid in (dict(allow_missing_value=True),
                        *(dict(side_fields=True, allow_missing_value=v) for v in (1, 0, None, "true"))):
            with self.subTest(options=invalid), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(v2, **invalid)
        self.capture.assert_not_called()

    def test_recovery_preserves_order_and_references(self):
        options = dict(side_fields=True, allow_missing_value=True)
        self.page, earlier = fixture(extra_label_top=22)
        self.assertEqual(self.invoke(earlier, **options), earlier)
        self.page, report = fixture(extra_label_top=44)  # Touches a value but shares no pixels vertically.
        self.assertEqual(self.invoke(report, **options), report)
        first, second, third = report["side_fields"]
        for corrupt in (
            *(dict(report, unpaired_label_line_id=v) for v in
              (None, "line-1", "line-2", "line-4", "line-5", "line-8", "line-03")),
            dict(report, side_fields=[]),
            dict(report, side_fields=[first, third]),
            dict(report, side_fields=[second, first, third]),
            dict(report, side_fields=[first, second, dict(third, id="side-4")]),
            dict(report, side_fields=[first, second, dict(third, label_line_id="line-3")]),
            dict(report, side_fields=[first, second, dict(third, value_line_id="line-6")]),
        ):
            with self.subTest(report=corrupt), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(corrupt, **options)
        empty = dict(report, side_fields=[], unpaired_label_line_id=None)
        self.assertEqual(self.invoke(empty, **options), empty)
        v1 = {k: v for k, v in empty.items() if k != "unpaired_label_line_id"}
        v1["side_fields_version"] = 1
        self.assertEqual(self.invoke(v1, side_fields=True), v1)
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(dict(v1, side_fields=report["side_fields"]), side_fields=True)

    def test_rejects_edge_gaps_and_partial_overlaps(self):
        for value_top, extra_top in ((8, 1), (8, 80), (8, 43), (7, 50)):
            self.page, report = fixture(first_value_top=value_top, extra_label_top=extra_top)
            options = dict(side_fields=True, allow_missing_value=True)
            empty = dict(report, side_fields=[], unpaired_label_line_id=None)
            with self.subTest(value_top=value_top, extra_top=extra_top):
                self.assertEqual(self.invoke(empty, **options), empty)
                with self.assertRaisesRegex(RuntimeError, "draft failed"):
                    self.invoke(report, **options)

    def test_deskew_keeps_side_fields_only_in_corrected_draft(self):
        draft = dict(self.report, field_pairs_version=1, field_pairs=[])
        report = wrapper(self.page, draft)
        report["transform"]["reason"] = "no_skew"
        options = dict(deskew=True, field_pairs=True, side_fields=True)
        self.assertEqual(self.invoke(report, **options), report)
        self.assertEqual(self.capture.call_args.args[0][-3:], ["--deskew", "--field-pairs", "--side-fields"])
        for corrupt in (dict(report, side_fields=[]), dict(report, side_fields_version=1),
                        dict(report, draft=dict(draft, side_fields=draft["side_fields"][:2]))):
            with self.subTest(keys=corrupt.keys()), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(corrupt, **options)
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(report, deskew=True, field_pairs=True)

    def test_deskew_missing_value_metadata_stays_in_corrected_draft(self):
        draft = dict(self.report, side_fields_version=2, unpaired_label_line_id=None)
        report = wrapper(self.page, draft)
        report["transform"]["reason"] = "no_skew"
        options = dict(deskew=True, side_fields=True, allow_missing_value=True)
        self.assertEqual(self.invoke(report, **options), report)
        self.assertEqual(self.capture.call_args.args[0][-3:], ["--deskew", "--side-fields", "--allow-missing-value"])
        for corrupt in (dict(report, unpaired_label_line_id=None), dict(report, side_fields_version=2),
                        dict(report, draft=dict(draft, unpaired_label_line_id="line-2")),
                        dict(report, draft=self.report)):
            with self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(corrupt, **options)
        with self.assertRaisesRegex(RuntimeError, "draft failed"):
            self.invoke(report, deskew=True, side_fields=True)

    def test_composes_with_script_compare_and_annotation_flags(self):
        empty = report_for(self.page, side_fields_version=1, side_fields=[],
                           field_pairs_version=1, field_pairs=[], paragraphs_version=1, paragraphs=[])
        for mode, baseline in (("classify_script", "script-slant-v2"), ("compare_lines", "compare-lines-v2")):
            for allow in (False, True):
                with self.subTest(mode=mode, allow=allow), \
                        patch.object(page_runner, "_worker_digest", return_value="a" * 64):
                    report = dict(empty, baseline=baseline)
                    expected_flags = ["--paragraphs", "--field-pairs", "--side-fields"]
                    if allow:
                        report.update(side_fields_version=2, unpaired_label_line_id=None)
                        expected_flags.append("--allow-missing-value")
                    actual = self.invoke(report, Path("/vision"), revcity=Path("/revcity"),
                                         revcity_pin="a" * 64, side_fields=True, field_pairs=True,
                                         paragraphs=True, allow_missing_value=allow, **{mode: True})
                    self.assertEqual(actual, report)
                    argv = self.capture.call_args.args[0]
                    self.assertIn("--" + mode.replace("_", "-"), argv)
                    self.assertEqual(argv[-len(expected_flags):], expected_flags)

    def test_rejects_malformed_entries_incomplete_and_misordered_links(self):
        first, second, third = self.report["side_fields"]
        cases = [None, {}, [first, second], [first, second, third, third], [None, second, third],
                 [dict(second, id="side-1"), dict(first, id="side-2"), third],
                 [{k: v for k, v in first.items() if k != "reason"}, second, third]]
        cases.extend([dict(first, **{key: value}), second, third] for key, value in (
            ("id", "side-2"), ("label_line_id", []), ("label_line_id", "line-2"),
            ("label_line_id", "line-4"), ("value_line_id", "line-1"),
            ("value_line_id", "line-5"), ("value_line_id", "line-7"),
            ("pixel_bounds", [10, 8, 84.0, 8]), ("pixel_bounds", [10, 8, 84, True]),
            ("pixel_bounds", [10, 8, 83, 8]), ("pixel_bounds", [10, 9, 84, 7]),
            ("reason", "repeated_indent"), ("column", 1), ("text", None), ("label_text", "synthetic"),
        ))
        for pairs in cases:
            with self.subTest(pairs=pairs), self.assertRaisesRegex(RuntimeError, "draft failed"):
                self.invoke(dict(self.report, side_fields=pairs), side_fields=True)

    def test_nonempty_requires_two_columns_of_at_least_three_without_grid_or_cells(self):
        validate = page_runner._validate_side_fields
        lines, pairs, gutter = (self.report[key] for key in ("lines", "side_fields", "gutter"))
        grid = dict(horizontal=[[0, 1], [79, 80]], vertical=[[0, 1], [99, 100]])
        validate([], lines, None, grid)
        uneven = [*lines[:2], *lines[3:], dict(lines[2], column=2, pixel_bounds=[62, 82, 32, 6])]
        for links, members, split, rules in (
            (pairs, lines, None, None), (pairs, lines, gutter, grid),
            (pairs, [dict(lines[0], cell=[1, 1]), *lines[1:]], gutter, None),
            (pairs, uneven, gutter, None), (pairs[:2], lines[:2] + lines[3:5], gutter, None),
            (pairs, [dict(lines[0], column=3), *lines[1:]], gutter, None),
        ):
            with self.subTest(members=members, split=split, rules=rules), \
                    self.assertRaisesRegex(ValueError, "invalid draft"):
                validate(links, members, split, rules)

    def test_recovery_requires_one_extra_left_label_and_three_values_without_grid(self):
        _, report = fixture(extra_label_top=50)
        lines, pairs, gutter = (report[key] for key in ("lines", "side_fields", "gutter"))
        grid = dict(horizontal=[[0, 1], [79, 80]], vertical=[[0, 1], [99, 100]])
        extra = dict(lines[0], id="line-8", pixel_bounds=[10, 80, 22, 6])
        # Keep total line count unchanged but move labels to the right.
        extra_right = [*lines[:2], *lines[4:],
                       dict(lines[2], column=2, pixel_bounds=[62, 80, 32, 6]),
                       dict(lines[3], column=2, pixel_bounds=[62, 90, 32, 6])]
        for links, members, split, rules in (
            (pairs, lines, None, None), (pairs, lines, gutter, grid),
            (pairs, [*lines[:4], extra, *lines[4:]], gutter, None),
            (pairs, extra_right, gutter, None),
            (pairs[:2], lines[:3] + lines[4:6], gutter, None),
        ):
            with self.subTest(members=members, split=split, rules=rules), \
                    self.assertRaisesRegex(ValueError, "invalid draft"):
                page_runner._validate_side_fields(links, members, split, rules,
                                                  unpaired_label_line_id=report["unpaired_label_line_id"])

    def test_checks_overlap_even_if_layout_and_reported_union_are_valid(self):
        # At y=8 the fixture passes with exactly half the shorter height.
        for y in (7, 6):  # less than half, then just touching
            self.page, report = fixture(first_value_top=y)
            empty = dict(report, side_fields=[])
            with self.subTest(y=y):
                self.assertEqual(self.invoke(empty, side_fields=True), empty)
                with self.assertRaisesRegex(RuntimeError, "draft failed"):
                    self.invoke(report, side_fields=True)

    def test_rejects_overlapping_row_boxes_even_when_each_column_is_disjoint(self):
        report = deepcopy(self.report)
        report["lines"][1]["pixel_bounds"][1] = 17
        report["lines"][4]["pixel_bounds"][1] = 14
        report["side_fields"][1]["pixel_bounds"] = [10, 14, 84, 9]
        with self.assertRaisesRegex(ValueError, "invalid draft"):
            page_runner._validate_side_fields(report["side_fields"], report["lines"], report["gutter"])

    def test_rejects_overlapping_lines_within_a_column(self):
        report = deepcopy(self.report)
        report["lines"][3]["pixel_bounds"] = [62, 8, 32, 30]
        report["side_fields"][0]["pixel_bounds"] = [10, 8, 84, 30]
        with self.assertRaisesRegex(ValueError, "invalid draft"):
            page_runner._validate_side_fields(report["side_fields"], report["lines"], report["gutter"])
