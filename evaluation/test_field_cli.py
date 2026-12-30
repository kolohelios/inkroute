"""Packaged acceptance: INKROUTE_DRAFT_BIN=... python -B -m unittest evaluation.test_field_cli."""

from io import BytesIO
import json
import struct
import unittest

from PIL import Image, ImageOps

from evaluation import test_draft_cli as packaged


FIELDS = "--field-pairs"
FIELD_KEYS = {"field_pairs_version", "field_pairs"}
SIZE = (160, 168)


def _pair(x, y):
    # Ten pixels of indent and ten blank rows between label and value.
    return [[x, y, 65, 10], [x + 10, y + 20, 65, 10]]


# The first line is unpaired; successive pairs have 36 blank rows between them.
BOXES = [[20, 8, 65, 10], *_pair(20, 54), *_pair(20, 120)]


def _page(boxes, size=SIZE):
    page = Image.new("L", size, 255)
    for x, y, w, h in boxes:
        page.paste(0, (x, y, x + w, y + h))
    return page


def _png(page):
    with BytesIO() as stream:
        page.save(stream, format="PNG")
        return stream.getvalue()


def _field(number, label, column, x, y):
    return dict(id=f"field-{number}", label_line_id=f"line-{label}",
                value_line_id=f"line-{label + 1}", column=column,
                pixel_bounds=[x, y, 75, 30], reason="repeated_indent")


EXPECTED = [_field(1, 2, 1, 20, 54), _field(2, 4, 1, 20, 120)]


class FieldCLITests(unittest.TestCase):
    # Reuse the real packaged launcher and its audited synthetic worker, not its tests.
    setUp = packaged.DraftCLITests.setUp
    invoke = packaged.DraftCLITests.invoke

    def _report(self, png, *options):
        result = self.invoke(*packaged.DRAFT, *options, data=png)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertTrue(result.stdout.endswith(b"\n"))
        return json.loads(result.stdout)

    def _check_additive(self, plain, opted_in, expected):
        self.assertTrue(FIELD_KEYS.isdisjoint(plain))
        self.assertEqual(opted_in["draft_version"], 1)
        version = opted_in["field_pairs_version"]
        self.assertIs(type(version), int)
        self.assertEqual(version, 1)
        # Exact records: ordered, disjoint references and bounds, with no text keys.
        self.assertEqual(opted_in["field_pairs"], expected)
        for field in opted_in["field_pairs"]:
            self.assertIs(type(field["column"]), int)
        self.assertEqual({k: v for k, v in opted_in.items() if k not in FIELD_KEYS}, plain)

    def _check_lines(self, report, boxes, columns):
        self.assertEqual(report["detected"], boxes)
        self.assertEqual([(line["id"], line["column"], line["pixel_bounds"]) for line in report["lines"]],
                         [(f"line-{i}", column, box)
                          for i, (column, box) in enumerate(zip(columns, boxes), 1)])

    def test_fields_only_add_references_and_preserve_worker_frames(self):
        page = _page(BOXES)
        png = _png(page)
        frames = bytearray()
        for x, y, w, h in BOXES:
            tile = ImageOps.expand(page.crop((x, y, x + w, y + h)), 12, fill=255)
            frames += struct.pack(">4sII", b"INK1", *tile.size) + tile.tobytes()

        audit = self.root / "frames"
        for recognized in (False, True):
            with self.subTest(recognized=recognized):
                options = self.worker_args if recognized else ()
                plain = self._report(png, *options)
                if recognized:
                    self.assertEqual(audit.read_bytes(), frames)
                    audit.unlink()
                grouped = self._report(png, *options, FIELDS)
                self._check_additive(plain, grouped, EXPECTED)
                self._check_lines(grouped, BOXES, [1] * len(BOXES))
                for line in grouped["lines"]:
                    if recognized:
                        self.assertEqual((line["status"], line["text"], len(line["attempts"])),
                                         ("text", "synthetic candidate", 1))
                    else:
                        self.assertEqual((line["action"], line["status"], line["text"], line["attempts"]),
                                         ("manual", "manual", None, []))
                if recognized:
                    self.assertEqual(audit.read_bytes(), frames)
                else:
                    self.assertFalse(audit.exists())

    def test_repetition_is_required_in_each_column(self):
        for left, right, expected in (
            (_pair(20, 54), _pair(150, 54), []),
            (_pair(20, 54), _pair(150, 54) + _pair(150, 120),
             [_field(1, 3, 2, 150, 54), _field(2, 5, 2, 150, 120)]),
        ):
            with self.subTest(right_lines=len(right)):
                boxes = left + right
                png = _png(_page(boxes, (250, 168)))
                grouped = self._report(png, FIELDS)
                self._check_additive(self._report(png), grouped, expected)
                self._check_lines(grouped, boxes, [1] * len(left) + [2] * len(right))

    def test_aligned_lines_and_grid_pages_do_not_produce_fields(self):
        aligned = [[20, y, w, h] for _, y, w, h in BOXES]
        png = _png(_page(aligned))
        grouped = self._report(png, FIELDS)
        self._check_additive(self._report(png), grouped, [])
        self._check_lines(grouped, aligned, [1] * len(aligned))

        # Keep the same positive lines above a ruled grid: even these otherwise
        # eligible lines must not produce fields on a grid page.
        page = _page(BOXES, (160, 240))
        horizontal = [[161, 163], [187, 189], [213, 215]]
        vertical = [[16, 18], [80, 82], [142, 144]]
        for top, bottom in horizontal:
            page.paste(145, (16, top, 144, bottom))
        for left, right in vertical:
            page.paste(145, (left, 161, right, 215))
        png = _png(page)
        grouped = self._report(png, FIELDS)
        self._check_additive(self._report(png), grouped, [])
        self.assertEqual(grouped["grid"], dict(horizontal=horizontal, vertical=vertical))
        self._check_lines(grouped, BOXES, [1] * len(BOXES))

    def test_blank_and_attempt_limited_drafts_have_empty_fields(self):
        # Nine otherwise eligible pairs exceed the 32-attempt comparison budget.
        blocked = [box for i in range(9) for box in _pair(20, 8 + 66 * i)]
        for reason, boxes, size, options in (
            ("no_lines", [], SIZE, self.worker_args),
            ("attempt_limit", blocked, (160, 580),
             (packaged.COMPARE, *self.worker_args, *self.revcity_args)),
        ):
            with self.subTest(reason=reason):
                png = _png(_page(boxes, size))
                grouped = self._report(png, *options, FIELDS)
                self._check_additive(self._report(png, *options), grouped, [])
                self.assertEqual((grouped["reason"], grouped["detected"], grouped["lines"]),
                                 (reason, boxes, []))
                self.assertFalse((self.root / "frames").exists())

    def test_paragraphs_and_classification_coexist_with_fields(self):
        png = _png(_page(BOXES))
        options = ("--paragraphs", packaged.CLASSIFY)
        plain = self._report(png, *options)
        grouped = self._report(png, FIELDS, *options)
        self._check_additive(plain, grouped, EXPECTED)
        self._check_lines(grouped, BOXES, [1] * len(BOXES))
        self.assertEqual((grouped["baseline"], grouped["paragraphs_version"]), ("script-slant-v2", 1))
        self.assertTrue(grouped["paragraphs"])
        for line in grouped["lines"]:
            self.assertIn("classification", line)
            self.assertEqual((line["status"], line["text"], line["attempts"]), ("manual", None, []))
        self.assertFalse((self.root / "frames").exists())

    def test_deskew_wraps_the_v1_fields_without_adding_v2_fields(self):
        png = _png(_page(BOXES))
        plain = self._report(png, "--deskew")
        grouped = self._report(png, "--deskew", FIELDS)
        self.assertEqual((grouped["draft_version"], grouped["baseline"]), (2, "deskew-v1"))
        self.assertTrue(FIELD_KEYS.isdisjoint(grouped))
        self.assertEqual(grouped["transform"]["slope_per_mille"], 0)
        self.assertEqual(grouped["source_detected"], BOXES)
        self._check_additive(plain["draft"], grouped["draft"], EXPECTED)
        self._check_lines(grouped["draft"], BOXES, [1] * len(BOXES))
        self.assertEqual(dict(grouped, draft=plain["draft"]), plain)

    def test_field_flag_is_strict_and_still_requires_allow(self):
        png = _png(_page(BOXES))
        for args in (
            ("draft", "--page", "7", FIELDS),
            (*packaged.DRAFT, FIELDS, "--paragraphs", FIELDS),
            (*packaged.DRAFT, FIELDS, "true"),
            (*packaged.DRAFT, FIELDS + "=true"),
        ):
            with self.subTest(args=args):
                result = self.invoke(*args, *self.worker_args, data=png)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b"", b"inkroute draft: usage\n"))
        self.assertFalse((self.root / "frames").exists())
