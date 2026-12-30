"""Frozen script-slant-v2 Python reference for evaluation only, never packaged."""

from collections import Counter

from consumer.permit import MAX_PIXELS


_MAX_SLOPE = 125
_SLOPES = range(-_MAX_SLOPE, _MAX_SLOPE + 1, 5)


def _result(kind, reason, slant=None):
    return dict(kind=kind, reason=reason, slant=slant)


def _quantile(hist, rank):
    for value in range(256):
        rank -= hist[value]
        if rank < 0:
            return value
    return 255


def _shift(bits, dx):
    # The leftmost pixel is the most significant bit.
    return bits << dx if dx >= 0 else bits >> -dx


def _paths(rows, pitch, slope, tracks=False):
    """Count ink aligned at five positions on a sheared vertical path."""
    offsets = (round(slope * pitch * i / 100) for i in range(1, 5))
    rb, rc, rd, re = (rows if not dx else [_shift(row, dx) for row in rows]
                      for dx in offsets)
    hits = (a & b & c & d & e for a, b, c, d, e in
            zip(rows, rb[pitch:], rc[2*pitch:], rd[3*pitch:], re[4*pitch:]))
    if not tracks:
        return sum(hit.bit_count() for hit in hits)
    support = 0
    for y, hit in enumerate(hits):
        if hit:
            support |= _shift(hit, round(slope * y / 100) + len(rows))
    return support


def classify(pixels, page_width, box):
    """Classify grayscale bytes inside an Inkroute (left, top, width, height) box.

    Slant is in pixels per 100 rows, positive when x increases down the page.
    This measures inclination, not handwriting identity (e.g. italic type can
    also be inclined). Abstain when the line supplies no clear repeated angle.
    """
    unknown = 'unknown'
    if (not isinstance(pixels, bytes) or type(page_width) is not int or page_width <= 0
            or len(pixels) % page_width or not isinstance(box, (tuple, list))
            or len(box) != 4 or any(type(v) is not int for v in box)):
        return _result(unknown, 'invalid_input')
    left, top, w, h = box
    right, bottom = left + w, top + h
    if not (0 <= left < right <= page_width and 0 <= top < bottom <= len(pixels) // page_width):
        return _result(unknown, 'invalid_box')
    # Reject oversized crops and tall strips before allocating row bitsets.
    if w * h > MAX_PIXELS or h > 4 * w:
        return _result(unknown, 'unsupported_size')
    if w < 8 or h < 9:
        return _result(unknown, 'too_small')

    crop = [pixels[y + left:y + right] for y in range(top * page_width, bottom * page_width, page_width)]
    hist = Counter(b''.join(crop))
    # Estimate contrast within the crop; do not assume white paper or black ink.
    paper = _quantile(hist, w * h * 4 // 5)
    ink = _quantile(hist, w * h // 20)
    threshold = paper - max(3, (paper - ink) // 3)
    # Pack each thresholded row as a bitset for the sheared intersections.
    table = bytes(ord('1') if i <= threshold else ord('0') for i in range(256))
    rows = [int(row.translate(table), 2) for row in crop]
    first = next((i for i, row in enumerate(rows) if row), h)
    last = next((i for i, row in enumerate(reversed(rows)) if row), h)
    rows = rows[first:h - last]
    h = len(rows)
    area = sum(row.bit_count() for row in rows)
    if h < 9 or area < 24 or area * 10 > 8 * w * h:
        return _result(unknown, 'insufficient_ink')

    # Multiscale evidence: short paths fit x-height strokes, longer ones
    # reward persistent stems rather than local coincidences in curves.
    short = max(2, h // 13)
    long = max(short + 1, h // 9)
    scores = {s: _paths(rows, short, s) + _paths(rows, long, s) for s in _SLOPES}
    best = max(scores, key=lambda s: (scores[s], -abs(s)))
    peak = scores[best]
    if peak < max(9, area // 14):
        return _result(unknown, 'weak_strokes')
    # Adjacent shears can quantize to identical paths. Look for a competing
    # direction rather than treating a neighboring grid point as a second peak.
    if any(score * 100 >= 90 * peak for s, score in scores.items()
           if abs(s - best) >= 25 or (abs(s) >= 10 and abs(best) >= 10 and s * best < 0)):
        return _result(unknown, 'ambiguous_slant')

    # After undoing the shear, require multiple separated bands of evidence;
    # a single stem or page rule is not a line of writing.
    support = _paths(rows, short, best, tracks=True)
    support |= support << 1  # Merge one-pixel gaps from rasterization.
    if (support & ~(support << 1)).bit_count() < 3:
        return _result(unknown, 'few_strokes')
    if abs(best) <= 5 and scores[0] * 100 >= 90 * peak:
        return _result('print', 'upright_strokes', best)
    if 10 <= abs(best) < _MAX_SLOPE and scores[0] * 100 <= 85 * peak:
        return _result('cursive_line', 'inclined_strokes', best)
    return _result(unknown, 'uncertain_slant', best)
