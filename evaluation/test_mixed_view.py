"""Synthetic checks for the mixed-layout review overlay."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from evaluation.mixed_view import overlay


def _report(*, items=(), links=(), truncated=False):
    return dict(review_required=True, truncated=truncated, items=list(items), links=list(links))


def _render(source, report):
    drawn = []
    original = ImageDraw.ImageDraw.text

    def record(draw, xy, text, *args, **kwargs):
        drawn.append((xy, text, kwargs["font"]))
        return original(draw, xy, text, *args, **kwargs)

    with patch.object(ImageDraw.ImageDraw, "text", record):
        result = overlay(source, report)
    return result, drawn


class MixedViewTests(unittest.TestCase):
    def test_numbered_status_boxes_keep_source_scale_and_do_not_print_readings(self):
        statuses = ("candidate", "disagreement", "unread", "failed",
                    "unexamined", "withheld", "limit", "empty")
        roles = ("node", "label", "value", "text", "mask")
        source = Image.new("L", (660, 230), 240)
        source.putpixel((659, 229), 19)
        items = []
        for i, status in enumerate(statuses):
            x, y = 32 + (i % 4) * 150, 65 + (i // 4) * 90
            source.putpixel((x + 20, y + 12), 31)
            items.append(dict(id=i + 1, bounds=[x, y, 84, 30],
                              role=roles[i % len(roles)], status=status,
                              reading="SYNTHETIC READING MUST NOT APPEAR"))
        report = _report(items=items, truncated=True)
        before = source.tobytes(), deepcopy(report)
        result, drawn = _render(source, report)

        self.assertEqual(result.mode, "RGB")
        self.assertEqual(result.width, source.width)
        self.assertGreater(result.height, source.height)
        self.assertEqual(result.getpixel((659, 229)), (19, 19, 19))
        colors = set()
        for item in items:
            x, y, _, _ = item["bounds"]
            colors.add(result.getpixel((x + 20, y)))
            self.assertEqual(result.getpixel((x + 20, y + 12)), (31, 31, 31))
        self.assertEqual(len(colors), len(statuses))
        self.assertNotIn((240, 240, 240), colors)
        self.assertEqual((source.tobytes(), report), before)

        page_text, footer_text = [], []
        for (x, y), text, font in drawn:
            left, top, right, bottom = font.getbbox(text)
            self.assertGreaterEqual(x + left, 0)
            self.assertLessEqual(x + right, result.width)
            self.assertLessEqual(y + bottom, result.height)
            (page_text if y + top < source.height else footer_text).append(text)
        self.assertCountEqual(page_text, [f"{item['id']} {item['role']}" for item in items])
        self.assertIn("Mixed layout  /  REVIEW REQUIRED", footer_text)
        self.assertTrue(any("Truncated report" in text for text in footer_text))
        for status in statuses:
            self.assertIn(status.capitalize(), footer_text)
        self.assertFalse(any("SYNTHETIC READING" in text for text in page_text + footer_text))

    def test_supported_paths_are_solid_and_partial_paths_have_gaps(self):
        source = Image.new("RGB", (270, 140), "white")
        report = _report(links=[
            dict(path=[[35, 40], [85, 40], [85, 55]], continuation="supported"),
            dict(path=[[35, 80], [85, 80], [85, 95]], continuation="partial"),
        ])
        result, drawn = _render(source, report)
        white = (255, 255, 255)
        supported = result.getpixel((37, 40))
        partial = result.getpixel((37, 80))
        self.assertEqual(len({white, supported, partial}), 3)
        self.assertEqual(result.getpixel((46, 40)), supported)
        self.assertEqual(result.getpixel((46, 80)), white)
        self.assertEqual(result.getpixel((85, 52)), supported)
        self.assertEqual(result.getpixel((85, 92)), partial)
        texts = [text for _, text, _ in drawn]
        self.assertIn("Partial", texts)
        self.assertIn("Supported", texts)
        self.assertNotIn("No regions or links to show.", texts)

    def test_empty_tiny_source_is_preserved_and_legend_fits(self):
        source = Image.new("RGB", (4, 3), "navy")
        source.putpixel((3, 2), (21, 43, 65))
        result, drawn = _render(source, _report())
        self.assertEqual(result.crop((0, 0, *source.size)).tobytes(), source.tobytes())
        self.assertIn("No regions or links to show.", [text for _, text, _ in drawn])
        self.assertFalse(any("Truncated" in text for _, text, _ in drawn))
        for (x, y), text, font in drawn:
            left, top, right, bottom = font.getbbox(text)
            self.assertGreaterEqual(x + left, 0)
            self.assertGreaterEqual(y + top, source.height)
            self.assertLessEqual(x + right, result.width)
            self.assertLessEqual(y + bottom, result.height)


if __name__ == "__main__":
    unittest.main()
