"""Synthetic form/non-form pages with one handwritten line per page."""

from functools import lru_cache
from math import sin

from PIL import Image, ImageDraw, ImageFont, ImageOps

from evaluation.cursive import _ROWS


_SIZE = (800, 1000)
_PAPER = 255


@lru_cache(maxsize=8)
def _font(size):
    return ImageFont.load_default(size=size)


def _script(image, row, left, baseline, scale):
    # Rasterize the word trajectories directly on this page's script band.
    width, height = image.width, 140
    top = baseline - 85
    band = Image.new("L", (4 * width, 4 * height), _PAPER)
    pen = ImageDraw.Draw(band)
    for start, *paths in _ROWS[row][3]:
        for path in paths:
            points = []
            for x, y in path:
                u = start + x
                px = left + scale * (u + 0.34 * y)
                py = 85 - scale * y + 1.7 * sin(u / 17 + row)
                points.append((round(4 * px), round(4 * py)))
            for a, b in zip(points, points[1:]):
                weight = 14 if b[1] > a[1] else 9
                pen.line((a, b), fill=28, width=weight)
                r = weight // 2
                pen.ellipse((b[0] - r, b[1] - r, b[0] + r, b[1] + r), fill=28)
    band = band.resize((width, height), Image.Resampling.LANCZOS)
    x0, y0, x1, y1 = ImageOps.invert(band).getbbox()
    box = (x0, top + y0, x1, top + y1)
    # The script has its own whitespace; leave all printed elements untouched.
    image.paste(band.crop((x0, y0, x1, y1)), (x0, top + y0))
    return box


def pages():
    """Yield (id, PIL L image, is_form, tight script-only pixel xyxy box)."""
    for key in ("permit", "blank_request", "dispatch_memo", "personal_letter"):
        image = Image.new("L", _SIZE, _PAPER)
        draw = ImageDraw.Draw(image)

        def text(x, y, value, size=24):
            draw.text((x, y), value, fill=72, font=_font(size))

        def rule(y, left=72, right=728):
            draw.line((left, y, right, y), fill=145, width=2)

        if key == "permit":
            text(72, 76, "Pier access permit", 42)
            text(72, 146, "HARBOR OFFICE  /  TEMPORARY ACCESS", 20)
            rule(196)
            text(72, 236, "Complete one permit per visitor.")
            text(72, 343, "Visitor name")
            text(72, 487, "Access area")
            text(325, 487, "East pier")
            text(72, 610, "Valid through")
            text(325, 610, "30 June")
            for y in (406, 532, 655):
                rule(y, 298)
            text(72, 864, "Return this permit at the exit gate.", 20)
            script = (4, 326, 378, 3.0)  # Elva Vale, the visitor value
            is_form = True
        elif key == "blank_request":
            text(72, 76, "Supply request", 42)
            text(72, 146, "STOCKROOM  /  REQUEST SLIP", 20)
            rule(196)
            text(72, 236, "Fill in all fields before submitting.")
            for y, label in ((340, "Requested by"), (452, "Item"), (564, "Quantity")):
                text(72, y, label)
                rule(y + 42, 298)
            rule(694)
            text(72, 884, "STOCKROOM COPY", 18)
            script = (3, 103, 801, 2.8)  # Send word to me, outside every value slot
            is_form = True
        elif key == "dispatch_memo":
            text(72, 76, "Harbor dispatch memo", 42)
            text(72, 146, "HARBOR OFFICE  /  INTERNAL NOTICE", 20)
            rule(196)
            text(72, 256, "To: East pier crew")
            text(72, 310, "Subject: Morning inspection")
            text(72, 364, "Issued: 17 June")
            rule(427)
            text(72, 472, "Inspect the mooring posts before opening.")
            text(72, 516, "The south gate will remain closed today.")
            text(72, 866, "END OF DISPATCH", 18)
            script = (2, 133, 683, 3.0)  # The river is low, a marginal note
            is_form = False
        else:
            text(620, 59, "17 June", 24)
            text(94, 236, "I reached the coast yesterday evening.", 28)
            text(94, 270, "The fog lifted just before the ferry arrived.", 28)
            text(94, 362, "There is a room here overlooking the bay.", 28)
            text(94, 416, "I will write again after the weekend.", 28)
            text(94, 570, "With love,", 28)
            text(94, 678, "Your cousin", 24)
            script = (1, 97, 181, 3.2)  # My dear Nora, the salutation
            is_form = False
        yield key, image, is_form, _script(image, *script)


def score_box(predicted, expected) -> float:
    """Return IoU of half-open pixel xyxy boxes; missing predictions score zero."""
    if predicted is None:
        return 0.0
    x0, y0, x1, y1 = predicted
    a0, b0, a1, b1 = expected
    overlap = max(0, min(x1, a1) - max(x0, a0)) * max(0, min(y1, b1) - max(y0, b0))
    if not overlap:
        return 0.0
    union = (x1 - x0) * (y1 - y0) + (a1 - a0) * (b1 - b0) - overlap
    return overlap / union
