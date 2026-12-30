"""Deskew tests with synthetic grayscale pages."""

import unittest

from evaluation.deskew_reference import correct, source_bounds


def _noop():
    pass


def _page(width, height, bands, markers=False):
    """Draw separated bands of short, varied strokes on white paper."""
    pixels = bytearray(b"\xff") * (width * height)
    for i, (baseline, slope) in enumerate(bands):
        for x in range(8, width - 8):
            if (x + i * 7) % 23 < 6:
                continue
            bottom = baseline + (slope * x + 500) // 1000
            if (x + i * 11) % 39 < 5:
                bottom += 1
            for y in range(bottom - (x // 5 + i) % 4, bottom + 1):
                pixels[y * width + x] = 20 + ((x + y) % 128)
    if markers:
        # Distinct, non-white corners expose clipping, interpolation or wraparound.
        for i, pos in enumerate((0, width - 1, width * (height - 1), len(pixels) - 1)):
            pixels[pos] = 231 + i
    return bytes(pixels)


class DeskewTest(unittest.TestCase):
    def test_both_signs_and_lossless_edges(self):
        width, height = 337, 181
        for slope in (-120, -104, -35, 35, 104, 120):
            with self.subTest(slope=slope):
                pixels = _page(width, height, [(y, slope) for y in (47, 72, 98, 137)], True)
                result = correct(pixels, width, height, _noop)
                output, out_height, fitted, reason = result
                self.assertEqual(reason, "corrected")
                self.assertLessEqual(abs(fitted - slope), 3)
                self.assertLessEqual(abs(fitted), 120)
                end = (fitted * (width - 1) + 500) // 1000
                self.assertEqual(out_height, height + abs(end))
                self.assertEqual(len(output), width * out_height)
                for x in range(width):
                    offset = max(0, end) - (fitted * x + 500) // 1000
                    self.assertEqual(output[x::width], b"\xff" * offset + pixels[x::width]
                                     + b"\xff" * (out_height - height - offset))
                self.assertEqual(correct(pixels, width, height, _noop), result)

    def test_unchanged_controls(self):
        width, height = 310, 190
        cases = [
            (b"\xff" * (width * height), "insufficient_evidence"),
            (b"\x00" * (width * height), "insufficient_evidence"),
            (_page(width, height, [(y, 0) for y in (30, 60, 90)]), "no_skew"),
            (_page(width, height, [(60, -60)]), "insufficient_evidence"),
            (_page(width, height, [(60, -60), (100, -60)]), "insufficient_evidence"),
            (_page(width, height, [(45, 65), (80, 65), (120, -65), (160, -65)]),
             "insufficient_evidence"),
        ]
        for pixels, expected in cases:
            with self.subTest(expected=expected, ink=pixels.count(255)):
                output, out_height, slope, reason = correct(pixels, width, height, _noop)
                self.assertIs(output, pixels)
                self.assertEqual((out_height, slope, reason), (height, 0, expected))

    def test_bounds_match_pixel_enumeration(self):
        width, height = 31, 9
        for slope in (-120, -100, 0, 100, 120):
            end = (slope * (width - 1) + 500) // 1000
            for x, w in ((0, width), (0, 3), (3, 7), (27, 4)):
                for y in range(height + abs(end)):
                    for h in (1, min(4, height + abs(end) - y)):
                        box = [x, y, w, h]
                        points = [(col, row) for col in range(x, x + w) for row in range(height)
                                  if y <= row + max(0, end) - (slope * col + 500) // 1000 < y + h]
                        if not points:
                            with self.assertRaises(ValueError):
                                source_bounds(box, width, height, slope)
                        else:
                            xs, ys = zip(*points)
                            self.assertEqual(source_bounds(box, width, height, slope),
                                             [min(xs), min(ys), max(xs) - min(xs) + 1,
                                              max(ys) - min(ys) + 1])

    def test_busy_raster_abstains_at_sample_cap(self):
        pixels = (b"\x00" * 256 + b"\xff" * 256) * 300
        self.assertEqual(correct(pixels, 256, 600, _noop), (pixels, 600, 0, "insufficient_evidence"))

    def test_size_caps(self):
        for width, height in ((257, 9980), (2048, 2048)):
            with self.subTest(width=width, height=height):
                pixels = _page(width, height, [(y, 105) for y in (44, 88, 132, 176)])
                output, out_height, slope, reason = correct(pixels, width, height, _noop)
                self.assertIs(output, pixels)
                self.assertEqual((out_height, slope, reason), (height, 0, "size_limit"))
        # An output exactly at the height cap is allowed.
        width, height = 400, 9958
        pixels = _page(width, height, [(y, 105) for y in (44, 88, 132, 176)])
        output, out_height, slope, reason = correct(pixels, width, height, _noop)
        self.assertEqual((out_height, slope, reason), (10_000, 105, "corrected"))
        self.assertEqual(len(output), 4_000_000)

    def test_cancel_propagates_before_and_during_work(self):
        class Cancelled(Exception):
            pass

        width, height = 320, 160
        pixels = _page(width, height, [(y, 62) for y in (40, 70, 100)])
        calls = 0
        cancel_at = None
        cancellation = Cancelled()

        def check():
            nonlocal calls
            calls += 1
            if calls == cancel_at:
                raise cancellation

        self.assertEqual(correct(pixels, width, height, check)[3], "corrected")
        total = calls
        for cancel_at in (1, 5, total // 2, total - 1):
            calls = 0
            with self.assertRaises(Cancelled) as raised:
                correct(pixels, width, height, check)
            self.assertIs(raised.exception, cancellation)
            self.assertEqual(calls, cancel_at)


if __name__ == "__main__":
    unittest.main()
