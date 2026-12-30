"""Tests for synthetic paragraph fixture geometry and reading order."""

from itertools import groupby, pairwise
import unittest

from PIL import ImageChops

from evaluation.page_fixtures import FONTS, SIZE
from evaluation.paragraph_fixtures import paragraph_pages


KEYS = ("paragraph_letter", "paragraph_columns", "paragraph_indented")


def _ink_boxes(ink, left, right):
    """Measure each occupied row band in a column independently of the refs."""
    column = ink.crop((left, 0, right, ink.height))
    _, rows = column.getprojection()
    for occupied, run in groupby(enumerate(rows), key=lambda row: row[1]):
        if occupied:
            ys = [y for y, _ in run]
            x0, y0, x1, y1 = column.crop((0, ys[0], column.width, ys[-1] + 1)).getbbox()
            yield [left + x0, ys[0] + y0, x1 - x0, y1 - y0]


class ParagraphFixtureTests(unittest.TestCase):
    def check_fixtures(self, native):
        pages = list(paragraph_pages(native))
        again = list(paragraph_pages(native))
        self.assertEqual(tuple(key for key, _, _ in pages), KEYS)
        for (key, image, refs), (repeat_key, repeat_image, repeat_refs), counts in zip(
                pages, again, ((1, 1, 3, 3, 1), (3, 2, 3, 2), (3, 3, 3)), strict=True):
            with self.subTest(native=native, page=key):
                self.assertEqual((key, refs), (repeat_key, repeat_refs))
                self.assertEqual(image.tobytes(), repeat_image.tobytes())
                self.assertEqual((image.mode, image.size), ("L", SIZE))
                self.assertTrue(6 <= len(refs) <= 12)
                self.assertEqual([slot["paragraph"] for slot in refs],
                                 [number for number, count in enumerate(counts, 1)
                                  for _ in range(count)])

                for slot in refs:
                    self.assertEqual(set(slot), {"text", "box", "field", "style", "cell", "paragraph"})
                    self.assertTrue(slot["text"].strip())
                    self.assertNotIn("\n", slot["text"])
                    self.assertIs(type(slot["paragraph"]), int)
                    self.assertEqual((slot["style"], slot["cell"]), ("print", None))
                    x, y, w, h = slot["box"]
                    self.assertTrue(0 < x < x + w < image.width)
                    self.assertTrue(0 < y < y + h < image.height)

                boxes = [slot["box"] for slot in refs]
                ink = ImageChops.invert(image)
                if key == "paragraph_columns":
                    mid = image.width // 2
                    left = list(_ink_boxes(ink, 0, mid))
                    right = list(_ink_boxes(ink, mid, image.width))
                    self.assertEqual((len(left), len(right)), (5, 5))
                    self.assertEqual(boxes, left + right)
                    self.assertLess(max(x + w for x, _, w, _ in left), min(x for x, *_ in right))
                    for left_box, right_box in zip(left, right, strict=True):
                        self.assertAlmostEqual(left_box[1], right_box[1], delta=8)
                    for column, slots in ((left, refs[:5]), (right, refs[5:])):
                        xs = [x for x, *_ in column]
                        self.assertLess(max(xs) - min(xs), 8)
                        self.check_spaced_breaks(column, slots)
                else:
                    self.assertEqual(boxes, list(_ink_boxes(ink, 0, image.width)))

                if key == "paragraph_letter":
                    self.assertEqual([slot["field"] for slot in refs],
                                     ["date"] + ["other"] * 7 + ["name"])
                    self.check_spaced_breaks(boxes, refs)
                elif key == "paragraph_indented":
                    starts, continuations = [], []
                    for _, block in groupby(refs, key=lambda slot: slot["paragraph"]):
                        starts.append(next(block)["box"][0])
                        continuations.extend(slot["box"][0] for slot in block)
                    self.assertLess(max(continuations) - min(continuations), 8)
                    self.assertLess(max(starts) - min(starts), 8)
                    self.assertGreater(min(starts) - max(continuations), 20)
                    # Ink tops can vary by a few pixels with ascenders; there
                    # should be no extra leading between paragraph blocks.
                    steps = [b[1] - a[1] for a, b in pairwise(boxes)]
                    self.assertLessEqual(max(steps) - min(steps), 12)

    def check_spaced_breaks(self, boxes, refs):
        within, between = [], []
        for (box, following), (slot, next_slot) in zip(pairwise(boxes), pairwise(refs), strict=True):
            gaps = within if slot["paragraph"] == next_slot["paragraph"] else between
            gaps.append(following[1] - (box[1] + box[3]))
        self.assertGreater(min(between), max(within))

    def test_portable(self):
        self.check_fixtures(native=False)
        self.assertEqual([key for key, _, _ in paragraph_pages()], list(KEYS))

    @unittest.skipUnless((FONTS / "Arial.ttf").is_file(), "Native Arial is not installed")
    def test_native(self):
        self.check_fixtures(native=True)
        self.assertEqual(
            [[{k: v for k, v in slot.items() if k != "box"} for slot in refs]
             for _, _, refs in paragraph_pages(native=True)],
            [[{k: v for k, v in slot.items() if k != "box"} for slot in refs]
             for _, _, refs in paragraph_pages()],
        )
