"""Synthetic visual regions, including empty shapes and non-document controls."""

from random import Random

from PIL import Image, ImageDraw, ImageFont

from evaluation.cursive import cursive_page


def mixed():
    image = Image.new("RGB", (900, 820), "#fafafa")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=23)
    draw.text((55, 35), "Workshop notes", font=ImageFont.load_default(size=34), fill="black")
    for x in (150, 450, 750):
        draw.line((x, 160, 450, 320), fill="#4585a1", width=3)
    for x, y, label, color in ((150, 160, "Clay", "#ffd2be"), (450, 160, "", "#d3c9ff"),
                                (750, 160, "Water", "#b9e3ee"), (450, 320, "Slip", "#c0eccc")):
        draw.ellipse((x - 100, y - 50, x + 100, y + 50), fill=color)
        draw.text((x, y), label, anchor="mm", fill="#243247", font=font)
    draw.text((55, 420), "Record of trials", font=font, fill="black")
    for i, label in enumerate(("Batch", "Date", "Mass", "Notes", "", "")):
        y = 470 + 55 * i
        draw.line((55, y, 485, y), fill="#8db6ca", width=2)
        draw.text((58, y + 9), label, font=font, fill="black")
    rng = Random(42)
    # A tonal texture proxy, deliberately not a photograph.
    patch = Image.frombytes("L", (256, 224), rng.randbytes(256 * 224))
    image.paste(patch, (576, 480))
    return image


def fixtures():
    page = mixed()
    yield "workshop", page
    yield "grayscale", page.convert("L").convert("RGB")
    name, note, _ = cursive_page()
    yield name, note.convert("RGB")
    yield "blank", Image.new("RGB", (640, 480), "white")
    yield "tinted_paper", Image.new("RGB", (640, 480), "#fff1c8")
    stripes = Image.new("RGB", (640, 480), "white")
    draw = ImageDraw.Draw(stripes)
    for y in range(50, 450, 36):
        draw.line((45, y, 595, y), fill="#444444", width=2)
    yield "empty_ruling", stripes
