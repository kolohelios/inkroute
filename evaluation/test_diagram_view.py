"""Exercise the review image with synthetic pages and reports only."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from evaluation.diagram_view import overlay


def _report(image, *, nodes=(), links=(), unresolved=(), truncated=False):
    return dict(width=image.width, height=image.height, review_required=True,
                truncated=truncated, nodes=list(nodes), links=list(links),
                unresolved=list(unresolved))


def _node(node_id, x, y, state="marked"):
    return dict(id=node_id, bounds=[x, y, 40, 18], ink=state)


def _render_with_text(source, report):
    # Observe actual drawing calls instead of depending on a particular Pillow font.
    labels = []
    draw_text = ImageDraw.ImageDraw.text

    def record(draw, xy, text, *args, **kwargs):
        labels.append((xy, text))
        return draw_text(draw, xy, text, *args, **kwargs)

    with patch.object(ImageDraw.ImageDraw, "text", record):
        result = overlay(source, report)
    return result, labels


class DiagramViewTests(unittest.TestCase):
    def test_page_geometry_ink_outlines_and_proposed_polyline(self):
        source = Image.new("L", (180, 140), 255)
        source.putpixel((43, 45), 16)  # handwriting inside the marked node
        source.putpixel((179, 139), 91)  # last source pixel, not cropped
        report = _report(source, nodes=[_node(1, 30, 35), _node(2, 100, 35, "uncertain"),
                                        _node(3, 30, 100, "no_mark_detected")],
                         links=[dict(upper=1, lower=3, continuation="partial", path=[[50, 60], [75, 75], [50, 95]])],
                         unresolved=[2], truncated=True)
        original = source.tobytes(), deepcopy(report)
        result, labels = _render_with_text(source, report)

        self.assertEqual(result.mode, "RGB")
        self.assertGreaterEqual(result.width, source.width)
        self.assertGreater(result.height, source.height)
        self.assertEqual(result.getpixel((43, 45)), (16, 16, 16))
        self.assertEqual(result.getpixel((179, 139)), (91, 91, 91))
        self.assertEqual(result.getpixel((50, 75)), (255, 255, 255))  # not a straight shortcut
        self.assertNotEqual(result.getpixel((75, 75)), (255, 255, 255))
        colors = {result.getpixel(point) for point in [(39, 33), (109, 33), (39, 98)]}
        self.assertEqual(len(colors), 3)
        self.assertNotIn((255, 255, 255), colors)
        self.assertEqual((source.tobytes(), report), original)

        self.assertEqual([text for (_, y), text in labels if y < source.height], ["1", "2", "3"])
        footer = [text for (_, y), text in labels if y >= source.height]
        for text in ("REVIEW REQUIRED", "No relationship is inferred", "Marked", "Uncertain",
                     "No mark detected", "Truncated report", "1 > 3",
                     "Partial traces", "Unresolved upper nodes (no proposed link to the next row)"):
            self.assertIn(text, "\n".join(footer))
        self.assertIn("2", footer)

    def test_empty_report_and_large_page_preserve_source_pixels(self):
        source = Image.new("RGB", (2400, 1600), (35, 70, 105))
        result, labels = _render_with_text(source, _report(source))
        self.assertEqual(result.width, source.width)
        self.assertEqual(result.crop((0, 0, *source.size)).tobytes(), source.tobytes())
        self.assertTrue(all(y >= source.height for (_, y), _ in labels))
        self.assertIn("Supported traces (upper > lower): none", [text for _, text in labels])

    def test_max_links_use_compact_wrapping_footer(self):
        source = Image.new("RGB", (480, 1700), "white")
        nodes = [_node(i + 1, 15 + i % 8 * 56, 24 + i // 8 * 100) for i in range(128)]

        def endpoint(index, dy):
            x, y, _, _ = nodes[index]["bounds"]
            return [x + 20, y + dy]

        links = [dict(upper=i + 1, lower=j + 1, continuation="supported", path=[endpoint(i, 19), endpoint(j, -1)])
                 for i in range(64) for j in (i + 8, i + (7 if i % 8 == 7 else 9))]
        result, labels = _render_with_text(source, _report(source, nodes=nodes, links=links))
        self.assertEqual(len(links), 128)
        self.assertLess(result.height - source.height, 420)
        drawn = [text for (_, y), text in labels if y >= source.height and text[0].isdigit()]
        self.assertEqual(drawn, [f"{p['upper']} > {p['lower']}" for p in links])
        self.assertTrue(all(0 <= x < result.width and 0 <= y < result.height
                            for (x, y), _ in labels))
