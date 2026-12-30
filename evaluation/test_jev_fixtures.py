"""Contract tests for the synthetic region fixtures."""

from collections import Counter
import unittest

from PIL import Image, ImageChops

from evaluation.jev_fixtures import regions


class RegionFixtureTests(unittest.TestCase):
    def test_inventory(self):
        fixtures = list(regions())
        self.assertEqual(len(fixtures), 16)
        self.assertEqual(len({key for key, _, _ in fixtures}), 16)
        self.assertEqual(len({id(image) for _, image, _ in fixtures}), 16)
        self.assertEqual(Counter(label for _, _, label in fixtures), {
            "print": 3, "block": 3, "cursive": 3, "mixed": 3, "blank": 2, "nontext": 2,
        })
        self.assertEqual(len({image.size for _, image, _ in fixtures}), 1)
        for key, image, _ in fixtures:
            with self.subTest(region=key):
                self.assertIsInstance(image, Image.Image)
                self.assertEqual(image.mode, "L")
                self.assertTrue(0 < image.width <= 800)
                self.assertTrue(0 < image.height <= 160)

    def test_reproducible(self):
        for first, second in zip(regions(), regions(), strict=True):
            key, image, label = first
            with self.subTest(region=key):
                other_key, other_image, other_label = second
                self.assertEqual((key, label), (other_key, other_label))
                self.assertIsNot(image, other_image)
                self.assertEqual((image.mode, image.size), (other_image.mode, other_image.size))
                self.assertEqual(image.tobytes(), other_image.tobytes())

    def test_visible_ink_and_blank_fields(self):
        blank_bounds = []
        for key, image, label in regions():
            with self.subTest(region=key):
                dark_pixels = sum(image.histogram()[:128])
                if label == "blank":
                    self.assertEqual(dark_pixels, 0)
                    paper = Image.new("L", image.size, image.getextrema()[1])
                    blank_bounds.append(ImageChops.difference(image, paper).getbbox())
                else:
                    self.assertGreater(dark_pixels, 40)
        self.assertEqual(blank_bounds.count(None), 1)
        [(left, top, right, bottom)] = [bounds for bounds in blank_bounds if bounds]
        self.assertGreater(right - left, 100)
        self.assertEqual(bottom - top, 1)
