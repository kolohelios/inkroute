"""Frozen deskew-v1 Python reference for evaluation only, never packaged."""

import re

_MAX_HEIGHT = 10_000
_MAX_PIXELS = 4_194_304
_MAX_SLOPE = 120
_MAX_COLUMNS = 128
_MAX_EDGES = 32_768
_INK_RUN = re.compile(rb"[\x00-\xcf]+")


def _q(slope, x):
    return (slope * x + 500) // 1000


def _estimate(pixels, width, height, check):
    # One vote per vertical run, at its bottom edge. This emphasizes baselines
    # rather than the area of thick glyphs, rules or dark blocks.
    columns = min(width, _MAX_COLUMNS)
    if columns < 24:
        return 0, "insufficient_evidence"
    samples = []
    edges = 0
    for i in range(columns):
        if i % 8 == 0:
            check()
        left, right = i * width // columns, (i + 1) * width // columns
        # Vary the offset within each stratum to avoid locking onto a
        # repeated stroke/gap spacing on wide pages.
        x = left + (right - left) * ((73 * i + 37) % 128) // 128
        rows = []
        for run in _INK_RUN.finditer(pixels[x::width]):
            if edges == _MAX_EDGES:
                return 0, "insufficient_evidence"
            rows.append(run.end() - 1)
            edges += 1
        if rows:
            samples.append((x, rows))
    if len(samples) < columns // 4 or edges < columns // 2:
        return 0, "insufficient_evidence"

    def profile(slope):
        end = _q(slope, width - 1)
        counts = [0] * (height + abs(end))
        base = max(0, end)
        for x, rows in samples:
            shift = base - _q(slope, x)
            for y in rows:
                counts[y + shift] += 1
        return counts

    scores = {}
    for slope in range(-_MAX_SLOPE, _MAX_SLOPE + 1):
        check()
        counts = profile(slope)
        # Include adjacent-row pairs, without allowing a one-row rounding
        # difference to look as good as exact alignment.
        previous = score = 0
        for count in counts:
            score += count * (count + previous)
            previous = count
        scores[slope] = score
    best = max(scores, key=lambda s: (scores[s], -abs(s), -s))

    end = _q(best, width - 1)
    tilted = abs(best) > 12 and abs(end) > 1
    if tilted:
        # Do not treat neighboring slopes as competing fits; also require
        # at least three pixels' difference over the page width.
        separation = max(12, (3000 + width - 2) // (width - 1))
        if (100 * scores[best] < 112 * scores[0]
                or any(100 * scores[best] < 104 * score for slope, score in scores.items()
                       if abs(slope - best) >= separation)):
            return 0, "insufficient_evidence"

    # Require several separated rows with substantial horizontal support.
    # For a tilted fit, reject peaks whose voters largely shared a source
    # row already: one strong tilted rule must not decide for upright text.
    counts = profile(best)
    peaks = {y: {} for y, n in enumerate(counts) if n >= max(5, columns // 9)}
    if tilted:
        for x, rows in samples:
            shift = max(0, end) - _q(best, x)
            for y in rows:
                votes = peaks.get(y + shift)
                if votes is not None:
                    votes[shift] = votes.get(shift, 0) + 1
    bands = []
    for y in sorted(peaks, key=counts.__getitem__, reverse=True):
        if tilted and 5 * max(peaks[y].values()) > 4 * counts[y]:
            continue
        if all(abs(y - other) >= 6 for other in bands):
            bands.append(y)
            if len(bands) == 3:
                return (best, "corrected") if tilted else (0, "no_skew")
    return 0, "insufficient_evidence"


def correct(pixels, width, height, check):
    """Return (pixels, height, slope per 1000 columns, reason); poll check()."""
    check()
    if height > _MAX_HEIGHT or width * height > _MAX_PIXELS:
        return pixels, height, 0, "size_limit"
    slope, reason = _estimate(pixels, width, height, check)
    check()
    if not slope:
        return pixels, height, slope, reason
    end = _q(slope, width - 1)
    output_height = height + abs(end)
    if output_height > _MAX_HEIGHT or width * output_height > _MAX_PIXELS:
        return pixels, height, 0, "size_limit"
    output = bytearray(b"\xff") * (width * output_height)
    base = max(0, end)
    for x in range(width):
        if x % 32 == 0:
            check()
        start = (base - _q(slope, x)) * width + x
        output[start:start + height * width:width] = pixels[x::width]
    check()
    return bytes(output), output_height, slope, reason


def source_bounds(box, width, height, slope):
    """Map a half-open [x, y, w, h] box to its tight original-pixel bounds."""
    x, y, w, h = box
    if not (0 <= x < x + w <= width and h > 0):
        raise ValueError("invalid box")
    base = max(0, _q(slope, width - 1))
    left, top, right, bottom = x + w, height, x, 0
    for col in range(x, x + w):
        source_y = y - (base - _q(slope, col))
        lo, hi = max(0, source_y), min(height, source_y + h)
        if lo < hi:
            left = min(left, col)
            right = col + 1
            top = min(top, lo)
            bottom = max(bottom, hi)
    if left >= right:
        raise ValueError("box has no contributing source pixels")
    return [left, top, right - left, bottom - top]
