"""Synthetic print pages for paragraph order and grouping development."""

from PIL import Image, ImageChops, ImageDraw

from evaluation.page_fixtures import SIZE, _font, _inside


class _ParagraphPage:
    def __init__(self, native, *, size, leading):
        self.image = Image.new("L", SIZE, 255)
        self.reference = []
        self.font = _font(native, "print", size)
        self.leading = leading
        self.paragraph_number = 0

    def paragraph(self, x, baseline, *lines, indent=0, field="other"):
        self.paragraph_number += 1
        for index, text in enumerate(lines):
            self._line(x + (indent if index == 0 else 0),
                       baseline + index * self.leading, text, field)

    def _line(self, x, baseline, text, field):
        left, top, right, bottom = self.font.getbbox(text, anchor="ls")
        origin_x, origin_y = x + left, baseline + top
        if not _inside((origin_x, origin_y, x + right, baseline + bottom), SIZE):
            raise ValueError(f"Text would clip: {text!r}")

        # Draw at a common baseline, then measure the actual nonwhite pixels.
        tile = Image.new("L", (right - left, bottom - top), 255)
        ImageDraw.Draw(tile).text((-left, -top), text, font=self.font, anchor="ls", fill=26)
        bounds = ImageChops.invert(tile).getbbox()
        if bounds is None:
            raise ValueError(f"Text has no visible ink: {text!r}")
        l, t, r, b = bounds
        l, t, r, b = l + origin_x, t + origin_y, r + origin_x, b + origin_y
        for slot in self.reference:
            a, c, w, h = slot["box"]
            if l < a + w and a < r and t < c + h and c < b:
                raise ValueError(f"Overlapping text: {text!r}")
        self.image.paste(tile.crop(bounds), (l, t))
        self.reference.append(dict(text=text, box=[l, t, r - l, b - t], field=field,
                                   style="print", cell=None, paragraph=self.paragraph_number))

    def finish(self, key):
        if not 6 <= len(self.reference) <= 12:
            raise ValueError(f"Invalid fixture line count: {key}")
        return key, self.image, self.reference


def paragraph_pages(native=False):
    """Yield three (key, grayscale image, reference) triples in fixture order.

    Paragraph numbers start at one on each page and follow reading order.
    A letter's date, greeting, and signature are standalone blocks.
    """
    page = _ParagraphPage(native, size=32, leading=46)
    page.paragraph(98, 163, "14 May 1974", field="date")
    page.paragraph(98, 245, "Dear Mara,")
    page.paragraph(98, 317, "The carpenter finished the bookcase on Friday,",
                   "and we moved it into the reading room before",
                   "the evening meeting. It fits by the window.")
    page.paragraph(98, 481, "Could you bring the spare labels on Tuesday?",
                   "We can sort the new books after lunch and",
                   "leave the bottom shelf free for returns.")
    page.paragraph(98, 645, "Nella Brookmere", field="name")
    yield page.finish("paragraph_letter")

    page = _ParagraphPage(native, size=27, leading=40)
    # Read the whole left column before moving to the right column.
    page.paragraph(92, 226, "The garden gate opens at",
                   "eight on Saturday. Meet",
                   "beside the tool shed.")
    page.paragraph(92, 376, "Bring gloves and a trowel",
                   "if you have them to spare.")
    page.paragraph(518, 226, "Seed trays are on the",
                   "bench by the rain barrel.",
                   "Use the shallow trays first.")
    page.paragraph(518, 376, "Leave the empty pots by",
                   "the tap for rinsing later.")
    yield page.finish("paragraph_columns")

    page = _ParagraphPage(native, size=32, leading=46)
    page.paragraph(98, 224, "The station clock had stopped during the storm.",
                   "By noon the porter had borrowed a ladder from",
                   "the baker and carried it across the square.", indent=38)
    page.paragraph(98, 362, "A loose wire was all he found behind the dial.",
                   "He tucked it back under the brass clip and",
                   "waited for the minute hand to move.", indent=38)
    page.paragraph(98, 500, "When the clock struck one, the baker heard it",
                   "from her shop. She put a loaf aside for the",
                   "porter and went back to dusting the counter.", indent=38)
    yield page.finish("paragraph_indented")
