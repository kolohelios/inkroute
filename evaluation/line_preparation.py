"""Offline E42 line treatments. No OCR, page routing or reference input."""

import hashlib

from PIL import Image, ImageChops, ImageFilter, ImageOps

METHODS = ("original", "stretch", "local", "straight")
PADDING = 12
MAX_PIXELS = 4194304


def _percentile(image, percent):
    seen = 0
    for level, count in enumerate(image.histogram()):
        seen += count
        if seen * 100 >= image.width * image.height * percent:
            return level
    raise ValueError("empty image")


def _normalize(crop, local):
    # Estimate paper before adding white margins. Closing fills narrow dark
    # strokes; subtracting the ink from this surface retains gray edges.
    if local:
        paper = crop.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.MinFilter(15))
        depth = ImageChops.subtract(paper, crop)
    else:
        white = _percentile(crop, 90)
        depth = crop.point([max(0, white - value) for value in range(256)])
    # Cap gain on low contrast material; do not threshold to binary ink.
    scale = max(64, _percentile(depth, 98))
    return depth.point([max(0, 255 - value * 255 // scale) for value in range(256)])


def _straighten(image):
    # Look for a stronger concentration of dark strokes along a straight
    # baseline. Translate whole columns by integer pixels, never resample
    # or clip the line. A positive drift moves the right end downwards.
    w, h = image.size
    limit = min(h // 3, w // 20)
    if not limit:
        return image, 0
    columns = [image.crop((x, 0, x + 1, h)) for x in range(w)]
    weights = [[max(0, 223 - value) for value in col.tobytes()] for col in columns]

    def offsets(drift):
        return [(x * drift) // (w - 1) - min(0, drift) for x in range(w)]

    def energy(drift):
        rows = [0] * (h + abs(drift))
        for shift, col in zip(offsets(drift), weights):
            for y, value in enumerate(col, shift):
                rows[y] += value
        return sum(n * n for n in rows)

    baseline = energy(0)
    best, drift = baseline, 0
    for step in range(1, limit + 1):
        for candidate in (-step, step):
            score = energy(candidate)
            if score > best:
                best, drift = score, candidate
    if not drift or best * 10 < baseline * 11:
        return image, 0
    result = Image.new("L", (w, h + abs(drift)), 255)
    for x, (shift, col) in enumerate(zip(offsets(drift), columns)):
        result.paste(col, (x, shift))
    return result, drift


def prepare(crop, method):
    """Return a white-padded grayscale frame and endpoint drift in pixels."""
    if method not in METHODS or crop.mode != "L" or not min(crop.size):
        raise ValueError("expected a treatment and nonempty grayscale crop")
    # Only small preview lines are in scope; bound the column search too.
    if crop.width > 2048 or crop.height > 256:
        raise ValueError("expected a preview line")
    drift = 0
    if method != "original":
        crop = _normalize(crop, method != "stretch")
    if method == "straight":
        crop, drift = _straighten(crop)
    frame = ImageOps.expand(crop, PADDING, fill=255)
    if frame.width * frame.height > MAX_PIXELS:
        raise ValueError("oversized transformed frame")
    return frame, drift


def windows(gray, report):
    """Select automatic writing windows in report order for a public study.

    Not the production queue. Keep the original Vision evidence and verify
    the reconstructed baseline, including padding, before any treatment.
    """
    if (gray.mode != "L" or gray.size != (report["width"], report["height"])
            or gray.width * gray.height > MAX_PIXELS):
        raise ValueError("expected source grayscale page")
    masks = [i["bounds"] for i in report["items"] if i["role"] == "mask"]
    for item in report["items"]:
        if (item["role"] != "writing" or item["status"] != "candidate" or item["sensitivity"]
                or item.get("recovery", {}).get("reason") == "protected_context"):
            continue
        x, y, w, h = item["bounds"]
        if min(x, y) < 0 or min(w, h) < 1 or x + w > gray.width or y + h > gray.height:
            raise ValueError("invalid writing bounds")
        if any(x < u + a and u < x + w and y < v + b and v < y + h for u, v, a, b in masks):
            continue
        attempt, = item["attempts"]
        if (attempt["engine"] != "apple_vision" or attempt["status"] != "candidate"
                or sum(c.isalpha() for c in attempt["text"]) < 4
                or w < h or w + 24 > (h + 24) * 16):
            continue
        crop = gray.crop((x, y, x + w, y + h))
        original, _ = prepare(crop, "original")
        if hashlib.sha256(original.tobytes()).hexdigest() != attempt["frame_sha256"]:
            raise ValueError("primary frame changed")
        yield item["id"], crop
