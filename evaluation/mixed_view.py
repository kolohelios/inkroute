"""Draw mixed-layout evidence for human review without rendering readings."""

from math import hypot

from PIL import Image, ImageDraw, ImageFont


_PAPER = "#f3f6fa"
_INK = "#17253a"
_MUTED = "#46566d"
_WARNING = "#9b4017"
_STATUS = {
    "candidate": "#2064a6",
    "disagreement": "#91398a",
    "unread": "#a14c14",
    "failed": "#b22642",
    "unexamined": "#536277",
    "withheld": "#52399b",
    "limit": "#7b5911",
    "empty": "#08706b",
}
_LINK = {"partial": "#926515", "supported": "#176554"}
_ROLES = {role: role for role in ("node", "label", "value", "text", "mask")}


def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow before sized default fonts
        try:
            return ImageFont.truetype("DejaVuSans.ttf", size)
        except OSError:
            return ImageFont.load_default()


def _text(draw, xy, text, font, fill):
    x, y = xy
    left, top, _, _ = font.getbbox(text)
    draw.text((x - left, y - top), text, font=font, fill=fill)


def _width(font, text):
    left, _, right, _ = font.getbbox(text)
    return right - left


def _path(draw, points, continuation, stroke):
    if len(points) < 2:
        return
    if continuation == "supported":
        runs = [points]
    else:
        # Keep the dash phase through bends, rather than restarting at each vertex.
        dash, gap = 4 * stroke, 3 * stroke
        phase = 0.0
        runs = []
        for (x, y), (r, b) in zip(points, points[1:]):
            length = hypot(r - x, b - y)
            offset = 0.0
            while offset < length:
                visible = phase < dash
                remaining = (dash if visible else dash + gap) - phase
                step = min(remaining, length - offset)
                end = offset + step
                if visible:
                    runs.append([
                        (x + (r - x) * t / length, y + (b - y) * t / length)
                        for t in (offset, end)
                    ])
                offset = end
                if step == remaining:
                    phase = float(dash) if visible else 0.0
                else:
                    phase += step
    for width, color in ((stroke + 2, "white"), (stroke, _LINK[continuation])):
        for run in runs:
            draw.line(run, fill=color, width=width, joint="curve")


def _badge(draw, text, box, color, font, pad, size, obstacles):
    x, y, r, b = box  # exclusive right and bottom
    w, h = size
    left, top, right, bottom = font.getbbox(text)
    bw, bh = right - left + 2 * pad, bottom - top + 2 * pad
    gap = pad + 1
    for bx, by in ((x, y - gap - bh), (r + gap, y),
                   (x, b + gap), (x - gap - bw, y)):
        if (0 <= bx <= w - bw and 0 <= by <= h - bh
                and not any(bx < ar and bx + bw > ax and by < ab and by + bh > ay
                            for ax, ay, ar, ab in obstacles)):
            break
    else:
        bx, by = max(0, min(x, w - bw)), max(0, min(y, h - bh))
    obstacles.append((bx, by, bx + bw, by + bh))
    draw.rounded_rectangle((bx, by, bx + bw - 1, by + bh - 1),
                           radius=pad, fill=color)
    _text(draw, (bx + pad, by + pad), text, font, "white")


def _with_legend(page, report, font, title, em):
    heading = "Mixed layout  /  REVIEW REQUIRED"
    notes = [("Numbered regions by role and status; no readings shown.", _MUTED)]
    bands = report.get('plain', {}).get('bands', [])
    gaps = sum(b['status'] != 'candidate' for b in bands)
    if gaps:
        notes.append((f"Plain text: {gaps} of {len(bands)} bands without readings (left edge).", _WARNING))
    if any(t.get('body') for t in report['items']):
        notes.append(('Short bars inside nodes: possible caption split, not a verified name.', _MUTED))
    if report["truncated"]:
        notes.append(("Truncated report: some evidence may not be shown.", _WARNING))
    if not report["items"] and not report["links"]:
        notes.append(("No regions or links to show.", _MUTED))
    pad, row = em, round(1.65 * em)
    width = max(page.width, 2 * pad + max(
        _width(title, heading), *(_width(font, text) for text, _ in notes),
        *(3 * em + _width(font, label) for label in (*_STATUS, *_LINK)),
    ))
    y = pad + 2 * em + len(notes) * row
    legend = []
    for group in (_STATUS, _LINK):
        x = pad
        for label, color in group.items():
            span = 3 * em + _width(font, label)
            if x + span > width - pad:
                x, y = pad, y + row
            legend.append((x, y, label, color))
            x += span
        y += row
    result = Image.new("RGB", (width, page.height + y + pad // 2), _PAPER)
    result.paste(page, (0, 0))
    draw = ImageDraw.Draw(result)
    h = page.height
    draw.rectangle((0, h, width - 1, h + max(1, em // 5)), fill=_WARNING)
    _text(draw, (pad, h + pad), heading, title, _INK)
    for i, (note, color) in enumerate(notes):
        _text(draw, (pad, h + pad + 2 * em + i * row), note, font, color)
    for x, y, label, color in legend:
        y += h
        if label in _LINK:
            _path(draw, [(x, y + em // 2), (x + 2 * em, y + em // 2)],
                  label, max(2, em // 6))
        else:
            draw.rounded_rectangle((x, y, x + em - 1, y + em - 1),
                                   radius=em // 4, fill=color)
        _text(draw, (x + 2 * em + em // 4, y), label.capitalize(), font, _INK)
    return result


def overlay(image: Image.Image, report: dict) -> Image.Image:
    """Keep the full source at its original scale and append a review legend.

    The legend may widen a narrow source. Only item IDs and controlled labels
    are drawn; geometry stays on the source, never in the legend.
    """
    w, h = image.size
    em = min(44, max(14, round(max(w, h) / 120)))
    font, title = _font(em), _font(round(1.3 * em))
    stroke = max(2, em // 6)
    page = image.convert("RGB")
    draw = ImageDraw.Draw(page)
    for link in report["links"]:
        _path(draw, [tuple(point) for point in link["path"]], link["continuation"], stroke)

    for band in report.get('plain', {}).get('bands', []):
        if band['status'] != 'candidate':
            _, y, _, height = band['bounds']
            draw.rectangle((0, y, 2*stroke, y+height-1), fill=_STATUS[band['status']])
    marks = []
    for item in report["items"]:
        x, y, bw, bh = item["bounds"]
        box = (max(0, x), max(0, y), min(w, x + bw), min(h, y + bh))
        l, t, r, b = box
        if l >= r or t >= b:
            continue
        if 'body' in item:
            _, top, _, height = item['body']['bounds']
            for edge, delta in ((l, bw//8), (r-1, -bw//8)):
                draw.line((edge, top+height, edge+delta, top+height),
                          fill=_STATUS[item['body']['status']], width=stroke)
        color = _STATUS[item["status"]]
        marks.append((f"{item['id']} {_ROLES[item['role']]}", box, color))
        draw.rectangle((l, t, r - 1, b - 1), outline=color,
                       width=min(stroke, r - l, b - t))

    obstacles = [box for _, box, _ in marks]
    for text, box, color in marks:
        _badge(draw, text, box, color, font, max(2, em // 4), page.size, obstacles)
    return _with_legend(page, report, font, title, em)
