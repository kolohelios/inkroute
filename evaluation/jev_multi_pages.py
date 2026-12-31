"""Synthetic pages for localizing zero or more lines of cursive."""

from PIL import Image, ImageChops, ImageDraw, ImageOps

from evaluation.cursive import _ROWS
from evaluation.jev_pages import _font, _script


_SIZE = (800, 1000)


def _background(layout):
    image = Image.new("L", _SIZE, 255)
    draw = ImageDraw.Draw(image)

    def text(x, y, value, size=24):
        draw.text((x, y), value, fill=72, font=_font(size))

    def rule(y, left=72, right=728):
        draw.line((left, y, right, y), fill=145, width=2)

    if layout == "form":
        text(72, 78, "Pier inspection record", 40)
        text(72, 150, "HARBOR OFFICE / DAILY RECORD", 20)
        rule(195)
        for y, label in ((365, "Date"), (515, "Conditions"), (758, "Signature")):
            text(72, y - 25, label)
            rule(y, 240)
        text(72, 876, "File at the harbor office.", 20)
    elif layout == "memo":
        text(72, 78, "Dispatch memo", 40)
        text(72, 150, "TO: EAST PIER CREW", 20)
        rule(195)
        text(72, 300, "Please review the rota.")
        text(72, 380, "Post the notice today.")
        text(72, 610, "Update the log by noon.")
        text(72, 810, "Signed:")
        rule(840, 180, 550)
    elif layout == "prose":
        text(72, 78, "Notes from the coast", 40)
        for y, line in enumerate((
            "The ferry docked at dawn.",
            "Clouds hid the headland.",
            "We followed the quay east.",
            "The tide turned before noon.",
            "Boats returned at dusk.",
        ), start=4):
            text(72, y * 60, line)
    else:
        text(548, 82, "From the coast", 28)
        text(78, 896, "PERSONAL CORRESPONDENCE", 16)
    return image


def _degrade(image):
    small = image.resize((400, 500), Image.Resampling.BOX)
    return small.resize(_SIZE, Image.Resampling.BILINEAR).point(
        [255 - (255 - value) * 3 // 5 for value in range(256)]
    )


def pages():
    """Yield (key, L image, [(tight half-open xyxy box, exact pen text), ...])."""
    letter = ((1, 94, 249, 2.8), (2, 134, 423, 3.0), (3, 106, 578, 2.7))
    for key, layout, lines in (
        ("empty_form", "form", ()),
        ("typed_memo", "memo", ()),
        ("signed_form", "form", ((4, 306, 739, 2.9),)),
        ("annotated_prose", "prose", ((2, 453, 447, 1.6),)),
        ("filled_form", "form", ((0, 278, 386, 2.6), (2, 261, 537, 2.4))),
        ("corrected_memo", "memo", ((3, 355, 419, 2.0), (0, 474, 646, 2.1))),
        ("letter", "letter", letter),
        ("degraded_letter", "letter", letter),
    ):
        image = _background(layout)
        degraded = key == "degraded_letter"
        if degraded:
            image = _degrade(image)
        targets = []
        for row, left, baseline, scale in lines:
            pen = Image.new("L", _SIZE, 255)
            box = _script(pen, row, left, baseline, scale)
            if degraded:
                pen = _degrade(pen)
                box = ImageOps.invert(pen).getbbox()
            image = ImageChops.darker(image, pen)
            targets.append((box, _ROWS[row][1]))
        targets.sort(key=lambda target: target[0][1])
        yield key, image, targets
