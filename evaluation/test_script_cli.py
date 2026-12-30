"""Worker-free packaged differential tests; set INKROUTE_DRAFT_BIN."""

import os
from pathlib import Path
from random import Random
import unittest

from PIL import Image

from evaluation import page_runner


def _stem(page, left, top, height, slope, width=3, shade=40):
    # Anchor at the leftmost pixel for either direction of slant.
    start = left - min(0, round(slope * (height - 1) / 100))
    for dy in range(height):
        x, y = start + round(slope * dy / 100), top + dy
        page.paste(shade, (x, y, x + width, y + 1))


class ScriptCLITests(unittest.TestCase):
    def setUp(self):
        binary = os.environ.get("INKROUTE_DRAFT_BIN", "")
        if not binary and not (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")):
            self.skipTest("set INKROUTE_DRAFT_BIN to the packaged draft executable")
        self.binary = Path(binary)
        self.assertTrue(self.binary.is_absolute() and self.binary.is_file()
                        and os.access(self.binary, os.X_OK),
                        "set INKROUTE_DRAFT_BIN to an absolute executable")

    def _check_page(self, page, bands):
        from evaluation.script_reference import classify

        report, _ = page_runner.invoke(self.binary, page, None, classify_script=True)
        self.assertEqual([(y, h) for _, y, _, h in report["detected"]], bands)
        self.assertEqual(len(report["lines"]), len(bands))
        pixels = page.tobytes()
        labels = []
        for line in report["lines"]:
            box, label = line["pixel_bounds"], line["classification"]
            with self.subTest(box=box):
                self.assertEqual(label, classify(pixels, page.width, box))
                self.assertEqual((line["status"], line["text"], line["engines"], line["attempts"]),
                                 ("manual", None, [], []))
            labels.append(label)
        return report["detected"], labels

    def test_signed_slant_across_word_boundaries_and_abstention(self):
        page = Image.new("L", (176, 352), 255)
        left = 19
        cases = [
            # Crop widths straddle 64- and 128-bit boundaries.
            (12, 44, 0, (0, 20, 40, 60), 63),
            (76, 44, 35, (0, 15, 31, 47), 65),
            (140, 44, 35, (0, 18, 36, 54, 72, 90, 109), 127),
            (204, 44, -35, (0, 18, 36, 54, 72, 90, 111), 129),
            (268, 44, 35, (0, 15, 30), 98),
            (332, 8, 0, (0, 20, 40, 60), 63),
        ]
        for y, h, slope, offsets, _ in cases:
            for dx in offsets:
                _stem(page, left + dx, y, h, slope)
        # Mirror the left strokes to give the fifth line competing slants.
        for dx in (50, 65, 80):
            _stem(page, left + dx, 268, 44, -35)

        boxes, labels = self._check_page(page, [(y, h) for y, h, *_ in cases])
        self.assertEqual(boxes, [[left, y, w, h] for y, h, _, _, w in cases])
        self.assertEqual([(label["kind"], label["reason"]) for label in labels], [
            ("print", "upright_strokes"),
            ("cursive_line", "inclined_strokes"),
            ("cursive_line", "inclined_strokes"),
            ("cursive_line", "inclined_strokes"),
            ("unknown", "ambiguous_slant"),
            ("unknown", "too_small"),
        ])
        for label, sign in zip(labels[1:4], (1, 1, -1)):
            self.assertGreater(sign * label["slant"], 0)

    def test_faint_ink_at_and_above_adaptive_threshold(self):
        page = Image.new("L", (116, 124), 209)
        # Both shades yield faint proposals (<208). The minimum contrast
        # subtraction puts the classifier threshold at 209 - 3 = 206.
        bands = [(10, 44), (68, 44)]
        for (top, height), shade in zip(bands, (206, 207)):
            for left in (17, 37, 57, 79):
                _stem(page, left, top, height, 0, shade=shade)

        _, labels = self._check_page(page, bands)
        self.assertEqual(labels, [
            dict(kind="print", reason="upright_strokes", slant=0),
            dict(kind="unknown", reason="insufficient_ink", slant=None),
        ])

    def test_seeded_stroke_lines(self):
        rng = Random(0)
        slopes = (0, -110, 20, -45, 65, 5, -15, 110, 35, -25, 0, 125)
        page = Image.new("L", (224, 72 * len(slopes)), 247)
        bands = []
        for i, slope in enumerate(slopes):
            top, height = 7 + 72 * i, rng.randrange(36, 55)
            bands.append((top, height))
            left = rng.randrange(9, 19)
            for _ in range(rng.randrange(5, 9)):
                _stem(page, left, top, height, slope,
                      width=rng.choice((2, 3)), shade=rng.randrange(24, 116))
                left += rng.randrange(13, 19)

        self._check_page(page, bands)
