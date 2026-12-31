"""Check E17 crowding against the original synthetic pages."""

import unittest

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

from evaluation.jev_crowd_pages import variants
from evaluation.jev_multi_pages import pages


def _sample(text, size):
    sample = Image.new("L", (80, 40), 255)
    ImageDraw.Draw(sample).text((5, 5), text, font=ImageFont.load_default(size=size), fill=72)
    return sample.crop(ImageOps.invert(sample).getbbox())


class JevCrowdPagesTests(unittest.TestCase):
    def test_paired_variants(self):
        fixtures = [(key, image, targets) for key, image, targets in pages() if targets]
        self.assertEqual(len(fixtures), 6)
        self.assertEqual(sum(len(targets) for _, _, targets in fixtures), 12)
        label, below = _sample("9", 18), _sample("Note", 16)
        for key, image, targets in fixtures:
            original = image.copy()
            references = targets.copy()
            rendered = list(variants(image, targets))
            self.assertEqual([name for name, _ in rendered], ["clean", "label", "below", "rule"])
            self.assertEqual(image.tobytes(), original.tobytes())
            self.assertEqual(targets, references)
            replay = dict(variants(image, [(box, None) for box, _ in targets]))
            for name, result in rendered:
                with self.subTest(page=key, variant=name):
                    self.assertEqual((result.mode, result.size), ("L", original.size))
                    self.assertEqual(result.tobytes(), replay[name].tobytes())
                    diff = ImageChops.difference(original, result)
                    for box, _ in references:
                        self.assertIsNone(diff.crop(box).getbbox())
                        left, top, right, bottom = box
                        if name == "clean":
                            continue
                        if name == "label":
                            stamp = label
                            x = left - stamp.width - 3
                            y = top + (bottom - top - stamp.height) // 2
                        elif name == "below":
                            stamp = below
                            x, y = left, bottom + 3
                        else:
                            width = (right - left) // 2
                            stamp = Image.new("L", (width, 2), 72)
                            x = left + (right - left - width) // 2
                            y = bottom + 4
                        area = (x, y, x + stamp.width, y + stamp.height)
                        self.assertTrue(0 <= x < area[2] <= original.width)
                        self.assertTrue(0 <= y < area[3] <= original.height)
                        self.assertIsNotNone(diff.crop(area).getbbox())
                        expected = ImageChops.darker(original.crop(area), stamp)
                        self.assertEqual(result.crop(area).tobytes(), expected.tobytes())
                        diff.paste(0, area)
                    self.assertIsNone(diff.getbbox())
