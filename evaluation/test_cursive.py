"""Raster checks for the synthetic whole-word cursive letter."""

from itertools import groupby, pairwise
import unittest

from PIL import Image, ImageChops

from evaluation.cursive import cursive_page
from evaluation.pen_fixtures import pen_pages


def _word_masks(dark, count):
    """Split at the widest empty column runs, never through dark ink."""
    columns, _ = dark.getprojection()
    runs = [(occupied, list(xs)) for occupied, xs in groupby(
        range(dark.width), key=columns.__getitem__)]
    gaps = sorted(((len(xs), xs[0]) for occupied, xs in runs[1:-1] if not occupied),
                  reverse=True)
    if len(gaps) < count - 1:
        return
    cuts = [0, *sorted(x for _, x in gaps[:count - 1]), dark.width]
    for left, right in pairwise(cuts):
        yield dark.crop((left, 0, right, dark.height))


def _components(mask):
    """Yield (area, height) of every 8-connected component via flood fill."""
    dark = {(i % mask.width, i // mask.width)
            for i, pixel in enumerate(mask.tobytes()) if pixel}
    while dark:
        seed = dark.pop()
        stack = [seed]
        top = bottom = seed[1]
        area = 0
        while stack:
            x, y = stack.pop()
            area += 1
            top, bottom = min(top, y), max(bottom, y)
            for ny in range(y - 1, y + 2):
                for nx in range(x - 1, x + 2):
                    neighbor = (nx, ny)
                    if neighbor in dark:
                        dark.remove(neighbor)
                        stack.append(neighbor)
        yield area, bottom - top + 1


class CursiveTests(unittest.TestCase):
    def test_letter_matches_pen_targets_but_has_its_own_raster(self):
        key, image, refs = cursive_page()
        repeat_key, repeat_image, repeat_refs = cursive_page()
        self.assertEqual(key, "cursive_letter")
        self.assertEqual((image.mode, image.size), ("L", (960, 800)))
        self.assertEqual((repeat_image.mode, repeat_image.size), (image.mode, image.size))
        self.assertEqual((repeat_key, repeat_image.tobytes(), repeat_refs),
                         (key, image.tobytes(), refs))

        _, pen_image, pen_refs = list(pen_pages())[-1]
        self.assertNotEqual(image.tobytes(), pen_image.tobytes())
        self.assertEqual(len(refs), 5)
        self.assertEqual([{k: v for k, v in ref.items() if k != "box"} for ref in refs],
                         [{k: v for k, v in ref.items() if k != "box"} for ref in pen_refs])

        self.assertEqual(image.getextrema()[1], 246, "no pixels lighter than paper")
        ink = ImageChops.difference(image, Image.new("L", image.size, 246))
        previous_bottom = 0
        for ref in refs:
            with self.subTest(line=ref["text"]):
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

    def test_whole_words_connect_in_final_dark_ink(self):
        _, image, refs = cursive_page()
        for ref in refs:
            with self.subTest(line=ref["text"]):
                x, y, w, h = ref["box"]
                dark = image.crop((x, y, x + w, y + h)).point(
                    [255 if pixel < 128 else 0 for pixel in range(256)])
                words = ref["text"].split()
                masks = list(_word_masks(dark, len(words)))
                self.assertEqual(len(masks), len(words), "missing dark word gaps")
                for word, mask in zip(words, masks, strict=True):
                    with self.subTest(word=word):
                        parts = sorted(_components(mask), reverse=True)
                        self.assertTrue(parts, "missing dark ink")
                        largest = parts[0][0]
                        tallest = max(height for _, height in parts)
                        # Ignore small detached marks, but not tall strokes
                        # like an initial capital or a narrow digit.
                        bodies = [(area, height) for area, height in parts
                                  if 5 * area >= largest or 3 * height >= tallest]
                        self.assertEqual(len(bodies), len(word) if word.isdigit() else 1,
                                         f"dark component (area, height) pairs: {parts}")
                        if not word.isdigit():
                            self.assertGreaterEqual(5 * largest, 4 * sum(a for a, _ in parts))
