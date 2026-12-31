"""Synthetic forms: mixed rows test pairing without inventing missing values;
black writing with blue graphics and an unruled form are controls.
"""

from collections.abc import Iterator

from PIL import Image, ImageDraw, ImageFont


PAPER = "#f7f5ee"
RULE = "#c5dfdb"
PRINT = "#303030"
BLUE = "#374a98"


def fixtures() -> Iterator[tuple[str, Image.Image]]:
    """Yield fresh RGB images for the mixed, black-ink, and unruled cases."""
    font = ImageFont.load_default(size=22)

    mixed = Image.new("RGB", (900, 700), PAPER)
    draw = ImageDraw.Draw(mixed)
    for y in range(92, 669, 64):
        draw.line((48, y, 852, y), fill=RULE, width=2)

    # Each row shares a baseline across printed labels and blue entries.
    rows = (
        ((60, "Sample:", PRINT), (250, "River clay", BLUE)),
        ((60, "Tray:", PRINT), (250, "B14", BLUE),
         (470, "Shelf:", PRINT), (625, "Upper", BLUE)),
        ((60, "Condition:", PRINT), (250, "Dry", BLUE)),
        ((60, "Reviewed by:", PRINT),),  # Unfilled field.
        ((60, "Storage code:", PRINT),),  # Redacted, not unfilled.
        ((60, "HANDLING NOTES", PRINT),),
        ((60, "Container:", PRINT), (250, "Paper sleeve", BLUE)),
        ((60, "Instructions:", PRINT),),
        ((80, "Keep flat until sorted", BLUE),),
        (),  # Entirely blank ruled row.
    )
    for row, entries in enumerate(rows):
        for x, text, color in entries:
            draw.text((x, 74 + 64 * row), text, font=font, fill=color, anchor="ls")
    draw.rectangle((250, 310, 413, 333), fill="black")
    yield "mixed_ruled", mixed

    black_ink = Image.new("RGB", (760, 470), "#faf8f0")
    draw = ImageDraw.Draw(black_ink)
    for y in range(96, 417, 64):
        draw.line((36, y, 724, y), fill=RULE, width=2)
    draw.text((48, 78), "Tool return register", font=font, fill="black", anchor="ls")
    for y, label, value in (
        (142, "Tool:", "Hand rake"),
        (206, "Returned:", "Tuesday"),
        (270, "Bin:", "South rack"),
    ):
        draw.text((48, y), label, font=font, fill="black", anchor="ls")
        draw.text((232, y), value, font=font, fill="black", anchor="ls")
    # Same blue as the mixed form's answers, but only decorative marks.
    draw.ellipse((597, 114, 622, 139), outline=BLUE, width=3)
    draw.polygon(((594, 202), (611, 177), (628, 202)), fill=BLUE)
    draw.rectangle((597, 242, 622, 265), outline=BLUE, width=3)
    yield "black_ink_ruled", black_ink

    unruled = Image.new("RGB", (760, 470), PAPER)
    draw = ImageDraw.Draw(unruled)
    draw.text((48, 78), "Seed packet", font=font, fill=PRINT, anchor="ls")
    for y, label, value in (
        (142, "Variety:", "Dwarf pea"),
        (206, "Batch:", "Spring trial"),
    ):
        draw.text((48, y), label, font=font, fill=PRINT, anchor="ls")
        draw.text((232, y), value, font=font, fill=BLUE, anchor="ls")
    yield "unruled", unruled
