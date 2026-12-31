"""Paired crowding variants for the nonempty E17 synthetic pages."""

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps


_INK = 72


def _printed(text, size):
    font = ImageFont.load_default(size=size)
    bounds = font.getbbox(text)
    stamp = Image.new("L", (bounds[2] - bounds[0], bounds[3] - bounds[1]), 255)
    ImageDraw.Draw(stamp).text((-bounds[0], -bounds[1]), text, font=font, fill=_INK)
    return stamp.crop(ImageOps.invert(stamp).getbbox())


def variants(image, targets):
    """Yield clean, left-label, below-label and rule images from one E17 pair."""
    boxes = tuple(box for box, _ in targets)
    yield "clean", image.copy()
    for name, stamp in (("label", _printed("9", 18)), ("below", _printed("Note", 16)),
                        ("rule", None)):
        layer = Image.new("L", image.size, 255)
        for left, top, right, bottom in boxes:
            if name == "label":
                x = left - 3 - stamp.width
                y = (top + bottom - stamp.height) // 2
                layer.paste(stamp, (x, y))
            elif name == "below":
                layer.paste(stamp, (left, bottom + 3))
            else:
                width = (right - left) // 2
                x = (left + right - width) // 2
                layer.paste(_INK, (x, bottom + 4, x + width, bottom + 6))
        yield name, ImageChops.darker(image, layer)
