"""Checks for the synthetic multi-line localization fixtures."""

from io import BytesIO
import unittest

from PIL import ImageChops, ImageOps

from evaluation.jev_multi_pages import pages


class JevMultiPagesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = list(pages())
        cls.by_key = {key: (image, targets) for key, image, targets in cls.fixtures}

    def test_counts_exact_text_and_rendering(self):
        letter = ["My dear Nora,", "The river is low.", "Send word to me."]
        self.assertEqual([
            (key, [text for _, text in targets]) for key, _, targets in self.fixtures
        ], [
            ("empty_form", []),
            ("typed_memo", []),
            ("signed_form", ["Elva Vale"]),
            ("annotated_prose", ["The river is low."]),
            ("filled_form", ["17 June 1846", "The river is low."]),
            ("corrected_memo", ["Send word to me.", "17 June 1846"]),
            ("letter", letter),
            ("degraded_letter", letter),
        ])
        self.assertEqual(len({image.tobytes() for _, image, _ in self.fixtures}), 8)
        for first, second in zip(self.fixtures, pages(), strict=True):
            key, image, targets = first
            with self.subTest(page=key):
                self.assertIsInstance(targets, list)
                self.assertEqual((image.mode, image.size), ("L", (800, 1000)))
                self.assertEqual((key, image.tobytes(), targets),
                                 (second[0], second[1].tobytes(), second[2]))
                png = BytesIO()
                image.save(png, format="PNG")
                self.assertLessEqual(png.tell(), 128 * 1024)

    def test_targets_are_tight_and_top_first(self):
        for key, image, targets in self.fixtures:
            previous_bottom = 0
            for box, text in targets:
                with self.subTest(page=key, line=text):
                    self.assertTrue(all(type(value) is int for value in box))
                    x0, y0, x1, y1 = box
                    self.assertTrue(0 < x0 < x1 < image.width)
                    self.assertTrue(previous_bottom < y0 < y1 < image.height)
                    previous_bottom = y1
                    if key in ("signed_form", "filled_form", "corrected_memo"):
                        blank = "typed_memo" if key == "corrected_memo" else "empty_form"
                        band = (0, y0 - 1, image.width, y1 + 1)
                        ink = ImageChops.difference(image.crop(band),
                                                    self.by_key[blank][0].crop(band))
                        self.assertEqual(ink.getbbox(), (x0, 1, x1, y1 - y0 + 1))
                    else:
                        band = (x0 - 1, y0 - 1, x1 + 1, y1 + 1)
                        ink = ImageOps.invert(image.crop(band))
                        self.assertEqual(ink.getbbox(), (1, 1, x1 - x0 + 1, y1 - y0 + 1))

    def test_rules_survive_handwriting_and_memo_rule_is_not_a_target(self):
        memo, targets = self.by_key["typed_memo"]
        self.assertEqual(targets, [])
        self.assertEqual(memo.crop((180, 840, 551, 842)).getextrema(), (145, 145))

        image, entries = self.by_key["filled_form"]
        for ((x0, y0, x1, y1), _), y in zip(entries, (365, 515), strict=True):
            self.assertTrue(y0 < y < y1 - 2)
            self.assertEqual(image.crop((240, y, 729, y + 2)).getextrema()[1], 145)
            for row in (y - 1, y, y + 2):
                self.assertLess(image.crop((x0, row, x1, row + 1)).getextrema()[0], 100)

    def test_degraded_letter_retains_placement_and_fades(self):
        clean, original = self.by_key["letter"]
        faded, degraded = self.by_key["degraded_letter"]
        for (box, _), (faded_box, _) in zip(original, degraded, strict=True):
            self.assertLessEqual(max(abs(a - b) for a, b in zip(box, faded_box)), 4)
            self.assertGreater(faded.crop(faded_box).getextrema()[0],
                               clean.crop(box).getextrema()[0])
