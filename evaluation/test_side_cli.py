"""Packaged acceptance: INKROUTE_DRAFT_BIN=... python -B -m unittest evaluation.test_side_cli."""

import json
import struct
import unittest

from PIL import ImageOps

from evaluation.side_fields import side_field_pages
from evaluation import test_draft_cli as packaged
from evaluation import test_field_cli as stacked


SIDE = "--side-fields"
MISSING = "--allow-missing-value"
SIDE_KEYS = {"side_fields_version", "side_fields"}
UNPAIRED = "unpaired_label_line_id"
SIDE_V2_KEYS = SIDE_KEYS | {UNPAIRED}
SIZE = (300, 190)
LEFT = [[15, 20, 55, 10], [15, 70, 65, 10], [15, 120, 60, 10]]
RIGHT = [[155, 20, 115, 10], [155, 70, 120, 10], [155, 120, 110, 10]]
BOXES = LEFT + RIGHT
GUTTER = [80, 155]


def _link(number, label, value, box):
    return dict(id=f"side-{number}", label_line_id=f"line-{label}", value_line_id=f"line-{value}",
                pixel_bounds=box, reason="aligned_columns")


def _expected(bounds):
    return [_link(i, i, i + 3, box) for i, box in enumerate(bounds, 1)]


def _frames(page, boxes):
    frames = bytearray()
    for x, y, w, h in boxes:
        tile = ImageOps.expand(page.crop((x, y, x + w, y + h)), 12, fill=255)
        frames += struct.pack(">4sII", b"INK1", *tile.size) + tile.tobytes()
    return frames


EXPECTED = _expected([[15, 20, 255, 10], [15, 70, 260, 10], [15, 120, 250, 10]])
FOUR_LEFT = LEFT + [[15, 170, 65, 10]]
FOUR_RIGHT = RIGHT + [[155, 170, 115, 10]]
MISSING_RIGHT = [FOUR_RIGHT[i] for i in (0, 2, 3)]
RECOVERED = [
    _link(i, label, i + 4, box)
    for i, (label, box) in enumerate(
        [(1, [15, 20, 255, 10]), (3, [15, 120, 250, 10]), (4, [15, 170, 255, 10])], 1)
]


class SideFieldCLITests(unittest.TestCase):
    setUp = packaged.DraftCLITests.setUp
    invoke = packaged.DraftCLITests.invoke

    def _report(self, png, *options):
        result = self.invoke(*packaged.DRAFT, *options, data=png)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertTrue(result.stdout.endswith(b"\n"))
        return json.loads(result.stdout)

    def _assert_additive(self, plain, opted_in, expected):
        self.assertTrue(SIDE_V2_KEYS.isdisjoint(plain))
        self.assertEqual(opted_in["draft_version"], 1)
        self.assertIs(type(opted_in["side_fields_version"]), int)
        self.assertEqual(opted_in["side_fields_version"], 1)
        # Exact records also prohibit column and text keys.
        self.assertEqual(opted_in["side_fields"], expected)
        self.assertEqual({k: v for k, v in opted_in.items() if k not in SIDE_KEYS}, plain)

    def _assert_v2(self, legacy, opted_in, expected, unpaired=None):
        self.assertNotIn(UNPAIRED, legacy)
        self.assertIs(type(opted_in["side_fields_version"]), int)
        self.assertEqual(opted_in, dict(legacy, side_fields_version=2, side_fields=expected,
                                       unpaired_label_line_id=unpaired))

    def test_rendered_missing_side_value(self):
        _, image, _, links = next(fixture for fixture in side_field_pages(native=False)
                                  if fixture[0] == "missing_side_value")
        png = stacked._png(image)
        plain = self._report(png)
        legacy = self._report(png, SIDE)
        self._assert_additive(plain, legacy, [])
        self.assertIsNotNone(plain["gutter"])
        self.assertIsNone(plain["grid"])
        self.assertEqual(len(plain["lines"]), 7)
        expected = []
        for i, (label, value) in enumerate(links, 1):
            x, y, _, h = plain["lines"][label]["pixel_bounds"]
            vx, vy, vw, vh = plain["lines"][value]["pixel_bounds"]
            top = min(y, vy)
            expected.append(_link(i, label + 1, value + 1,
                                  [x, top, vx + vw - x, max(y + h, vy + vh) - top]))
        self.assertEqual(len(expected), 3)
        self._assert_v2(legacy, self._report(png, SIDE, MISSING), expected, "line-2")

    def test_missing_value_preserves_worker_frames_and_report(self):
        boxes = FOUR_LEFT + MISSING_RIGHT
        page = stacked._page(boxes, SIZE)
        png = stacked._png(page)
        frames = _frames(page, boxes)
        audit = self.root / "frames"
        reports = []
        for flags in ((), (SIDE,), (SIDE, MISSING)):
            reports.append(self._report(png, *self.worker_args, *flags))
            self.assertEqual(audit.read_bytes(), frames)
            audit.unlink()
        plain, legacy, recovered = reports
        self.assertEqual((plain["gutter"], plain["grid"], plain["detected"]), (GUTTER, None, boxes))
        self._assert_additive(plain, legacy, [])
        self._assert_v2(legacy, recovered, RECOVERED, "line-2")

    def test_missing_value_inside_deskew_draft(self):
        png = stacked._png(stacked._page(FOUR_LEFT + MISSING_RIGHT, SIZE))
        options = ("--deskew", "--paragraphs", stacked.FIELDS)
        legacy = self._report(png, *options, SIDE)
        recovered = self._report(png, *options, SIDE, MISSING)
        self.assertEqual((recovered["draft_version"], recovered["baseline"]), (2, "deskew-v1"))
        self.assertTrue(SIDE_V2_KEYS.isdisjoint(recovered))
        self._assert_v2(legacy["draft"], recovered["draft"], RECOVERED, "line-2")
        self.assertEqual(dict(recovered, draft=legacy["draft"]), legacy)

    def test_missing_value_equal_counts_or_ineligible_layouts(self):
        for name, boxes, expected in (
            ("equal counts", BOXES, EXPECTED),
            ("equal counts with weak overlap", LEFT + [RIGHT[0], [155, 76, 120, 10], RIGHT[2]], []),
            ("leading missing", FOUR_LEFT + FOUR_RIGHT[1:], []),
            ("trailing missing", FOUR_LEFT + FOUR_RIGHT[:-1], []),
            ("multiple missing", FOUR_LEFT + [[15, 220, 65, 10]] + MISSING_RIGHT, []),
            ("extra value", LEFT + FOUR_RIGHT, []),
            ("only two values", LEFT + RIGHT[::2], []),
            ("weak remaining pair", FOUR_LEFT + [RIGHT[0], [155, 126, 110, 10], FOUR_RIGHT[3]], []),
            # The middle value pairs halfway with line-2 but clips line-3 by one pixel.
            ("ambiguous partial overlap", [*LEFT[:2], [15, 90, 60, 10], FOUR_LEFT[3],
                                          RIGHT[0], [155, 75, 120, 16], FOUR_RIGHT[3]], []),
            # Lines 3 and 4 both have eligible matches, but their row unions share two pixels.
            ("overlapping row unions", [*LEFT[:2], [15, 120, 60, 20], [15, 150, 65, 20],
                                        RIGHT[0], [155, 130, 110, 22], [155, 162, 115, 10]], []),
        ):
            with self.subTest(name=name):
                png = stacked._png(stacked._page(boxes, (300, 240)))
                legacy = self._report(png, SIDE)
                self.assertEqual((legacy["gutter"], legacy["grid"], legacy["detected"]),
                                 (GUTTER, None, boxes))
                self.assertEqual(legacy["side_fields"], expected)
                self._assert_v2(legacy, self._report(png, MISSING, SIDE), expected)

    def test_rendered_forms_and_aligned_prose(self):
        for key, image, _, links in side_field_pages(native=False):
            if key not in {"side_three_rows", "side_four_rows", "aligned_prose", "aligned_short_fragments"}:
                continue
            with self.subTest(key=key):
                report = self._report(stacked._png(image), SIDE)
                self.assertIsNotNone(report["gutter"])
                self.assertIsNone(report["reason"])
                self.assertEqual([(p["label_line_id"], p["value_line_id"]) for p in report["side_fields"]],
                                 [(f"line-{i + 1}", f"line-{j + 1}") for i, j in links])

    def test_offset_rows_preserve_ocr_and_worker_frames(self):
        # Overlap is exactly half the height for the last pair.
        boxes = LEFT + [[155, 22, 115, 10], [155, 67, 120, 10], [155, 125, 110, 10]]
        page = stacked._page(boxes, SIZE)
        png = stacked._png(page)
        expected = _expected([[15, 20, 255, 12], [15, 67, 260, 13], [15, 120, 250, 15]])
        frames = _frames(page, boxes)

        audit = self.root / "frames"
        for options in ((), self.worker_args):
            with self.subTest(worker=bool(options)):
                plain = self._report(png, *options)
                if options:
                    self.assertEqual(audit.read_bytes(), frames)
                    audit.unlink()
                grouped = self._report(png, *options, SIDE)
                self._assert_additive(plain, grouped, expected)
                self.assertEqual((grouped["gutter"], grouped["grid"], grouped["detected"]),
                                 (GUTTER, None, boxes))
                self.assertEqual(
                    [(line["id"], line["column"], line["pixel_bounds"]) for line in grouped["lines"]],
                    [(f"line-{i}", 1 if i <= 3 else 2, box) for i, box in enumerate(boxes, 1)],
                )
                if options:
                    self.assertEqual(audit.read_bytes(), frames)
                    self.assertEqual([(line["status"], line["text"], len(line["attempts"]))
                                      for line in grouped["lines"]],
                                     [("text", "synthetic candidate", 1)] * 6)
                else:
                    self.assertFalse(audit.exists())

    def test_composes_with_paragraphs_classification_field_pairs_and_deskew(self):
        options = ("--paragraphs", stacked.FIELDS, packaged.CLASSIFY)
        for boxes, size, expected_side, expected_stacked in (
            (BOXES, SIZE, EXPECTED, []),
            (stacked.BOXES, stacked.SIZE, [], stacked.EXPECTED),
        ):
            with self.subTest(side=bool(expected_side)):
                png = stacked._png(stacked._page(boxes, size))
                plain = self._report(png, *options)
                legacy = self._report(png, SIDE, *options)
                self._assert_additive(plain, legacy, expected_side)
                self._assert_v2(legacy, self._report(png, SIDE, MISSING, *options), expected_side)
                self.assertEqual(plain["paragraphs_version"], 1)
                self.assertTrue(plain["paragraphs"])
                self.assertEqual((plain["field_pairs_version"], plain["field_pairs"]),
                                 (1, expected_stacked))
                self.assertTrue(all("classification" in line for line in plain["lines"]))

        png = stacked._png(stacked._page(BOXES, SIZE))
        deskew = ("--deskew", "--paragraphs", stacked.FIELDS)
        plain = self._report(png, *deskew)
        grouped = self._report(png, *deskew, SIDE)
        self.assertEqual((grouped["draft_version"], grouped["baseline"]), (2, "deskew-v1"))
        self.assertTrue(SIDE_KEYS.isdisjoint(grouped))
        self.assertEqual(grouped["transform"]["slope_per_mille"], 0)
        self.assertEqual(grouped["source_detected"], BOXES)
        self._assert_additive(plain["draft"], grouped["draft"], EXPECTED)
        self.assertEqual(dict(grouped, draft=plain["draft"]), plain)

    def test_rejects_entire_gutter_layout_if_any_row_is_ineligible(self):
        for name, boxes, gutter in (
            ("missing middle value", LEFT + RIGHT[::2], GUTTER),
            ("only two rows", LEFT[:2] + RIGHT[:2], GUTTER),
            ("one overlap below half", LEFT + [RIGHT[0], [155, 76, 120, 10], RIGHT[2]], GUTTER),
            ("one misaligned start", LEFT + [RIGHT[0], [175, 70, 120, 10], RIGHT[2]], GUTTER),
            ("tight rows", [[x, 85 if y == 120 else y, w, h] for x, y, w, h in BOXES], GUTTER),
            ("equal-width long prose", [[x, y, 115, h] for x, y, _, h in BOXES], [130, 155]),
            ("values not longer", LEFT + [[155, y, w, h] for _, y, w, h in LEFT], GUTTER),
        ):
            with self.subTest(name=name):
                png = stacked._png(stacked._page(boxes, SIZE))
                plain = self._report(png)
                self.assertEqual((plain["gutter"], plain["grid"], plain["detected"]),
                                 (gutter, None, boxes))
                self._assert_additive(plain, self._report(png, SIDE), [])

    def test_spanning_line_grid_and_blank_do_not_produce_side_fields(self):
        spanning = stacked._page(BOXES + [[15, 160, 260, 10]], SIZE)
        grid = stacked._page(BOXES, SIZE)
        horizontal = [[y, y + 2] for y in (10, 55, 105, 155)]
        vertical = [[x, x + 2] for x in (5, 110, 288)]
        for top, bottom in horizontal:
            grid.paste(145, (5, top, 290, bottom))
        for left, right in vertical:
            grid.paste(145, (left, 10, right, 157))

        for name, page in (("spanning", spanning), ("grid", grid), ("blank", stacked._page([], SIZE))):
            with self.subTest(name=name):
                png = stacked._png(page)
                plain = self._report(png)
                self.assertIsNone(plain["gutter"])
                if name == "grid":
                    self.assertEqual(plain["grid"], dict(horizontal=horizontal, vertical=vertical))
                    self.assertEqual(plain["detected"], [box for row in zip(LEFT, RIGHT) for box in row])
                elif name == "blank":
                    self.assertEqual((plain["reason"], plain["detected"]), ("no_lines", []))
                else:
                    self.assertEqual(len(plain["detected"]), 4)
                legacy = self._report(png, SIDE)
                self._assert_additive(plain, legacy, [])
                self._assert_v2(legacy, self._report(png, SIDE, MISSING), [])

    def test_compare_attempt_limit_has_no_line_ids_to_link(self):
        # 18 detections would need 36 attempts, so no recognition worker runs.
        boxes = [[x, 20 + 50 * i, w, 10] for x, w in ((15, 65), (155, 115)) for i in range(9)]
        png = stacked._png(stacked._page(boxes, (300, 450)))
        options = (packaged.COMPARE, "--paragraphs", stacked.FIELDS, *self.worker_args, *self.revcity_args)
        plain = self._report(png, *options)
        self.assertEqual((plain["reason"], plain["gutter"], plain["detected"], plain["lines"]),
                         ("attempt_limit", GUTTER, boxes, []))
        legacy = self._report(png, *options, SIDE)
        self._assert_additive(plain, legacy, [])
        maximum = (*options, SIDE, MISSING)
        self.assertEqual(len(packaged.DRAFT[1:]) + len(maximum), 14)
        self._assert_v2(legacy, self._report(png, *maximum), [])
        # Neither form may silently drop an unknown trailing flag.
        for flags in ((*options, SIDE), maximum):
            extra = self.invoke(*packaged.DRAFT, *flags, "--extra", data=png)
            self.assertEqual((extra.returncode, extra.stdout, extra.stderr),
                             (2, b"", b"inkroute draft: usage\n"))
        self.assertFalse((self.root / "frames").exists())

    def test_flag_is_strict_and_still_requires_allow(self):
        png = stacked._png(stacked._page(BOXES, SIZE))
        for args in (
            ("draft", "--page", "7", SIDE),
            (*packaged.DRAFT, SIDE, stacked.FIELDS, SIDE),
            (*packaged.DRAFT, SIDE, "true"),
            (*packaged.DRAFT, SIDE + "=true"),
            (*packaged.DRAFT, MISSING),
            (*packaged.DRAFT, MISSING, SIDE, MISSING),
            (*packaged.DRAFT, SIDE, MISSING, "true"),
            (*packaged.DRAFT, SIDE, MISSING + "=true"),
            ("draft", "--page", "7", SIDE, MISSING),
        ):
            with self.subTest(args=args):
                result = self.invoke(*args, *self.worker_args, data=png)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b"", b"inkroute draft: usage\n"))
        self.assertFalse((self.root / "frames").exists())
