"""Pillow review overlay for proposed diagram links (not inferred relationships)."""

from PIL import Image, ImageDraw, ImageFont


_INK = {
    "marked": (0, 108, 96),
    "uncertain": (153, 88, 8),
    "no_mark_detected": (71, 90, 113),
}
_LINK = (108, 55, 173)
_PARTIAL = (178, 70, 0)
_PAPER = (245, 247, 251)
_TEXT = (26, 38, 56)


def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow before sized default fonts
        return ImageFont.load_default()


def _badge(draw, label, box, color, font, obstacles, size):
    x, y, r, b = box
    w, h = size
    left, top, right, bottom = font.getbbox(label)
    bw, bh = right - left + 8, bottom - top + 6
    positions = [(x, y - bh - 3), (r + 3, y), (x - bw - 3, y), (x, b + 3)]
    for bx, by in positions:
        end_x, end_y = bx + bw, by + bh
        if (0 <= bx and end_x < w and 0 <= by and end_y < h
                and not any(bx < ar and end_x > ax and by < ab and end_y > ay
                            for ax, ay, ar, ab in obstacles)):
            obstacles.append((bx, by, end_x, end_y))
            opacity = 245
            break
    else:
        # With no nearby whitespace, keep the corner label small and translucent.
        bx, by = max(0, min(x, w - bw)), max(0, min(y, h - bh))
        opacity = 165
    draw.rounded_rectangle((bx, by, bx + bw, by + bh), radius=4,
                           fill=(*color, opacity))
    draw.text((bx + 4 - left, by + 3 - top), label,
              fill=(255, 255, 255, opacity), font=font)


def _footer(report, width, font):
    """Lay out text and compact, wrapping ID chips relative to the page bottom."""
    items = []
    y = 13

    def line(text, color=_TEXT, step=22):
        nonlocal y
        items.append((18, y, text, color, None))
        y += step

    def chips(label, values, color):
        nonlocal y
        line(label if values else f"{label}: none", color, step=19)
        if not values:
            return
        x = 18
        for value in values:
            span = int(font.getlength(value) + 13)
            if x + span > width - 18:
                x, y = 18, y + 22
            items.append((x, y, value, color, span))
            x += span + 5
        y += 27

    line("Diagram proposals  /  REVIEW REQUIRED", step=25)
    line("No relationship is inferred. Purple: supported trace. Orange: partial; check endpoints.")
    line("Node outlines and ID badges:", step=18)
    for state, color in _INK.items():
        line(state.replace("_", " ").capitalize(), color, step=18)
    if report["truncated"]:
        line("Truncated report: some items may not be shown.", _INK["uncertain"])
    for state, label, color in (("supported", "Supported traces", _LINK), ("partial", "Partial traces", _PARTIAL)):
        chips(f"{label} (upper > lower)", [f"{p['upper']} > {p['lower']}"
                                         for p in report["links"] if p["continuation"] == state], color)
    chips("Unresolved upper nodes (no proposed link to the next row)",
          [str(node) for node in report["unresolved"]], _TEXT)
    return items, y + 10


def overlay(image: Image.Image, report: dict) -> Image.Image:
    """Keep the page at its original coordinates and append a review footer."""
    w, h = image.size
    width = max(w, 1000 if len(report["links"]) > 80 else 720)
    font, title = _font(14), _font(18)
    footer, footer_height = _footer(report, min(width, 1120), font)
    result = Image.new("RGB", (width, h + footer_height), _PAPER)
    result.paste(image, (0, 0))
    draw = ImageDraw.Draw(result, "RGBA")
    stroke = min(6, max(2, round(max(w, h) / 430)))

    for link in report["links"]:
        path = [tuple(point) for point in link["path"]]
        color = _LINK if link["continuation"] == "supported" else _PARTIAL
        draw.line(path, fill=(*color, 205), width=stroke, joint="curve")

    boxes = [(x, y, x + nw, y + nh) for x, y, nw, nh in
             (node["bounds"] for node in report["nodes"])]
    obstacles = boxes.copy()
    for node, (x, y, r, b) in zip(report["nodes"], boxes):
        color = _INK[node["ink"]]
        # Outline from the outside where possible, retaining edges at the page rim.
        draw.rectangle((max(0, x - stroke), max(0, y - stroke),
                        min(w - 1, r + stroke - 1), min(h - 1, b + stroke - 1)),
                       outline=(*color, 220), width=stroke)
    for node, box in zip(report["nodes"], boxes):
        _badge(draw, str(node["id"]), box, _INK[node["ink"]], font, obstacles, (w, h))

    draw.rectangle((0, h, width - 1, result.height - 1), fill=_PAPER)
    draw.line((0, h, width - 1, h), fill=(194, 204, 221), width=2)
    for index, (x, y, text, color, span) in enumerate(footer):
        if span is not None:
            draw.rounded_rectangle((x, h + y, x + span, h + y + 18), radius=4,
                                   fill=(230, 234, 243))
            x, y = x + 6, y + 3
        draw.text((x, h + y), text, fill=color, font=title if index == 0 else font,
                  anchor="lt")
    return result
