"""Render form geometry for human review, without implying OCR or approval."""

from PIL import Image, ImageDraw, ImageFont


_PAPER = (244, 247, 251)
_INK = (29, 42, 59)
_LABEL = (33, 83, 160)
_ANSWER = (0, 111, 93)
_MASK = (155, 65, 21)
_STATUS = {
    "inline": ("I", "Inline"),
    "below": ("B", "Below"),
    "label_only": ("L", "Label only"),
    "value_only": ("V", "Value only"),
    "obscured": ("O", "Obscured"),
}


def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow before sized default fonts
        try:
            return ImageFont.truetype("DejaVuSans.ttf", size)
        except OSError:
            return ImageFont.load_default()


def _text(draw, xy, text, font, fill):
    left, top, _, _ = font.getbbox(text)
    x, y = xy
    draw.text((x - left, y - top), text, font=font, fill=fill)


def _badge(draw, text, box, color, font, pad, size, obstacles):
    x, y, r, b = box  # exclusive right and bottom
    w, h = size
    left, top, right, bottom = font.getbbox(text)
    bw, bh = right - left + 2 * pad, bottom - top + 2 * pad
    gap = 2 * pad
    opacity = 246
    for bx, by in ((x, y - gap - bh), (r + gap, y),
                   (x, b + gap), (x - gap - bw, y)):
        br, bb = bx + bw, by + bh
        if (0 <= bx and br <= w and 0 <= by and bb <= h
                and not any(bx < ar and br > ax and by < ab and bb > ay
                            for ax, ay, ar, ab in obstacles)):
            break
    else:
        # A crowded row can leave no adjacent space; keep ink visible underneath.
        bx, by = max(0, min(x, w - bw)), max(0, min(y, h - bh))
        opacity = 192
    obstacles.append((bx, by, bx + bw, by + bh))
    draw.rounded_rectangle((bx, by, bx + bw - 1, by + bh - 1), radius=pad,
                           fill=(*color, opacity))
    _text(draw, (bx + pad, by + pad), text, font, "white")


def _footer(report, page_width, font, title, em):
    """Measure and wrap legend items without growing with the field count."""
    heading = "Form layout  /  REVIEW REQUIRED"
    note = "Geometry only; no OCR text shown."
    roles = [("Label", _LABEL), ("Answer region", _ANSWER),
             ("Suspected mask (not an answer)", _MASK)]
    statuses = [(f"{code}  {label}", _INK) for code, label in _STATUS.values()]
    warnings = []
    if not report["fields"]:
        warnings.append("No fields to show.")
    if report["truncated"]:
        warnings.append("Truncated report: some fields may not be shown.")

    def span(text, face=font):
        left, _, right, _ = face.getbbox(text)
        return right - left

    pad = em
    texts = [note, *warnings, *(text for text, _ in roles + statuses)]
    width = max(page_width, 26 * em,
                2 * pad + max(span(heading, title), *(span(text) for text in texts)))
    items = [(pad, pad, heading, title, _INK)]
    y = pad + (3 * em + 1) // 2
    items.append((pad, y, note, font, _INK))
    y += em + pad // 2
    for group in (roles, statuses):
        x = pad
        for text, color in group:
            length = span(text)
            if x + length > width - pad:
                x, y = pad, y + em + pad // 3
            items.append((x, y, text, font, color))
            x += length + pad
        y += em + pad // 2
    for warning in warnings:
        items.append((pad, y, warning, font, _MASK))
        y += em + pad // 3
    return width, y + pad // 2, items


def overlay(image: Image.Image, report: dict) -> Image.Image:
    """Keep the page at its original coordinates and append a review legend."""
    w, h = image.size
    em = min(48, max(15, round(max(w, h) / 120)))
    font, title = _font(em), _font(round(em * 1.25))
    pad = max(3, em // 4)
    stroke = max(2, em // 5)
    page = image.convert("RGB")
    draw = ImageDraw.Draw(page, "RGBA")
    marks = []
    for field in report["fields"]:
        code = _STATUS[field["status"]][0]
        for key, color in (("label", _LABEL),
                           ("value", _MASK if field["status"] == "obscured" else _ANSWER)):
            bounds = field[key]
            if bounds is None:
                continue
            x, y, bw, bh = bounds
            r, b = x + bw, y + bh
            box = (x, y, r, b)
            marks.append((f"{field['id']} {code}", box, color))
            draw.rectangle((max(0, x - stroke), max(0, y - stroke),
                            min(w - 1, r + stroke - 1), min(h - 1, b + stroke - 1)),
                           outline=(*color, 230), width=stroke)
    obstacles = [box for _, box, _ in marks]
    for text, box, color in marks:
        _badge(draw, text, box, color, font, pad, page.size, obstacles)

    width, footer_height, items = _footer(report, w, font, title, em)
    result = Image.new("RGB", (width, h + footer_height), _PAPER)
    result.paste(page, (0, 0))
    draw = ImageDraw.Draw(result)
    draw.rectangle((0, h, width - 1, h + max(2, stroke) - 1), fill=(200, 212, 229))
    for x, y, text, face, color in items:
        _text(draw, (x, h + y), text, face, color)
    return result
