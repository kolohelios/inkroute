"""Synthetic geometry tests for the pixel-only inclination heuristic."""

import random
import unittest

from evaluation.script_reference import classify


WIDTH, HEIGHT = 240, 66
BOX = (12, 7, 214, 50)


def _strokes(slopes, *, paper=249, ink=33, thickness=3):
    pixels = bytearray([paper]) * (WIDTH * HEIGHT)
    for i, slope in enumerate(slopes):
        for dy in range(i % 3, 44 - i % 4):
            x = 33 + 35*i + round(slope * (dy - 22) / 100)
            pos = (10 + dy) * WIDTH + x
            pixels[pos:pos+thickness] = bytes([ink]) * thickness
    return bytes(pixels)


class ScriptTests(unittest.TestCase):
    def test_upright_and_both_signs(self):
        for slope, kind in ((0, 'print'), (35, 'cursive_line'), (-40, 'cursive_line'),
                            (100, 'cursive_line')):
            with self.subTest(slope=slope):
                result = classify(_strokes([slope]*5), WIDTH, BOX)
                self.assertEqual(set(result), {'kind', 'reason', 'slant'})
                self.assertEqual(result['kind'], kind)
                self.assertRegex(result['reason'], r'^[a-z]+(?:_[a-z]+)*$')
                self.assertIs(type(result['slant']), int)
                self.assertLessEqual(abs(result['slant'] - slope), 5)

    def test_faint_ink(self):
        result = classify(_strokes([-30]*5, paper=217, ink=210), WIDTH, BOX)
        self.assertEqual(result['kind'], 'cursive_line')
        self.assertLessEqual(abs(result['slant'] + 30), 5)

    def test_only_half_open_box_affects_result(self):
        original = _strokes([25]*5)
        l, t, w, h = BOX
        r, b = l + w, t + h
        pixels = bytearray(WIDTH * HEIGHT)
        for y in range(t, b):
            pixels[y*WIDTH+l:y*WIDTH+r] = original[y*WIDTH+l:y*WIDTH+r]
        cropped = b''.join(original[y*WIDTH+l:y*WIDTH+r] for y in range(t, b))
        expected = classify(original, WIDTH, BOX)
        self.assertEqual(expected['kind'], 'cursive_line')
        self.assertEqual(classify(bytes(pixels), WIDTH, list(BOX)), expected)
        self.assertEqual(classify(cropped, r-l, (0, 0, r-l, b-t)), expected)

    def test_insufficient_or_conflicting_strokes(self):
        rng = random.Random(13)
        noise = bytes(37 if rng.randrange(13) == 0 else 247 for _ in range(WIDTH*HEIGHT))
        for pixels in (_strokes([]), _strokes([35]), _strokes([35, -35, 35, -35]), noise):
            with self.subTest(case=pixels.count(33)):
                self.assertEqual(classify(pixels, WIDTH, BOX)['kind'], 'unknown')

    def test_horizontal_rule(self):
        pixels = b'\xff' * (20*WIDTH) + b'\x00' * (2*WIDTH) + b'\xff' * (44*WIDTH)
        self.assertEqual(classify(pixels, WIDTH, BOX)['kind'], 'unknown')

    def test_at_pixel_budget(self):
        width = height = 2000
        row = (b'\x20'*22 + b'\xff'*28) * 40
        self.assertEqual(classify(row*height, width, (0, 0, width, height))['kind'], 'print')

    def test_invalid_and_over_budget(self):
        for pixels, stride, box in ((b'', 0, BOX), (b'\xff', WIDTH, BOX),
                                    (_strokes([]), WIDTH, (0, 0, WIDTH+1, HEIGHT)),
                                    (bytes(4_200_000), 2000, (0, 0, 2000, 2100))):
            with self.subTest(stride=stride, box=box):
                result = classify(pixels, stride, box)
                self.assertEqual(result['kind'], 'unknown')
                self.assertIsNone(result['slant'])


if __name__ == '__main__':
    unittest.main()
