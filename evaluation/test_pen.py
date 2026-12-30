"""Portable tests for the synthetic pen development suite."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageFont

from evaluation import pages
from evaluation.pen_fixtures import _line, pen_pages
from evaluation.pen_strokes import glyph


KEYS = ("pen_upright", "pen_slanted", "pen_upright_joined", "pen_slanted_joined")
TARGETS = (("17 June 1846", "date"), ("My dear Nora,", "other"),
           ("The river is low.", "other"), ("Send word to me.", "other"),
           ("Elva Vale", "name"))


def pixel_hash(image):
    return sha256(image.tobytes()).hexdigest()


class PenTests(unittest.TestCase):
    def test_pen_pages_are_distinct_deterministic_and_font_free(self):
        with (patch.object(ImageFont, "load_default", side_effect=AssertionError("default font")) as default,
              patch.object(ImageFont, "truetype", side_effect=AssertionError("TrueType font")) as truetype):
            first, second = list(pen_pages()), list(pen_pages())
        default.assert_not_called()
        truetype.assert_not_called()

        def snapshot(fixtures):
            return [(key, pixel_hash(image), refs) for key, image, refs in fixtures]

        self.assertEqual(tuple(key for key, _, _ in first), KEYS)
        self.assertEqual(snapshot(first), snapshot(second))
        self.assertEqual(len({pixel_hash(image) for _, image, _ in first}), len(KEYS))
        for key, image, refs in first:
            with self.subTest(fixture=key):
                self.assertEqual((image.mode, image.size), ("L", (960, 800)))
                self.assertEqual(tuple((ref["text"], ref["field"]) for ref in refs), TARGETS)
                paper = Image.new("L", image.size, image.getpixel((0, 0)))
                ink = ImageChops.difference(image, paper)
                previous_bottom = 0
                for ref in refs:
                    self.assertEqual((ref["style"], ref["cell"]), ("script", None))
                    x, y, w, h = ref["box"]
                    right, bottom = x + w, y + h
                    self.assertTrue(0 < x < right < image.width)
                    self.assertTrue(0 < y < bottom < image.height)
                    self.assertGreaterEqual(y, previous_bottom)
                    box = (x, y, right, bottom)
                    self.assertEqual(ink.crop(box).getbbox(), (0, 0, w, h))
                    ink.paste(0, box)
                    previous_bottom = bottom
                self.assertIsNone(ink.getbbox(), "ink outside the reference boxes")

    def test_joining_only_changes_the_baseline_not_spacing_or_slant(self):
        variants = list(pen_pages())
        for separate, joined in zip(variants[:2], variants[2:], strict=True):
            self.assertEqual(separate[2], joined[2])
            diff = ImageChops.difference(separate[1], joined[1])
            for y in (105, 240, 375, 510, 645):
                band = (0, y - 9, diff.width, y + 10)
                self.assertIsNotNone(diff.crop(band).getbbox())
                diff.paste(0, band)
            self.assertIsNone(diff.getbbox())

    def test_off_page_mark_cannot_disappear_from_a_reference(self):
        advance, strokes = glyph("i")
        with patch("evaluation.pen_fixtures.glyph", return_value=(advance, (*strokes, ((0, -100),)))):
            with self.assertRaisesRegex(ValueError, "stroke outside"):
                _line("i", 100, 0, False, False)

    def test_lowercase_glyphs_join_at_the_baseline(self):
        lowercase = {char for text, _ in TARGETS for char in text if char.islower()}
        for char in sorted(lowercase):
            with self.subTest(char=char):
                advance, strokes = glyph(char)
                self.assertGreater(advance, 0)
                first = strokes[0]
                self.assertGreaterEqual(len(first), 2)
                self.assertEqual(tuple(first[0]), (0, 0))
                self.assertEqual(tuple(first[-1]), (advance, 0))

    def test_pen_benchmark_dispatch(self):
        expected_hashes = [pixel_hash(image) for _, image, _ in pen_pages()]
        with TemporaryDirectory() as tmp:
            binary, worker = (Path(tmp) / name for name in ("launcher", "vision"))
            for path in (binary, worker):
                path.write_bytes(path.name.encode())
                path.chmod(0o700)
            revcity = Path(tmp) / "inkroute-revcity"
            revcity.write_bytes(b"synthetic")
            revcity.chmod(0o700)
            paired = dict(compare_lines=True, revcity=revcity, revcity_pin="a" * 64)
            for vision, mode, options in ((worker, "vision", {}), (None, "portable_layout_only", {}),
                                          (worker, "comparison", paired)):
                with self.subTest(mode=mode):
                    seen = []

                    def run(launcher, image, worker_path, **kwargs):
                        self.assertEqual(kwargs, options)
                        self.assertEqual((launcher, worker_path), (binary, vision))
                        self.assertIsInstance(image, Image.Image)
                        self.assertEqual((image.mode, image.size), ("L", (960, 800)))
                        digest = pixel_hash(image)
                        seen.append(digest)
                        return dict(page_sha256=digest, layout_status="Unsplit", reason="unsplit",
                                    detected=[], lines=[]), 1

                    with patch.object(pages, "invoke", side_effect=run):
                        result = pages.benchmark(binary, vision, pen=True, **options)
                    self.assertEqual(seen, expected_hashes)
                    self.assertEqual((result["protocol"], result["mode"]), ("synthetic-pen-v1", mode))
                    self.assertEqual(tuple(row["fixture"] for row in result["pages"]), KEYS)
                    if mode == "comparison":
                        self.assertEqual(result["totals"]["pairs"]["neither_exact"], 20)
                    if vision is None:
                        for counts in (result["totals"], *(row["counts"] for row in result["pages"])):
                            self.assertIn("geometry", counts)
                            for key in ("char", "word", "fields", "styles", "missing_text",
                                        "unresolved_text", "emitted_without_text", "attempt_failures"):
                                self.assertNotIn(key, counts)


if __name__ == "__main__":
    unittest.main()
