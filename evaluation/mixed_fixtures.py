"""Synthetic mixed-layout pages and independent scoring references."""

from collections.abc import Iterator

from PIL import Image, ImageDraw, ImageFont

from evaluation.cursive import cursive_page
from evaluation.diagram_fixtures import PASTELS, PLUM, TEAL
from evaluation.form_fixtures import BLUE, PAPER, PRINT, RULE


REFERENCES = {
    "workshop_mixed": {
        "text": (
            "Saturday Print Workshop\n"
            "Mira Leon\n"
            "Nora Ivo\n"
            "Tess\n"
            "Session record\n"
            "Station: North bench\n"
            "Material: Cotton paper\n"
            "Edition: Twelve sheets\n"
            "Locker code:"
        ),
        "names": ["Mira", "Leon", "Nora", "Ivo", "Tess"],
        "links": [("Mira", "Nora"), ("Leon", "Ivo"), ("Nora", "Tess")],
        "pairs": [
            ("Station:", "North bench"),
            ("Material:", "Cotton paper"),
            ("Edition:", "Twelve sheets"),
        ],
    },
    "cursive_letter": {
        "text": "17 June 1846\nMy dear Nora,\nThe river is low.\nSend word to me.\nElva Vale",
        "names": [], "links": [], "pairs": [],
    },
    "prose_control": {
        "text": (
            "At the tidal inlet\n"
            "The tide left a narrow band of shells along the sand.\n"
            "Beyond the reeds, a heron waited without moving.\n"
            "By noon the wind had erased the tracks on the path."
        ),
        "names": [],
        "links": [],
        "pairs": [],
    },
}


def fixtures() -> Iterator[tuple[str, Image.Image]]:
    """Yield fresh RGB pages without consulting the scoring references."""
    title = ImageFont.load_default(size=48)
    heading = ImageFont.load_default(size=36)
    body = ImageFont.load_default(size=30)

    workshop = Image.new("RGB", (1000, 1400), "white")
    draw = ImageDraw.Draw(workshop)
    draw.text((80, 76), "Saturday Print Workshop", font=title, fill=PRINT)

    nodes = (
        (286, 270, "Mira"), (714, 270, "Leon"),
        (286, 450, "Nora"), (714, 450, "Ivo"),
        (286, 630, "Tess"), (714, 630, ""),
    )
    # Paint ovals over the ends of the four vertical connectors.
    for x, color in ((286, TEAL), (714, PLUM)):
        draw.line((x, 270, x, 630), fill=color, width=4)
    for (x, y, name), color in zip(nodes, PASTELS):
        draw.ellipse((x - 111, y - 51, x + 111, y + 51), fill=color)
        if name:
            draw.text((x, y), name, font=body, fill=PRINT, anchor="mm")

    draw.rectangle((80, 802, 920, 1300), fill=PAPER, outline=RULE, width=3)
    draw.text((116, 834), "Session record", font=heading, fill=PRINT)
    for y in range(908, 1269, 90):
        draw.line((116, y, 884, y), fill=RULE, width=3)
    for y, label, answer in (
        (975, "Station:", "North bench"),
        (1065, "Material:", "Cotton paper"),
        (1155, "Edition:", "Twelve sheets"),
        (1245, "Locker code:", ""),
    ):
        draw.text((116, y), label, font=body, fill=PRINT, anchor="ls")
        if answer:
            draw.text((379, y), answer, font=body, fill=BLUE, anchor="ls")
    draw.rectangle((379, 1217, 580, 1248), fill="black")
    yield "workshop_mixed", workshop

    prose = Image.new("RGB", (1000, 1400), "white")
    draw = ImageDraw.Draw(prose)
    draw.text((80, 76), "At the tidal inlet", font=title, fill=PRINT)
    for row, line in enumerate((
        "The tide left a narrow band of shells along the sand.",
        "Beyond the reeds, a heron waited without moving.",
        "By noon the wind had erased the tracks on the path.",
    )):
        draw.text((80, 190 + 48 * row), line, font=body, fill=PRINT)
    yield "prose_control", prose
    key, note, _ = cursive_page()
    yield key, note.convert('RGB')
