"""Packaged acceptance: INKROUTE_DRAFT_BIN=... python -B -m unittest evaluation.test_paragraph_cli."""

from io import BytesIO
import json
import struct
import unittest

from PIL import Image, ImageOps

from evaluation import test_deskew_cli as deskew
from evaluation import test_draft_cli as packaged


PARAGRAPHS = "--paragraphs"
BOXES = [[17, y, 58, 10] for y in (8, 21, 80, 93)]


def _page_with_lines(boxes, size):
    page = Image.new("L", size, 255)
    for shade, (x, y, w, h) in enumerate(boxes, 40):
        page.paste(shade, (x, y, x + w, y + h))
    return page


def _png(page):
    with BytesIO() as stream:
        page.save(stream, format="PNG")
        return stream.getvalue()


class ParagraphCLITests(unittest.TestCase):
    # Share only the packaged launcher and audited worker fixture.
    setUp = packaged.DraftCLITests.setUp
    invoke = packaged.DraftCLITests.invoke

    def _report(self, png, *options):
        result = self.invoke(*packaged.DRAFT, *options, data=png)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertTrue(result.stdout.endswith(b"\n"))
        return json.loads(result.stdout)

    def _take_paragraphs(self, report):
        self.assertEqual(report["draft_version"], 1)
        version = report.pop("paragraphs_version")
        self.assertIs(type(version), int)
        self.assertEqual(version, 1)
        paragraphs = report.pop("paragraphs")
        self.assertIsInstance(paragraphs, list)
        return paragraphs

    def _check_groups(self, paragraphs, report, *, recognized):
        self.assertEqual(report["detected"], BOXES)
        self.assertEqual(len(paragraphs), 2)
        for i, (paragraph, y) in enumerate(zip(paragraphs, (8, 80)), 1):
            lines = report["lines"][2 * (i - 1):2 * i]
            self.assertEqual([(line["status"], line["text"], len(line["attempts"])) for line in lines],
                             [("text", "synthetic candidate", 1) if recognized else ("manual", None, 0)] * 2)
            self.assertEqual(paragraph, dict(
                id=f"paragraph-{i}", line_ids=[f"line-{2 * i - 1}", f"line-{2 * i}"],
                pixel_bounds=[17, y, 58, 23], column=1, cell=None,
                start_reason="page_start" if i == 1 else "vertical_gap",
                text=" ".join(line["text"] for line in lines) if recognized else None,
            ))

    def test_grouping_preserves_draft_and_original_worker_frames(self):
        page = _page_with_lines(BOXES, (128, 112))
        png = _png(page)
        expected_frames = bytearray()
        for x, y, w, h in BOXES:
            tile = ImageOps.expand(page.crop((x, y, x + w, y + h)), 12, fill=255)
            expected_frames += struct.pack(">4sII", b"INK1", *tile.size) + tile.tobytes()

        audit = self.root / "frames"
        for recognized in (False, True):
            with self.subTest(recognized=recognized):
                options = self.worker_args if recognized else ()
                plain = self._report(png, *options)
                if recognized:
                    self.assertEqual(audit.read_bytes(), expected_frames)
                    audit.unlink()
                grouped = self._report(png, *options, PARAGRAPHS)
                paragraphs = self._take_paragraphs(grouped)
                self.assertEqual(grouped, plain)
                self._check_groups(paragraphs, grouped, recognized=recognized)
                if recognized:
                    self.assertEqual(audit.read_bytes(), expected_frames)
                else:
                    self.assertFalse(audit.exists())

    def test_classify_and_blocked_compare_keep_their_baselines(self):
        classified = self._report(self.png, packaged.CLASSIFY, PARAGRAPHS)
        paragraphs = self._take_paragraphs(classified)
        self.assertEqual(classified, self._report(self.png, packaged.CLASSIFY))
        self.assertEqual(classified["baseline"], "script-slant-v2")
        self.assertEqual([line_id for group in paragraphs for line_id in group["line_ids"]],
                         [line["id"] for line in classified["lines"]])
        self.assertTrue(all(group["text"] is None for group in paragraphs))

        boxes = [[17, 8 + 13 * i, 58, 10] for i in range(17)]
        png = _png(_page_with_lines(boxes, (128, 240)))
        options = (packaged.COMPARE, *self.worker_args, *self.revcity_args)
        grouped = self._report(png, *options, PARAGRAPHS)
        self.assertEqual(self._take_paragraphs(grouped), [])
        self.assertEqual(grouped, self._report(png, *options))
        self.assertEqual((grouped["baseline"], grouped["reason"], grouped["detected"], grouped["lines"]),
                         ("compare-lines-v2", "attempt_limit", boxes, []))
        self.assertFalse((self.root / "frames").exists())

    def test_deskew_nests_paragraph_fields_only_in_corrected_draft(self):
        png = _png(deskew._tilted_page(80))
        grouped = self._report(png, deskew.DESKEW, PARAGRAPHS)
        plain = self._report(png, deskew.DESKEW)
        self.assertEqual((grouped["draft_version"], grouped["baseline"]), (2, "deskew-v1"))
        self.assertTrue({"paragraphs_version", "paragraphs"}.isdisjoint(grouped))
        self.assertGreater(grouped["transform"]["slope_per_mille"], 0)
        draft = grouped["draft"]
        paragraphs = self._take_paragraphs(draft)
        self.assertEqual(grouped, plain)
        self.assertEqual(len(draft["lines"]), 5)
        self.assertEqual([line_id for group in paragraphs for line_id in group["line_ids"]],
                         [line["id"] for line in draft["lines"]])
        self.assertTrue(all(group["text"] is None for group in paragraphs))
        self.assertFalse((self.root / "frames").exists())

    def test_multiline_cell_does_not_join_neighbor(self):
        boxes = [[28, 17, 23, 7], [28, 27, 21, 7], [68, 17, 21, 7], [68, 44, 21, 7]]
        page = _page_with_lines(boxes, (159, 81))
        for y in (12, 38, 64):
            page.paste(145, (23, y, 107, y + 2))
        for x in (23, 62, 105):
            page.paste(145, (x, 12, x + 2, 66))
        report = self._report(_png(page), PARAGRAPHS)
        self.assertEqual([(p["cell"], p["line_ids"]) for p in report["paragraphs"]], [
            ([1, 1], ["line-1", "line-2"]), ([1, 2], ["line-3"]), ([2, 2], ["line-4"])])

    def test_blank_page_emits_empty_paragraphs(self):
        png = _png(Image.new("L", (128, 112), 255))
        grouped = self._report(png, *self.worker_args, PARAGRAPHS)
        self.assertEqual(self._take_paragraphs(grouped), [])
        self.assertEqual(grouped, self._report(png, *self.worker_args))
        self.assertEqual((grouped["reason"], grouped["lines"]), ("no_lines", []))
        self.assertFalse((self.root / "frames").exists())

    def test_paragraph_flag_is_strict_and_still_requires_allow(self):
        for args in (
            ("draft", "--page", "7", PARAGRAPHS),
            (*packaged.DRAFT, PARAGRAPHS, PARAGRAPHS),
            (*packaged.DRAFT, PARAGRAPHS, "true"),
            (*packaged.DRAFT, PARAGRAPHS, ""),
            (*packaged.DRAFT, PARAGRAPHS + "=true"),
        ):
            with self.subTest(args=args):
                result = self.invoke(*args, *self.worker_args, data=self.png)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b"", b"inkroute draft: usage\n"))
        result = self.invoke(*packaged.DRAFT, *self.worker_args, PARAGRAPHS, data=b"")
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b"", b"inkroute draft: invalid_image\n"))
        self.assertFalse((self.root / "frames").exists())
