"""Synthetic controls; no model installation or historical data."""

import hashlib
import unittest

from PIL import Image, ImageDraw, ImageOps

from evaluation.line_preparation import METHODS, prepare, windows


class LineTests(unittest.TestCase):
    def test_original_padding_and_blank_controls(self):
        for shade in (240, 255):
            crop = Image.new("L", (80, 30), shade)
            for method in METHODS:
                frame, drift = prepare(crop, method)
                self.assertEqual(drift, 0)
                self.assertEqual(frame.size, (104, 54))
                self.assertEqual(frame.getpixel((11, 20)), 255)
                self.assertEqual(frame.getpixel((12, 20)), shade if method == "original" else 255)
            self.assertEqual(crop.getextrema(), (shade, shade))

    def test_local_surface_tracks_paper_without_binarizing_soft_edges(self):
        crop = Image.new("L", (120, 30), 230)
        draw = ImageDraw.Draw(crop)
        draw.rectangle((0, 0, 59, 29), fill=190)
        for x, paper in ((30, 190), (90, 230)):
            draw.line((x, 5, x, 24), fill=paper - 45)
            draw.line((x + 1, 5, x + 1, 24), fill=paper - 15)
        local, _ = prepare(crop, "local")
        stretch, _ = prepare(crop, "stretch")
        self.assertEqual(local.getpixel((42, 22)), local.getpixel((102, 22)))
        self.assertLess(local.getpixel((42, 22)), local.getpixel((43, 22)))
        self.assertLess(local.getpixel((43, 22)), 255)
        self.assertEqual(local.getpixel((44, 22)), 255)
        self.assertLess(stretch.getpixel((44, 22)), 255)

    def test_straightening_preserves_ink_and_direction(self):
        for step in (-6, 0, 6):
            crop = Image.new("L", (181, 36), 215)
            for x in range(181):
                if x % 13 < 8:
                    crop.putpixel((x, 15 - x * step // 180), 100)
            local, _ = prepare(crop, "local")
            corrected, drift = prepare(crop, "straight")
            self.assertEqual(drift, step)
            self.assertEqual(corrected.height, local.height + abs(step))
            self.assertEqual(corrected.histogram()[:-1], local.histogram()[:-1])
            self.assertEqual(ImageOps.invert(corrected).getbbox()[3] -
                             ImageOps.invert(corrected).getbbox()[1], 1)

    def test_selects_verified_single_reader_windows_not_masks_or_failures(self):
        page = Image.new("L", (200, 60), 220)
        raw = ImageOps.expand(page.crop((10, 8, 110, 38)), 12, fill=255)
        attempt = dict(engine="apple_vision", text="Lane", status="candidate",
                       frame_sha256=hashlib.sha256(raw.tobytes()).hexdigest())
        item = dict(id=1, role="writing", status="candidate", attempts=[attempt],
                    sensitivity=[], bounds=[10, 8, 100, 30])
        report = dict(width=200, height=60, items=[item])
        self.assertEqual([i for i, _ in windows(page, report)], [1])
        for change in (dict(sensitivity=["health"]), dict(status="failed"), dict(role="label"),
                       dict(attempts=[dict(attempt, text="123 A")]),
                       dict(recovery=dict(reason="protected_context"))):
            self.assertFalse(list(windows(page, dict(report, items=[dict(item, **change)]))))
        report["items"].append(dict(role="mask", bounds=[109, 9, 3, 6]))
        self.assertFalse(list(windows(page, report)))
        report["items"].pop()
        page.putpixel((10, 8), 0)
        with self.assertRaisesRegex(ValueError, "changed"):
            list(windows(page, report))

    def test_rejects_bad_method_color_and_oversize(self):
        for mode, size, method in (("L", (6, 7), "unknown"), ("RGB", (6, 7), "local"),
                                   ("L", (2049, 36), "straight")):
            with self.assertRaises(ValueError):
                prepare(Image.new(mode, size), method)
