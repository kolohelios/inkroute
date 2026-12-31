import hashlib
import json
from pathlib import Path
import unittest

from evaluation.alternatives import recorded, render
from evaluation.jev_fixtures import regions


class AlternativesTests(unittest.TestCase):
    def test_recorded_reading_is_not_replaced(self):
        report = recorded()
        image = next(im for key, im, _ in regions() if key == "cursive_river")
        self.assertEqual(report["crop_sha256"], hashlib.sha256(image.tobytes()).hexdigest())
        prior = json.loads(Path(__file__).with_name("jev_observations.json").read_text())
        line = prior["local_readings"]["cursive_river"]
        self.assertEqual(report["text"], line["revcity"])
        self.assertNotEqual(report["text"], line["text"])
        self.assertTrue(report["review_required"])
        self.assertFalse(report["calibrated"])
        data = report["alternatives"]
        self.assertEqual(data["lines"][1]["text"], line["text"])
        self.assertEqual(data["words"][1]["candidates"][1]["text"], "river")
        self.assertEqual("".join(c["symbol"] for c in data["characters"]), report["text"])
        for word in data["words"]:
            self.assertEqual(report["text"].encode()[word["byte_start"]:word["byte_end"]].decode(), word["text"])
            self.assertAlmostEqual(sum(c["mass"] for c in word["candidates"]) + word["omitted_mass"]
                                   + data["incompatible_word_count_mass"], data["retained_mass"])
        self.assertIn("Original: 'The niver'", render(report))

    def test_display_escapes_controls_and_handles_missing_alternatives(self):
        report = recorded()
        report["text"] = "a\x1b[3m"
        report["alternatives"]["lines"][0]["text"] = "b\x1b[3m"
        self.assertNotIn("\x1b", render(report))
        report["alternatives"] = None
        self.assertIn("No alternatives supplied", render(report))
