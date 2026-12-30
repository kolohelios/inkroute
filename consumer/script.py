"""Bounded transport for the private Rust line classifier."""

import json
import struct
import subprocess

from consumer import host
from consumer.permit import MAX_PIXELS


_ABSTENTIONS = ("unsupported_size", "too_small", "insufficient_ink", "weak_strokes",
                "ambiguous_slant", "few_strokes")


def _valid_label(label):
    if type(label) is not dict or label.keys() != {"kind", "reason", "slant"}:
        return False
    kind, reason, slant = label["kind"], label["reason"], label["slant"]
    if slant is None:
        return kind == "unknown" and reason in _ABSTENTIONS
    if type(slant) is not int or abs(slant) > 125 or slant % 5:
        return False
    return ((kind == "print" and reason == "upright_strokes" and abs(slant) <= 5)
            or (kind == "cursive_line" and reason == "inclined_strokes" and 10 <= abs(slant) < 125)
            or (kind == "unknown" and reason == "uncertain_slant"))


def classify(pixels, width, boxes, *, layout, permit):
    """Send only unpadded crop frames, in validated proposal order."""
    if not 1 <= len(boxes) <= 32:
        raise ValueError("invalid classification count")
    frames = bytearray()
    remaining = MAX_PIXELS
    for x, y, w, h in boxes:
        if not (0 <= x < x + w <= width and 0 <= y < y + h <= len(pixels) // width
                and w * h <= remaining):
            raise ValueError("invalid classification box")
        remaining -= w * h
        frames.extend(struct.pack(">II", w, h))
        for row in range(y, y + h):
            start = row * width + x
            frames.extend(pixels[start:start + w])
    try:
        raw = host.invoke([layout, "--script-slant-v2"], frames, 4096, permit=permit)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("classification failed") from error
    try:
        labels = json.loads(raw.decode("ascii"), object_pairs_hook=host.unique)
    except RecursionError as error:
        raise ValueError("invalid classification") from error
    if type(labels) is not list or len(labels) != len(boxes) or not all(map(_valid_label, labels)):
        raise ValueError("invalid classification")
    return labels
