"""Bounded transport to the packaged Rust deskew helper."""

import json

from consumer.host import invoke, unique
from consumer.permit import MAX_PIXELS


def correct(layout, pixels, width, height, check, timeout):
    # Preprocessing precedes the grant for the resulting analysis raster.
    raw = invoke([layout, str(width), str(height), "--deskew-v1"], pixels,
                 MAX_PIXELS + 128, timeout=timeout, check=check)
    header, lf, raster = raw.partition(b"\n")
    if not lf or len(header) > 128:
        raise ValueError("invalid deskew frame")
    meta = json.loads(header.decode("ascii"), object_pairs_hook=unique)
    if type(meta) is not dict or meta.keys() != {"slope", "reason"}:
        raise ValueError("invalid deskew metadata")
    slope, reason = meta["slope"], meta["reason"]
    if type(slope) is not int or abs(slope) > 120:
        raise ValueError("invalid deskew slope")
    if slope == 0:
        if raster or reason not in ("no_skew", "insufficient_evidence", "size_limit"):
            raise ValueError("invalid unchanged frame")
        return pixels, height, slope, reason
    extra = abs((slope * (width - 1) + 500) // 1000)
    rows = height + extra
    if (reason != "corrected" or abs(slope) <= 12 or extra <= 1 or rows > 10_000
            or len(raster) != rows * width or len(raster) > MAX_PIXELS):
        raise ValueError("invalid corrected frame")
    return raster, rows, slope, reason


def source_bounds(layout, boxes, width, height, slope, permit, timeout):
    if not slope or not boxes:
        return boxes
    request = dict(width=width, height=height, slope=slope, boxes=boxes)
    raw = invoke([layout, "--source-bounds-v1"], json.dumps(request).encode("ascii"),
                 32 * 1024, timeout=timeout, permit=permit)
    mapped = json.loads(raw.decode("ascii"))
    if type(mapped) is not list or len(mapped) != len(boxes):
        raise ValueError("invalid source box count")
    for box, (left, _, span, _) in zip(mapped, boxes):
        if type(box) is not list or len(box) != 4 or any(type(n) is not int for n in box):
            raise ValueError("invalid source box")
        x, y, w, h = box
        if not (left <= x < x + w <= left + span and 0 <= y < y + h <= height):
            raise ValueError("invalid source bounds")
    return mapped
