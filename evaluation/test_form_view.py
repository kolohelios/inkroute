"""Synthetic checks for the form review overlay."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from evaluation.form_view import overlay


def _report(image, fields=(), *, truncated=False):
    return dict(width=image.width, height=image.height, review_required=True,
                truncated=truncated, fields=list(fields))


def _field(number, status, label=None, value=None):
    return dict(id=number, panel=1, row=number, status=status, label=label, value=value)


def _render(image, report):
    drawn = []
    draw_text = ImageDraw.ImageDraw.text

    def record(draw, xy, text, *args, **kwargs):
        drawn.append((xy, text, kwargs["font"]))
        return draw_text(draw, xy, text, *args, **kwargs)

    with patch.object(ImageDraw.ImageDraw, "text", record):
        result = overlay(image, report)
    return result, drawn


class FormViewTests(unittest.TestCase):
    def test_roles_statuses_and_review_warning(self):
        source = Image.new("L", (260, 230), 255)
        source.putpixel((41, 51), 20)
        source.putpixel((134, 171), 40)
        source.putpixel((259, 229), 60)
        report = _report(source, [
            _field(1, "inline", [30, 45, 38, 15], [120, 45, 38, 15]),
            _field(2, "below", [30, 85, 38, 15], [30, 110, 38, 15]),
            _field(3, "label_only", [30, 145, 38, 15]),
            _field(4, "value_only", value=[120, 115, 38, 15]),
            _field(5, "obscured", [30, 185, 38, 15], [120, 165, 38, 15]),
        ], truncated=True)
        before = source.tobytes(), deepcopy(report)
        result, drawn = _render(source, report)

        self.assertEqual(result.mode, "RGB")
        self.assertGreaterEqual(result.width, source.width)
        self.assertGreater(result.height, source.height)
        for point, gray in [((41, 51), 20), ((134, 171), 40), ((259, 229), 60)]:
            self.assertEqual(result.getpixel(point), (gray,) * 3)
        roles = {result.getpixel(p) for p in [(40, 43), (134, 43), (134, 163)]}
        self.assertEqual(len(roles), 3)
        self.assertNotIn((255, 255, 255), roles)
        self.assertEqual((source.tobytes(), report), before)

        badges = [text for (_, y), text, _ in drawn if y < source.height]
        self.assertCountEqual(badges, ["1 I", "1 I", "2 B", "2 B", "3 L", "4 V", "5 O", "5 O"])
        footer = "\n".join(text for (_, y), text, _ in drawn if y >= source.height)
        for text in ("REVIEW REQUIRED", "no OCR text", "Answer region", "Suspected mask (not an answer)",
                     "I  Inline", "B  Below", "L  Label only", "V  Value only", "O  Obscured", "Truncated report"):
            self.assertIn(text, footer)
        # All footer text fits on the widened canvas, including the wrap on a narrow page.
        for (x, y), text, font in drawn:
            if y >= source.height:
                left, top, right, bottom = font.getbbox(text)
                self.assertGreaterEqual(x + left, 0)
                self.assertLessEqual(x + right, result.width)
                self.assertGreaterEqual(y + top, source.height)
                self.assertLessEqual(y + bottom, result.height)

    def test_large_page_keeps_coordinates_and_uses_thicker_outlines(self):
        source = Image.new("RGB", (2300, 2800), (210, 220, 230))
        result = overlay(source, _report(source, [
            _field(1, "value_only", value=[2000, 2700, 160, 100]),
        ]))
        self.assertEqual(result.width, source.width)
        self.assertGreater(result.height, source.height)
        for point in [(2100, 2697), (2100, 2799)]:
            self.assertNotEqual(result.getpixel(point), source.getpixel(point))
        for point in [(2100, 2740), (2299, 2799)]:
            self.assertEqual(result.getpixel(point), source.getpixel(point))

    def test_empty_tiny_page_preserves_every_pixel(self):
        source = Image.new("RGB", (4, 3), (25, 75, 100))
        source.putpixel((3, 2), (2, 4, 6))
        result, drawn = _render(source, _report(source))
        self.assertEqual(result.crop((0, 0, *source.size)).tobytes(), source.tobytes())
        self.assertTrue(all(y >= source.height for (_, y), _, _ in drawn))
        texts = [text for _, text, _ in drawn]
        self.assertIn("No fields to show.", texts)
        self.assertFalse(any("Truncated" in text for text in texts))


if __name__ == "__main__":
    unittest.main()
