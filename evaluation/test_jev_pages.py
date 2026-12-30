"""Checks for the synthetic JEV labels and script-only boxes."""

import unittest

from PIL import ImageOps

from evaluation.jev_pages import pages, score_box


class JevPagesTests(unittest.TestCase):
    def test_deterministic_truth(self):
        fixtures = list(pages())
        self.assertEqual([(key, label) for key, _, label, _ in fixtures], [
            ("permit", True), ("blank_request", True),
            ("dispatch_memo", False), ("personal_letter", False),
        ])
        self.assertEqual(len({image.tobytes() for _, image, _, _ in fixtures}), 4)
        bands = [(293, 403), (716, 856), (598, 738), (96, 236)]
        for first, second, (top, bottom) in zip(fixtures, pages(), bands, strict=True):
            key, image, label, box = first
            with self.subTest(page=key):
                self.assertIs(type(label), bool)
                self.assertEqual((image.mode, image.size), ("L", (800, 1000)))
                self.assertEqual((key, label, box, image.tobytes()),
                                 (second[0], second[2], second[3], second[1].tobytes()))
                # The permit has a printed label to the left of the handwriting.
                left = 298 if key == "permit" else 0
                band = image.crop((left, top, image.width, bottom))
                x0, y0, x1, y1 = ImageOps.invert(band).getbbox()
                self.assertEqual(box, (left + x0, top + y0, left + x1, top + y1))
                dark = image.point([255 if p < 64 else 0 for p in range(256)])
                self.assertIsNotNone(dark.crop(box).getbbox())
                dark.paste(0, box)
                self.assertIsNone(dark.getbbox(), "extra pen ink outside the script box")

    def test_blank_form_has_rules_but_no_values(self):
        _, image, label, box = next(p for p in pages() if p[0] == "blank_request")
        self.assertIs(label, True)
        for y in (382, 494, 606):
            self.assertEqual(image.crop((298, y - 42, 729, y)).getextrema(), (255, 255))
            self.assertLess(image.getpixel((400, y)), 255)
        self.assertGreater(box[1], 694)

    def test_box_iou(self):
        expected = (10, 20, 20, 30)
        for predicted, score in (
            (expected, 1.0), ((15, 20, 25, 30), 1 / 3),
            ((12, 22, 17, 27), 0.25), ((20, 20, 30, 30), 0.0),
            ((-10, -10, 0, 0), 0.0), ((15, 20, 15, 30), 0.0), (None, 0.0),
        ):
            with self.subTest(predicted=predicted):
                self.assertEqual(score_box(predicted, expected), score)
