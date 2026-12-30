"""Portable checks for the synthetic whole-page VLM fixtures."""

from itertools import combinations
import unittest

from evaluation.page_fixtures import pages
from evaluation.vlm_fixtures import vlm_pages


class VlmFixtureTests(unittest.TestCase):
    def test_page_order_and_unchanged_census(self):
        fixtures = list(vlm_pages(native=False))
        self.assertEqual([kind for kind, *_ in fixtures], ["census", "registration", "marriage"])
        kind, image, reference, targets = fixtures[0]
        _, expected_image, expected_reference = next(
            page for page in pages(native=False) if page[0] == kind
        )
        self.assertEqual(image.tobytes(), expected_image.tobytes())
        self.assertEqual(reference, expected_reference)
        self.assertEqual(targets, [dict(name=3, birth_date=4), dict(name=5, birth_date=6),
                                   dict(name=7, birth_date=8)])
        for row, record in enumerate(targets, 1):
            for col, key in enumerate(("name", "birth_date"), 1):
                self.assertEqual(reference[record[key]]["cell"], [row, col])

    def test_portable_rasters_and_references_are_deterministic(self):
        for first, second in zip(vlm_pages(native=False), vlm_pages(native=False), strict=True):
            kind, image, reference, targets = first
            with self.subTest(kind=kind):
                self.assertEqual((kind, reference, targets), (second[0], second[2], second[3]))
                self.assertEqual((image.mode, image.size), ("L", (960, 1120)))
                self.assertEqual(image.tobytes(), second[1].tobytes())
                boxes = []
                for line in reference:
                    self.assertEqual(line["style"], "print")
                    x, y, w, h = line["box"]
                    self.assertTrue(0 <= x < x + w <= image.width and 0 <= y < y + h <= image.height)
                    box = (x, y, x + w, y + h)
                    self.assertLess(image.crop(box).getextrema()[0], 255)
                    boxes.append(box)
                for (l, t, r, b), (x, y, a, c) in combinations(boxes, 2):
                    self.assertTrue(r <= x or a <= l or b <= y or c <= t)

    def test_forms_point_to_verbatim_answers_below_explicit_labels(self):
        expected = {
            "registration": {
                "name": ("Full name", "Elvra Reedmantle"),
                "birth_date": ("Date of birth", "12 February 1863"),
                "address": ("Home address", "8 Heron Lane, Alderwake"),
                "occupation": ("Occupation", None),
            },
            "marriage": {
                "spouse_1": ("First spouse", "Corin Sedgevale"),
                "spouse_2": ("Second spouse", "Vessa Larkmere"),
                "marriage_date": ("Date of marriage", "29 October 1891"),
                "marriage_place": ("Place of marriage", "Willow Arch Hall"),
            },
        }
        for kind, image, reference, targets in vlm_pages(native=False):
            if kind == "census":
                continue
            with self.subTest(kind=kind):
                self.assertIsInstance(targets, list)
                self.assertEqual(len(targets), 1)
                record = targets[0]
                self.assertEqual(record.keys(), expected[kind].keys())
                self.assertLess(image.crop((750, 125, 856, 222)).getextrema()[0], 255)
                for key, (label, answer) in expected[kind].items():
                    index = record[key]
                    if answer is None:
                        self.assertIsNone(index)
                        self.assertEqual(reference[-1]["text"], label)
                        _, y, _, h = reference[-1]["box"]
                        blank = image.crop((105, y + h, 855, y + 110))
                        self.assertEqual(blank.getextrema(), (255, 255))
                        continue
                    self.assertIs(type(index), int)
                    self.assertTrue(0 < index < len(reference))
                    caption, value = reference[index - 1:index + 1]
                    self.assertEqual((caption["text"], value["text"]), (label, answer))
                    x, y, _, h = caption["box"]
                    self.assertGreater(value["box"][0], x)
                    self.assertGreaterEqual(value["box"][1], y + h)
