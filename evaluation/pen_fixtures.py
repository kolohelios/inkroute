"""Synthetic development hands drawn from pen paths, not fonts or scans."""

from PIL import Image, ImageChops, ImageDraw

from evaluation.pen_strokes import glyph


# A two-by-two design, not four independent writers. All other parameters
# are shared, including the positions of the lowercase join endpoints.
VARIANTS = (
    ("pen_upright", False, False),
    ("pen_slanted", True, False),
    ("pen_upright_joined", False, True),
    ("pen_slanted_joined", True, True),
)
_SIZE = (960, 800)
_PAPER = 246
_SS = 4
_ABOVE, _BAND_HEIGHT = 96, 135
_LINES = (
    (410, 105, "17 June 1846", "date"),
    (90, 240, "My dear Nora,", "other"),
    (105, 375, "The river is low.", "other"),
    (105, 510, "Send word to me.", "other"),
    (490, 645, "Elva Vale", "name"),
)
_DRIFT = (0, 1, 2, 2, 1, 0, -1, -2, -2, -1)
_TONES = [_PAPER - (220 * alpha + 127) // 255 for alpha in range(256)]


def _stroke(draw, points, width, pressure):
    points = [(round(x * _SS), round(y * _SS)) for x, y in points]
    # getbbox() alone would miss a whole stroke falling off the canvas.
    pad = 3 * _SS + width
    if not all(pad <= x < _SIZE[0] * _SS - pad and pad <= y < _BAND_HEIGHT * _SS - pad
               for x, y in points):
        raise ValueError("pen stroke outside safe rendering area")
    if len(points) > 1:
        draw.line(points, fill=pressure, width=width)
    # Round joins and caps; a one-point path still leaves a pen dot.
    lo, hi = (width - 1) // 2, width // 2
    for x, y in points:
        draw.ellipse((x - lo, y - lo, x + hi, y + hi), fill=pressure)


def _line(text, x, row, slanted, joined):
    size = (_SIZE[0], _BAND_HEIGHT)
    mask = Image.new("L", tuple(side * _SS for side in size))
    draw = ImageDraw.Draw(mask)
    slant = 0.30 if slanted else 0
    exit_point = None
    for i, char in enumerate(text):
        if char == " ":
            x += 25
            exit_point = None
            continue

        # Position-derived variation is shared by the two hands.
        phase = i + 3 * row
        sx = 3.8 + 0.13 * (phase * 3 % 5 - 2)
        sy = 3.8 + 0.07 * (phase * 2 % 5 - 2)
        baseline = _ABOVE + _DRIFT[phase % len(_DRIFT)]
        width = 12 + phase * 3 % 5 - 2  # In supersampled pixels.
        pressure = 225 + 5 * (phase * 5 % 7 - 3)
        advance, strokes = glyph(char)
        if joined and char.islower() and exit_point is not None:
            # Bridge the actual transformed endpoints, including baseline drift.
            _stroke(draw, (exit_point, (x, baseline)), width, pressure)
        for path in strokes:
            _stroke(draw, [(x + u * sx - slant * v * sy, baseline + v * sy)
                           for u, v in path], width, pressure)
        x += advance * sx
        exit_point = (x, baseline) if char.islower() else None
        following = text[i + 1:i + 2]
        x += 3 if following in (",", ".") else 7

    return mask.resize(size, Image.Resampling.LANCZOS).point(_TONES)


def pen_pages():
    """Yield fresh (key, grayscale page, reference) triples for each variant."""
    paper = Image.new("L", (_SIZE[0], _BAND_HEIGHT), _PAPER)
    for key, slanted, joined in VARIANTS:
        image = Image.new("L", _SIZE, _PAPER)
        reference = []
        previous_bottom = 0
        for row, (x, baseline, text, field) in enumerate(_LINES):
            band = _line(text, x, row, slanted, joined)
            box = ImageChops.difference(paper, band).getbbox()
            l, t, r, b = box
            top = baseline - _ABOVE
            if not (previous_bottom <= top + t < top + b <= _SIZE[1]):
                raise ValueError(f"Pen line overlaps or leaves the page: {text!r}")
            image.paste(band.crop(box), (l, top + t))
            previous_bottom = top + b
            # These are all script targets, independent of the slant heuristic.
            reference.append(dict(text=text, box=[l, top + t, r - l, b - t],
                                  field=field, style="script", cell=None))
        yield key, image, reference
