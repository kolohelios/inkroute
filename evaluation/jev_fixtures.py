"""Standalone synthetic regions for text-style classification."""

from PIL import Image, ImageDraw, ImageFont

from evaluation import cursive


_SIZE = (384, 88)

# Pen paths, not font outlines. Each letter or digit has its own pen lifts.
_BLOCK = {
    "J": (((2, 0), (11, 1)), ((8, 1), (8, 11), (7, 15), (4, 17), (1, 15), (0, 12))),
    "U": (((1, 0), (0, 11), (2, 16), (6, 17), (10, 14), (11, 1)),),
    "N": (((0, 17), (1, 1), (10, 16), (11, 0)),),
    "E": (((11, 1), (1, 0), (0, 17), (11, 16)), ((1, 8), (8, 7))),
    "1": (((2, 5), (7, 0), (6, 17)), ((1, 17), (11, 16))),
    "2": (((1, 4), (3, 1), (8, 0), (11, 3), (10, 7), (0, 17), (12, 16)),),
    "4": (((7, 0), (0, 11), (12, 10)), ((9, 4), (8, 17))),
    "7": (((0, 1), (12, 0), (8, 6), (4, 17)),),
}


def _print(draw, text, x, baseline, size, ink):
    draw.text((x, baseline), text, font=ImageFont.load_default(size=size),
              anchor="ls", fill=ink)


def _block(draw, text, x, baseline, scale, ink, phase):
    for i, letter in enumerate(text):
        j = i + phase
        lean = (-0.13, 0.08, 0.17)[j % 3]
        drop = (0, 2, -1)[j % 3]
        for path in _BLOCK[letter]:
            points = [(round(x + scale * (u + lean * (17 - v))),
                       round(baseline + drop + scale * (v - 17))) for u, v in path]
            draw.line(points, fill=ink, width=round(scale * (1.7 + 0.3 * (j % 2))),
                      joint="curve")
        x += scale * (17 + j % 3)


def _joined(draw, words, x, baseline, scale, slant, ink):
    for start, *paths in words:
        for path in paths:
            points = [(round(x + scale * (start + u + slant * v)),
                       round(baseline - scale * v)) for u, v in path]
            draw.line(points, fill=ink, width=round(1.7 * scale), joint="curve")


def regions():
    """Yield 16 (ID, fresh grayscale image, truth label) triples in fixed order.

    Blank means no text or decoration; an empty field can still have a rule.
    The three June regions pair the same word across writing styles.
    """
    for key, label, paper, render, args in (
        ("print_june", "print", 255, _print, ("JUNE", 29, 61, 32, 25)),
        ("print_digits", "print", 250, _print, ("1724", 47, 56, 38, 40)),
        ("print_notice", "print", 253, _print, ("Keep gate closed", 26, 54, 29, 28)),
        ("block_june", "block", 252, _block, ("JUNE", 31, 60, 1.9, 37, 0)),
        ("block_digits", "block", 249, _block, ("1724", 45, 61, 1.7, 50, 1)),
        ("block_code", "block", 255, _block, ("NE7", 34, 57, 2.1, 28, 2)),
        ("cursive_june", "cursive", 251, _joined,
         (((0, cursive._JUNE),), 30, 56, 1.9, 0.29, 44)),
        ("cursive_message", "cursive", 254, _joined,
         (((0, cursive._SEND), (57, cursive._WORD)), 38, 61, 1.8, 0.34, 30)),
        ("cursive_river", "cursive", 249, _joined,
         (((0, cursive._THE), (45, cursive._RIVER, ((16, 14), (16, 15)))),
          27, 57, 1.65, 0.43, 53)),
    ):
        image = Image.new("L", _SIZE, paper)
        render(ImageDraw.Draw(image), *args)
        yield key, image, label

    for key, label in (
        ("mixed_month", "mixed"), ("mixed_lot", "mixed"), ("mixed_code", "mixed"),
        ("blank_plain", "blank"), ("blank_ruled", "blank"),
        ("nontext_border", "nontext"), ("nontext_grid", "nontext"),
    ):
        image = Image.new("L", _SIZE, 253)
        draw = ImageDraw.Draw(image)
        if key == "mixed_month":
            _print(draw, "Month:", 24, 55, 25, 32)
            _joined(draw, ((0, cursive._JUNE),), 130, 55, 1.65, 0.33, 55)
        elif key == "mixed_lot":
            _print(draw, "Lot:", 28, 58, 27, 28)
            _block(draw, "1724", 105, 58, 1.65, 42, 2)
        elif key == "mixed_code":
            _print(draw, "Code:", 25, 39, 22, 38)
            _block(draw, "NE7", 47, 70, 1.4, 53, 1)
        elif key == "blank_ruled":
            draw.line((23, 65, 359, 65), fill=168)
        elif key == "nontext_border":
            for x in range(31, 330, 24):
                draw.polygon(((x, 44), (x + 9, 34), (x + 18, 44), (x + 9, 54)),
                             outline=54, width=2)
        elif key == "nontext_grid":
            for x in range(33, 354, 40):
                draw.line((x, 18, x, 70), fill=76, width=2)
            for y in (18, 44, 70):
                draw.line((33, y, 354, y), fill=76, width=2)
        yield key, image, label
