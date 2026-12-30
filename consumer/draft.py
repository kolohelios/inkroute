"""Opt-in, review-only baseline for one upright synthetic print page."""

from hashlib import sha256
import json
import subprocess

from consumer import document, host
from consumer.draft_permit import DraftPermit
from consumer.permit import MAX_PIXELS, PADDING, _pixel_bounds


_LAYOUT_LIMIT = 128 * 1024
_SCALE = 10_000


def _exact_cover(rectangles, width, height):
    # In-bounds, disjoint rectangles of this total area tile the page. Sweep
    # row edges, representing the occupied columns as bits, not page pixels.
    events, area = [], 0
    for x, y, w, h in rectangles:
        area += w * h
        events.extend(((y, True, x, w), (y + h, False, x, w)))
    if area != width * height:
        return False
    occupied = 0
    for _, start, x, w in sorted(events):  # Ends precede starts on the same row.
        span = ((1 << w) - 1) << x
        if start:
            if occupied & span:
                return False
            occupied |= span
        else:
            occupied &= ~span
    return True


def _validate_layout(data, width, height):
    if len(data) > _LAYOUT_LIMIT:
        raise ValueError("oversized layout reply")
    reply = json.loads(data.decode("utf-8"), object_pairs_hook=host.unique)
    if type(reply) is not dict or reply.keys() != {"status", "lines", "uncovered", "faint"}:
        raise ValueError("invalid layout fields")
    status, detected, uncovered = reply["status"], reply["lines"], reply["uncovered"]
    if (type(status) is not str or status not in ("Scanned", "Unsplit", "LimitReached")
            or type(detected) is not list or type(uncovered) is not list):
        raise ValueError("invalid layout status or rectangles")
    # The mixed-layout detector discards all proposals on an incomplete scan.
    if ((status != "Scanned" and detected) or len(detected) > 512
            or len(uncovered) > 3 * len(detected) + 1):
        raise ValueError("inconsistent layout result")
    rectangles = detected + uncovered
    for box in rectangles:
        if type(box) is not list or len(box) != 4 or any(type(v) is not int for v in box):
            raise ValueError("invalid rectangle")
        x, y, w, h = box
        if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
            raise ValueError("rectangle outside page or empty")
    prior_bottom = 0
    for x, y, w, h in detected:
        if y < prior_bottom or (w, h) == (width, height):
            raise ValueError("invalid single-column line geometry")
        prior_bottom = y + h
    if not _exact_cover(rectangles, width, height):
        raise ValueError("uncovered rectangles are not the exact complement")
    faint = reply["faint"]
    if type(faint) is not list or len(faint) > len(detected):
        raise ValueError("invalid faint lines")
    # Require a typed, ordered subsequence, not a second list of OCR work.
    remaining = iter(detected)
    for box in faint:
        if (type(box) is not list or len(box) != 4 or any(type(v) is not int for v in box)
                or box not in remaining):
            raise ValueError("unmatched faint line")
    return status, detected, uncovered, faint


def _planner_bounds(box, width, height):
    x, y, w, h = box
    # Round starts down and ends up in planner units; the consumer's inward
    # rounding must undo both exactly on dimensions no greater than _SCALE.
    left, top = x * _SCALE // width, y * _SCALE // height
    right = ((x + w) * _SCALE + width - 1) // width
    bottom = ((y + h) * _SCALE + height - 1) // height
    bbox = [left, top, right - left, bottom - top]
    if _pixel_bounds(bbox, width, height) != box:
        raise ValueError("line does not round-trip through planner units")
    return bbox


def draft_page(*, page, width, height, pixels, planner, layout, recognizer,
               vision=None, enabled=False, permit=None):
    """Return an unaccepted draft, or None when refused, invalid, or stale.

    Lines assume print; layout is not a script classifier. The caller owns
    source freshness and must recheck it and consent before publication.
    """
    if enabled is not True or type(permit) is not DraftPermit:
        return None
    snapshot = permit._claim(page=page, width=width, height=height, pixels=pixels,
                             planner=planner, layout=layout, recognizer=recognizer,
                             vision=vision)
    if snapshot is None or permit.revoked():
        return None
    page, width, height, pixels = snapshot.page, snapshot.width, snapshot.height, snapshot.pixels
    try:
        argv = [snapshot.layout, str(width), str(height), "--draft-print"]
        data = host.invoke(argv, pixels, _LAYOUT_LIMIT, permit=permit)
        status, detected, uncovered, faint = _validate_layout(data, width, height)
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        return None
    if permit.revoked():
        return None

    if status == "Unsplit":
        reason = "unsplit"
    elif status == "LimitReached":
        reason = "layout_limit"
    elif not detected:
        reason = "no_lines"
    elif len(detected) > 32:
        reason = "attempt_limit"
    elif any((w + 2 * PADDING) * (h + 2 * PADDING) > MAX_PIXELS for _, _, w, h in detected):
        reason = "crop_limit"
    else:
        reason = None

    result = dict(page=page, width=width, height=height, page_sha256=sha256(pixels).hexdigest(),
                  review_required=True, baseline="single-column-print-v2", layout_status=status,
                  detected=detected, faint=faint, uncovered=uncovered, reason=reason, lines=[])
    if reason is not None:
        return None if permit.revoked() else result

    try:
        regions = [dict(id=f"line-{i}", kind="print", origin="detected",
                        bbox=_planner_bounds(box, width, height))
                   for i, box in enumerate(detected, 1)]
    except ValueError:
        return None
    workers = {} if snapshot.vision is None else {host.VISION: snapshot.vision}
    reviewed = dict(page=page, width=width, height=height, pixels=pixels, regions=regions,
                    planner=snapshot.planner, recognizer=snapshot.recognizer, workers=workers)
    if permit.revoked():
        return None
    child = permit._derive(detected=detected, **reviewed)
    if child is None or permit.revoked():
        return None
    report = document.run_page(**reviewed, enabled=True, permit=child)
    if report is None or permit.revoked():
        return None

    for box, step in zip(detected, report["steps"], strict=True):
        attempts = step["attempts"]  # At most one, because only print/Vision is permitted.
        text, outcome = (attempts[0]["text"], attempts[0]["status"]) if attempts else (None, "manual")
        result["lines"].append(dict(step, id=step["region"]["id"], pixel_bounds=box,
                                    detection="faint" if box in faint else "primary",
                                    policy=report["policy"], text=text, status=outcome))
    return None if permit.revoked() else result
