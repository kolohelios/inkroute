"""Synthetic print pages for development and corrected-frame scoring."""

from PIL import Image, ImageChops, ImageDraw

from evaluation.page_fixtures import _font


ANGLES = (-6, -4, -2, 0, 2, 4, 6)
SIZE = (960, 800)
LINES = (
    ("The lantern keeper opened the gate.", "other"),
    ("Three blue barges waited downstream.", "other"),
    ("Elowen Mirabel Vale Thistledown", "name"),
    ("Wednesday, 24 September 1873", "date"),
    ("The mill wheel turned before dawn.", "other"),
    ("We counted seven sacks by the door.", "other"),
    ("A narrow path led back to the quay.", "other"),
)


def _source_masks(native):
    font = _font(native, "print", 36)
    masks = []
    for row, (text, _) in enumerate(LINES):
        mask = Image.new("L", SIZE)
        ImageDraw.Draw(mask).text((156, 245 + 51 * row), text, font=font,
                                  fill=255, anchor="ls")
        masks.append(mask)
    return masks


def _tilt(masks, angle):
    for mask in masks:
        yield mask.rotate(angle, resample=Image.Resampling.BILINEAR, expand=False)


def _shear(mask, slope):
    """Move whole columns without resampling (slope is in thousandths)."""
    width, height = mask.size

    def q(x):
        return (slope * x + 500) // 1000

    end = q(width - 1)
    top = max(0, end)
    result = Image.new("L", (width, height + abs(end)))
    left, y0, right, y1 = mask.getbbox()
    for x in range(left, right):
        result.paste(mask.crop((x, y0, x + 1, y1)), (x, y0 + top - q(x)))
    return result


def _slot(text, field, mask):
    left, top, right, bottom = mask.getbbox()
    return dict(text=text, field=field, style="print", cell=None,
                box=[left, top, right - left, bottom - top])


def skew_pages(native=False):
    """Yield (key, grayscale image, reference) in ANGLES order.

    These references describe the tilted canvas and may overlap vertically.
    Use projected_reference for scoring after a deskew shear.
    """
    source = _source_masks(native)
    for angle in ANGLES:
        key = f"skew_{'m' if angle < 0 else 'p' if angle > 0 else ''}{abs(angle)}"
        ink = Image.new("L", SIZE)
        reference = []
        for (text, field), mask in zip(LINES, _tilt(source, angle), strict=True):
            ink = ImageChops.lighter(ink, mask)
            reference.append(_slot(text, field, mask))
        yield key, ImageChops.invert(ink), reference


def projected_reference(native, angle, slope):
    """Return the same slots with tight bounds in the integer-sheared canvas."""
    masks = _tilt(_source_masks(native), angle)
    return [_slot(text, field, _shear(mask, slope))
            for (text, field), mask in zip(LINES, masks, strict=True)]
