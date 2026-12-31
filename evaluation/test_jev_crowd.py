"""Paired frame invariants and negative controls for synthetic crop context."""

from struct import unpack
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from evaluation import jev_crowd as crowd


class CrowdTests(unittest.TestCase):
    def test_same_dimensions_and_unchanged_core(self):
        for (_, image, targets), row in zip(crowd.pages(), crowd.baseline()["pages"], strict=True):
            for name, twin in crowd.variants(image, targets):
                for box in row["refined_boxes"]:
                    tight = crowd.frame(image, box, 0)
                    self.assertEqual(crowd.context(twin, box, None), tight)
                    original = crowd.context(image, box, 12)
                    expanded = crowd.context(twin, box, 12)
                    self.assertEqual(expanded, crowd.frame(twin, box, 12))
                    self.assertEqual(original == expanded, name == "clean")
                    for margin in (0, 2, 12):
                        data = crowd.context(twin, box, margin)
                        self.assertEqual(data[:12], original[:12])
                        w, h = unpack(">II", data[4:12])
                        crop = Image.frombytes("L", (w, h), data[12:])
                        self.assertEqual(crop.crop((12, 12, w - 12, h - 12)).tobytes(), tight[12:])
                        if not margin:
                            self.assertEqual(data, crowd.context(image, box, 0))
        with self.assertRaisesRegex(ValueError, "margin"):
            crowd.context(image, (0, 0, 20, 20), 12)

    def test_lower_split_can_remove_genuine_punctuation(self):
        # Simplified word followed by an exclamation mark. Its lower dot is real ink.
        page = Image.new("L", (160, 110), 255)
        pen = ImageDraw.Draw(page)
        pen.line([(20, 65), (30, 36), (46, 62), (105, 45)], width=3, fill=0)
        pen.rectangle((120, 20, 125, 65), fill=0)
        pen.rectangle((120, 80, 125, 85), fill=0)
        box = (18, 20, 126, 86)
        proposed = crowd.split_below(page, box)
        self.assertEqual(proposed, (18, 20, 126, 66))
        self.assertLess(proposed[3] + 12, 80)  # Even source context cannot recover it.
        pen.line((120, 65, 120, 80), fill=0)
        self.assertEqual(crowd.split_below(page, box), box)

    def test_replay(self):
        totals = crowd.replay()["totals"]
        for variant, modes in totals.items():
            for mode, arms in modes.items():
                for result in arms.values():
                    self.assertEqual((result["matches"], result["units"], result["failed"]), (12, 175, 0))
                if mode == "fixed" or variant in ("clean", "rule"):
                    self.assertEqual(arms["white"]["exact"], 12)
                    self.assertEqual(arms["tight"]["exact"], 5)
        below = totals["below"]
        self.assertEqual(below["fixed"]["source"]["exact"], 11)
        self.assertEqual(below["refit"]["source"]["notes"], 8)
        self.assertEqual(below["refit"]["source"]["char_edits"], 40)
        self.assertEqual(below["split"]["source"]["exact"], 12)
        self.assertEqual(totals["label"]["split"]["source"]["exact"], 5)

    def test_unrecorded_and_unused_frames_are_errors(self):
        with patch.object(crowd, "baseline", return_value={"pages": []}), patch.object(crowd, "pages", return_value=[]):
            with self.assertRaisesRegex(ValueError, "unused"):
                crowd.replay()
        with patch.object(crowd, "context", return_value=b"changed"), self.assertRaisesRegex(ValueError, "unrecorded"):
            crowd.replay()
