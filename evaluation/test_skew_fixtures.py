"""Geometry tests for the synthetic skew development suite."""

from itertools import groupby
from math import radians, tan
import unittest

from PIL import Image, ImageChops

from evaluation.page_fixtures import FONTS
from evaluation.skew_fixtures import ANGLES, _shear, projected_reference, skew_pages


KEYS = ("skew_m6", "skew_m4", "skew_m2", "skew_0", "skew_p2", "skew_p4", "skew_p6")


def _box(mask):
    x0, y0, x1, y1 = mask.getbbox()
    return [x0, y0, x1 - x0, y1 - y0]


def _isolated_rows(ink):
    # Recover individual source masks from the control's nonblank row runs,
    # without using its reference boxes or the skew fixture's drawing helpers.
    _, rows = ink.getprojection()
    for occupied, run in groupby(enumerate(rows), key=lambda item: item[1]):
        if occupied:
            ys = [y for y, _ in run]
            layer = Image.new("L", ink.size)
            layer.paste(ink.crop((0, ys[0], ink.width, ys[-1] + 1)), (0, ys[0]))
            yield layer


def _projected_box(mask, slope):
    left, _, right, _ = mask.getbbox()
    offset = max(0, (slope * (mask.width - 1) + 500) // 1000)
    bounds = []
    for x in range(left, right):
        col = mask.crop((x, 0, x + 1, mask.height)).getbbox()
        if col:
            dy = offset - (slope * x + 500) // 1000
            bounds.append((col[1] + dy, col[3] + dy))
    top = min(t for t, _ in bounds)
    return [left, top, right - left, max(b for _, b in bounds) - top]


class SkewFixtureTests(unittest.TestCase):
    def check_fixture_geometry(self, native):
        pages = list(skew_pages(native))
        self.assertEqual(ANGLES, (-6, -4, -2, 0, 2, 4, 6))
        self.assertEqual(tuple(key for key, _, _ in pages), KEYS)
        _, control, control_refs = pages[3]
        source = list(_isolated_rows(ImageChops.invert(control)))
        self.assertTrue(6 <= len(source) <= 8)
        self.assertEqual([slot["box"] for slot in control_refs], [_box(mask) for mask in source])
        metadata = [{k: v for k, v in slot.items() if k != "box"} for slot in control_refs]
        self.assertCountEqual([slot["field"] for slot in metadata],
                              ["name", "date"] + ["other"] * (len(source) - 2))
        for slot in metadata:
            self.assertEqual(set(slot), {"text", "field", "style", "cell"})
            self.assertEqual((slot["style"], slot["cell"]), ("print", None))
            self.assertTrue(28 <= len(slot["text"]) <= 36)

        again = list(skew_pages(native))
        self.assertEqual(len({image.tobytes() for _, image, _ in pages}), len(ANGLES))
        for angle, (key, image, refs), (key2, image2, refs2) in zip(
                ANGLES, pages, again, strict=True):
            with self.subTest(native=native, angle=angle):
                self.assertEqual((key, refs, image.tobytes()), (key2, refs2, image2.tobytes()))
                self.assertEqual((image.mode, image.size), ("L", (960, 800)))
                width, height = image.size
                composite = Image.new("L", image.size)
                tilted = []
                for mask in source:
                    # Rotate with the same center on an oversized canvas to detect clipping.
                    pad = 128
                    padded = Image.new("L", (width + 2 * pad, height + 2 * pad))
                    padded.paste(mask, (pad, pad))
                    rotated = padded.rotate(angle, Image.Resampling.BILINEAR)
                    x0, y0, x1, y1 = rotated.getbbox()
                    self.assertTrue(pad + 24 < x0 < x1 < pad + width - 24)
                    self.assertTrue(pad + 24 < y0 < y1 < pad + height - 24)
                    # Use same-canvas interpolation for exact sample comparisons.
                    layer = mask.rotate(angle, Image.Resampling.BILINEAR)
                    self.assertIsNone(ImageChops.darker(composite, layer).getbbox())
                    composite = ImageChops.lighter(composite, layer)
                    tilted.append(layer)
                self.assertEqual(ImageChops.invert(image).tobytes(), composite.tobytes())
                self.assertEqual(refs, [dict(slot, box=_box(mask))
                                        for slot, mask in zip(metadata, tilted, strict=True)])
                self.assertEqual(projected_reference(native, angle, 0), refs)
                slope = round(-1000 * tan(radians(angle)))
                corrected = projected_reference(native, angle, slope)
                self.assertEqual(corrected, [dict(slot, box=_projected_box(mask, slope))
                                             for slot, mask in zip(metadata, tilted, strict=True)])
                boxes = [slot["box"] for slot in corrected]
                self.assertTrue(all(y + h <= next_y
                                    for (_, y, _, h), (_, next_y, _, _) in zip(boxes, boxes[1:])))
                if abs(angle) == 6:
                    boxes = [slot["box"] for slot in refs]
                    self.assertTrue(any(y + h > next_y
                                        for (_, y, _, h), (_, next_y, _, _) in zip(boxes, boxes[1:])))

    def test_portable_geometry(self):
        self.check_fixture_geometry(native=False)
        self.assertEqual([key for key, _, _ in skew_pages()], list(KEYS))

    @unittest.skipUnless((FONTS / "Arial.ttf").is_file(), "Native Arial is not installed")
    def test_native_geometry(self):
        self.check_fixture_geometry(native=True)

    def test_integer_shear_preserves_all_samples(self):
        width, height = 13, 6
        mask = Image.new("L", (width, height))
        mask.putdata(range(1, width * height + 1))
        # Half-pixel ties at interior and edge columns, in both directions.
        for slope, shifts in (
            (125, [2, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 0]),
            (-125, [0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1]),
            (0, [0] * width),
        ):
            with self.subTest(slope=slope):
                expected = Image.new("L", (width, height + max(shifts)))
                for x, shift in enumerate(shifts):
                    for y in range(height):
                        expected.putpixel((x, y + shift), mask.getpixel((x, y)))
                actual = _shear(mask, slope)
                self.assertEqual(actual.size, expected.size)
                self.assertEqual(actual.tobytes(), expected.tobytes())
