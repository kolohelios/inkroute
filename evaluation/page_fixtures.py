"""In-memory synthetic development pages and pixel-space references."""

from functools import lru_cache
from pathlib import Path
from random import Random

from PIL import Image, ImageChops, ImageDraw, ImageFont


SIZE = (960, 1120)
FONTS = Path("/System/Library/Fonts/Supplemental")


@lru_cache(maxsize=24)
def _font(native, style, size):
    if native:
        filename = "Apple Chancery.ttf" if style == "script" else "Arial.ttf"
        return ImageFont.truetype(str(FONTS / filename), size)
    return ImageFont.load_default(size=size)


def _inside(box, size):
    l, t, r, b = box
    return 0 <= l < r <= size[0] and 0 <= t < b <= size[1]


class _Page:
    def __init__(self, native, *, degraded=False):
        self.native, self.degraded = native, degraded
        self.image = Image.new("L", SIZE, 255)
        self.reference = []
        if degraded:
            paper = Image.new("L", (4, 5))
            paper.putdata([248, 237, 222, 245, 238, 251, 229, 217, 225, 242,
                           248, 235, 248, 222, 234, 251, 232, 246, 216, 241])
            self.image = paper.resize(SIZE, Image.Resampling.BILINEAR)

    def rule(self, x, y, right, bottom):
        ImageDraw.Draw(self.image).line((x, y, right, bottom), fill=145, width=2)

    def line(self, x, y, text, *, field="other", style="print", size=38,
             cell=None, gray=26):
        if not self.native:
            style = "print"
        font = _font(self.native, style, size)
        l, t, r, b = font.getbbox(text)
        width, height = r - l, b - t
        if not _inside((x, y, x + width, y + height), SIZE):
            raise ValueError(f"Text would clip: {text!r}")
        mask = Image.new("L", (width, height))
        ImageDraw.Draw(mask).text((-l, -t), text, font=font, fill=255)
        if self.degraded:
            layer = Image.new("L", SIZE)
            layer.paste(mask, (x, y))
            mask = layer.rotate(1.4, Image.Resampling.BILINEAR, expand=True)
            x, y = ((actual - target) // 2 for actual, target in zip(mask.size, SIZE))
            crop = (x, y, x + SIZE[0], y + SIZE[1])
            l, t, r, b = mask.getbbox()
            if not _inside((l - x, t - y, r - x, b - y), SIZE):
                raise ValueError(f"Skewed text would clip: {text!r}")
            mask, x, y = mask.crop(crop), 0, 0
        # Measure visible changes, not antialiasing rounded away at this contrast.
        area = (x, y, x + mask.width, y + mask.height)
        paper = self.image.crop(area)
        rendered = Image.composite(Image.new("L", mask.size, gray), paper, mask)
        l, t, r, b = ImageChops.difference(paper, rendered).getbbox()
        l, t, r, b = l + x, t + y, r + x, b + y
        for ref in self.reference:
            a, c, w, h = ref["box"]
            if l < a + w and a < r and t < c + h and c < b:
                raise ValueError(f"Overlapping text: {text!r}")
        self.image.paste(rendered, (x, y))
        self.reference.append(dict(text=text, box=[l, t, r - l, b - t],
                                   field=field, style=style, cell=cell))

    def finish(self, key):
        if self.degraded:
            rng = Random(419)
            for _ in range(320):
                x, y = rng.randrange(SIZE[0]), rng.randrange(SIZE[1])
                if not any(l <= x < l + w and t <= y < t + h
                           for l, t, w, h in (ref["box"] for ref in self.reference)):
                    self.image.putpixel((x, y), rng.randrange(98, 204))
        if self.image.size != SIZE or not 5 <= len(self.reference) <= 14:
            raise ValueError(f"Invalid fixture dimensions or region count: {key}")
        return key, self.image, self.reference


def pages(*, native: bool):
    """Yield (key, grayscale image, reference) in fixture order.

    Portable pages use Pillow's default print face even for slots that are
    script on macOS; they exercise layout, not script recognition.
    """
    p = _Page(native)
    p.line(86, 103, "Certificate of Birth", size=58)
    p.rule(86, 207, 874, 207)
    p.line(86, 276, "Name of child")
    p.line(115, 361, "Ovela Brindlewick", field="name", style="script", size=55)
    p.line(86, 505, "Date of birth")
    p.line(115, 590, "17 March 1842", field="date", style="script", size=55)
    p.rule(86, 775, 874, 775)
    p.line(86, 834, "Mallowfen Civil Office", size=33)
    yield p.finish("birth_certificate")

    p = _Page(native)
    p.line(72, 111, "Tallowmere Census Roll", size=55)
    p.line(96, 300, "Resident")
    p.line(537, 300, "Date of birth")
    for y in (375, 535, 695, 855):
        p.rule(72, y, 888, y)
    for x in (72, 514, 888):
        p.rule(x, 375, x, 855)
    for row, (name, date) in enumerate((("Neris Wispwell", "6 July 1821"),
                                        ("Tavin Mossquill", "25 May 1826"),
                                        ("Ivara Duskfern", "9 June 1833")), 1):
        y = 433 + (row - 1) * 160
        p.line(96, y, name, field="name", style="script", cell=[row, 1])
        p.line(537, y, date, field="date", style="script", cell=[row, 2])
    yield p.finish("census")

    p = _Page(native)
    for x, y, text, field in (
        (560, 123, "8 August 1871", "date"),
        (93, 282, "Dear friend,", "other"),
        (112, 417, "The lanterns are lit along the quay.", "other"),
        (93, 514, "I saved a blue ribbon for the fair.", "other"),
        (99, 610, "Come before the last ferry leaves.", "other"),
        (461, 771, "With warm wishes,", "other"),
        (480, 855, "Edrin Bellrush", "name"),
    ):
        p.line(x, y, text, field=field, style="script", size=47)
    yield p.finish("letter")

    p = _Page(native)
    p.line(82, 108, "Fenwillow Parish Register", size=54)
    for y, name, date in ((283, "Sella Thistlewren", "14 October 1806"),
                          (630, "Verran Ashfen", "2 January 1809")):
        p.rule(82, y - 42, 875, y - 42)
        p.line(82, y, "Baptism entry", size=33)
        p.line(102, y + 86, name, style="script", field="name", size=50)
        p.line(102, y + 173, date, field="date", size=38)
    yield p.finish("parish_register")

    p = _Page(native, degraded=True)
    p.line(82, 112, "Bramblewick Market Notice", size=53, gray=73)
    p.line(88, 288, "The west gate opens at first light.", gray=116)
    p.line(84, 401, "Linen stalls will face the fountain.", gray=155)
    p.line(92, 518, "Bring baskets to the weighing shed.", gray=92)
    p.line(86, 657, "23 September 1864", field="date", gray=132)
    p.line(86, 808, "Mave Hollowreed", field="name", gray=104)
    yield p.finish("degraded_print")
