"""E44: offline marginal contributions on previously dispatched APS crops.

No recognition or ranking. Reference positions are an oracle for availability,
not evidence that a reviewer can select or combine the right readings.
"""

from collections import Counter
from hashlib import sha256
from itertools import islice

from PIL import Image, ImageOps

from evaluation.bentham_priority import _box, _dispatch, _words
from evaluation.line_preparation import prepare
from evaluation.popp_scores import _assignment, _edges
from evaluation.preparation_scores import _align


def _selected(report, limit):
    attempts = _dispatch(report, "historical-lines-v3")
    order = report["recovery"]["historical"]["item_ids"]
    items = {i["id"]: i for i in report["items"]}
    if len(items) != len(report["items"]):
        raise ValueError("duplicate item")
    for key in islice(order, limit):
        item = items[key]
        primary, = item["attempts"]
        if (primary["engine"] != "apple_vision" or primary["status"] != "candidate"
                or item["sensitivity"] or attempts[key]["preparation"] != "primary-padded-v1"
                or item["bounds"] != attempts[key]["bounds"]):
            raise ValueError("expected original Vision and APS crops")
        yield key, primary, attempts[key]


def frames(gray, report, *, limit=None):
    """Yield (item ID, original, context) on the E44 public previews only."""
    if (gray.mode != "L" or gray.size != (report["width"], report["height"])
            or gray.width * gray.height > 4_194_304):
        raise ValueError("wrong grayscale source")
    if any(i["role"] == "mask" or i["sensitivity"] for i in report["items"]):
        raise ValueError("context study excludes protected pages")
    for key, primary, attempt in _selected(report, limit):
        x, y, w, h = attempt["bounds"]
        if (min(x, y) < 0 or not 0 < w <= 2048 or not 0 < h <= 256
                or x + w > gray.width or y + h > gray.height):
            raise ValueError("invalid preview crop")
        original, _ = prepare(gray.crop((x, y, x + w, y + h)), "original")
        if sha256(original.tobytes()).hexdigest() != primary["frame_sha256"]:
            raise ValueError("changed baseline pixels")
        # Center the very same crop, adding one crop height on each side.
        # Out-of-page pixels must be white, not Pillow's default black.
        context = Image.new("L", (w, 3 * h), 255)
        top, bottom = max(0, y - h), min(gray.height, y + 2 * h)
        context.paste(gray.crop((x, top, x + w, bottom)), (0, top - y + h))
        yield key, original, ImageOps.expand(context, 12, fill=255)


def compare(report, lines, readings, *, limit=None):
    """Compare ordered (item ID, text or None) pairs against both baselines.

    `names`, `places` and `dates` on a reference, if present, are manually annotated
    zero-based normalized word positions. Digit-bearing tokens are separate.
    Unmatched attempts and null failures must not disappear from the input.
    """
    candidates = [i for i in report["items"] if i["role"] in ("text", "writing")]
    boxes = [i["bounds"] for i in candidates]
    pairs = _assignment([dict(_edges(_box(line), boxes)) for line in lines])
    refs = {candidates[j]["id"]: lines[i] for i, j in pairs.items()}
    result = Counter()
    for (key, primary, aps), (other, text) in zip(_selected(report, limit), readings, strict=True):
        if key != other or not (text is None or isinstance(text, str)):
            raise ValueError("unexpected comparison result")
        result.update(attempts=1, failed=int(text is None), empty=int(text == ""))
        if key not in refs:
            result["unmatched"] += 1
            continue
        line = refs[key]
        truth = _words(line["text"])
        baseline = aps["text"] if aps["status"] == "candidate" else ""
        vision, old, new = map(_words, (primary["text"], baseline, text or ""))
        ve, v = _align(truth, vision)
        ae, a = _align(truth, old)
        ne, n = _align(truth, new)
        missing = set(range(len(truth))) - v - a
        gained, lost = n & missing, a - v - n
        extra = Counter(new) - (Counter(truth) | Counter(vision) | Counter(old))
        result.update(matched=1, words=len(truth), vision_edits=ve, aps_edits=ae,
                      aps_exact=int(baseline == line["text"]), edits=ne, correct=len(n),
                      exact=int(text == line["text"]),
                      better=int(ne < ae), worse=int(ne > ae), missing=len(missing),
                      gained=len(gained), lines_helped=int(bool(gained)),
                      lost_if_replaced=len(lost), extra=sum(extra.values()))
        groups = {"numbers": {i for i, t in enumerate(truth) if any(c.isdigit() for c in t)}}
        for field in ("names", "places", "dates"):
            if field in line:
                groups[field] = set(line[field])
        for field, positions in groups.items():
            if not positions <= set(range(len(truth))):
                raise ValueError("invalid reference positions")
            result[field] += len(positions)
            result[field + "_missing"] += len(positions & missing)
            result[field + "_gained"] += len(positions & gained)
    return result
