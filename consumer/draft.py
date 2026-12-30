"""Opt-in, review-only draft for one upright synthetic page."""

from hashlib import sha256
import json
import subprocess

from consumer import document, host
from consumer.draft_permit import DraftPermit, _COMPARE_LINE_LIMIT
from consumer.permit import MAX_PIXELS, PADDING, _pixel_bounds


_LAYOUT_LIMIT = 128 * 1024
_INK_THRESHOLD = 208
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


def _rule_interiors(rules, size):
    interiors, previous = [], -1
    for span in rules:
        if type(span) is not list or len(span) != 2 or any(type(v) is not int for v in span):
            raise ValueError("invalid grid rule")
        start, end = span
        if not (previous < start < end <= size):
            raise ValueError("invalid grid rule geometry")
        if previous >= 0:
            interiors.append((previous, start))
        previous = end
    return interiors


def _validate_grid(grid, width, height, pixels):
    if type(grid) is not dict or grid.keys() != {"horizontal", "vertical"}:
        raise ValueError("invalid grid fields")
    horizontal, vertical = grid["horizontal"], grid["vertical"]
    if (type(horizontal) is not list or type(vertical) is not list
            or len(horizontal) < 3 or not 3 <= len(vertical) <= 17
            or (len(horizontal) - 1) * (len(vertical) - 1) > 512):
        raise ValueError("invalid grid dimensions")
    rows = _rule_interiors(horizontal, height)
    cols = _rule_interiors(vertical, width)
    top, bottom = horizontal[0][0], horizontal[-1][1]
    left, right = vertical[0][0], vertical[-1][1]
    if 2 * (right - left) < width:
        raise ValueError("grid too narrow")
    # Perpendicular strokes can project one pixel beyond the rule endpoints.
    # Require ink at every position along the remaining span of each rule.
    if (any(max(pixels[y * width + left + 1:y * width + right - 1]) >= _INK_THRESHOLD
            for start, end in horizontal for y in range(start, end))
            or any(max(pixels[(top + 1) * width + x:(bottom - 1) * width + x:width]) >= _INK_THRESHOLD
                   for start, end in vertical for x in range(start, end))):
        raise ValueError("grid rule does not span in ink")
    return rows, cols


def _containing_interval(intervals, start, end):
    return next((i for i, (lo, hi) in enumerate(intervals, 1) if lo <= start < end <= hi), 0)


def _parse_reply(data):
    if len(data) > _LAYOUT_LIMIT:
        raise ValueError("oversized layout reply")
    return json.loads(data.decode("utf-8"), object_pairs_hook=host.unique)


def _validate_layout(data, width, height, pixels):
    return _layout_fields(_parse_reply(data), width, height, pixels)


def _layout_fields(reply, width, height, pixels, permit=None):
    fields = {"status", "lines", "uncovered", "faint", "gutter", "grid"}
    if type(reply) is not dict or reply.keys() != fields:
        raise ValueError("invalid layout fields")
    status, detected, uncovered = reply["status"], reply["lines"], reply["uncovered"]
    gutter, grid = reply["gutter"], reply["grid"]
    if (type(status) is not str
            or status not in ("Scanned", "Unsplit", "LimitReached", "UnresolvedColumns", "UnresolvedGrid")
            or type(detected) is not list or type(uncovered) is not list):
        raise ValueError("invalid layout status or rectangles")
    # Incomplete or unresolved scans must discard all proposals.
    if (status != "Scanned" and (detected or gutter is not None or grid is not None)) or len(detected) > 512:
        raise ValueError("inconsistent layout result")
    if grid is not None:
        if gutter is not None:
            raise ValueError("grid and gutter cannot coexist")
        gap_limit = 4096
    elif gutter is None:
        gap_limit = 3 * len(detected) + 1
    else:
        if type(gutter) is not list or len(gutter) != 2 or any(type(v) is not int for v in gutter):
            raise ValueError("invalid gutter")
        left_end, right_start = gutter
        margin = (width + 5) // 6
        if (left_end < margin or width - right_start < margin
                or right_start - left_end < max(24, (width + 11) // 12)):
            raise ValueError("invalid gutter geometry")
        # At most 2N+1 row intervals, with at most three gaps in each.
        gap_limit = 3 * (2 * len(detected) + 1)
    if len(uncovered) > gap_limit:
        raise ValueError("too many uncovered rectangles")
    rectangles = detected + uncovered
    for box in rectangles:
        if type(box) is not list or len(box) != 4 or any(type(v) is not int for v in box):
            raise ValueError("invalid rectangle")
        x, y, w, h = box
        if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
            raise ValueError("rectangle outside page or empty")
    if grid is not None:
        rows, cols = _validate_grid(grid, width, height, pixels)
        top, bottom = grid["horizontal"][0][0], grid["horizontal"][-1][1]
    columns, cells = [], []
    prior_block, prior_bottom = (0, 1), 0
    header_count = 0
    for x, y, w, h in detected:
        if gutter is None or x + w <= left_end:
            column = 1
        elif x >= right_start:
            column = 2
        else:
            raise ValueError("line crosses gutter")
        # Use one order key for page columns, or above / row-major / below.
        block, cell = (0, column), None
        if grid is not None and y + h > top:
            if y >= bottom:
                block = (len(rows) + 1, 0)
            else:
                block = (_containing_interval(rows, y, y + h), _containing_interval(cols, x, x + w))
                if 0 in block:
                    raise ValueError("line crosses grid rules or is beside grid")
                cell = list(block)
        overlap = block == prior_block and y < prior_bottom
        if grid is not None and block == (0, 1) and (overlap or header_count):
            # Only the last band before a table can split into column headings.
            a, b, c, d = detected[len(columns) - 1]
            header_count = header_count + 1 if header_count else 2
            if (not overlap or (b, d) != (y, h) or x < a + c + 24
                    or _containing_interval(cols, a, a + c) != header_count - 1
                    or _containing_interval(cols, x, x + w) != header_count):
                raise ValueError("invalid grid headings")
            overlap = False
        if (block < prior_block or overlap or (w, h) == (width, height)):
            raise ValueError("invalid line order or geometry")
        columns.append(column)
        cells.append(cell)
        prior_block, prior_bottom = block, y + h
    if header_count and header_count != len(cols):
        raise ValueError("incomplete grid headings")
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
    if gutter is not None:
        _validate_columns(detected, faint, columns, gutter, width, height, pixels, permit)
    return status, detected, uncovered, faint, gutter, columns, grid, cells


def _band_ink(pixels, width, height, box, permit):
    # A faint proposal can contain an isolated dark pixel in the original.
    # Check support on the page, not the crop, matching the layout-only mask.
    x, y, w, h = box
    ink = None
    for row in range(y, y + h):
        if permit is not None and row % 32 == 0 and permit.revoked():
            raise PermissionError("draft revoked")
        for col in range(x, x + w):
            pixel = pixels[row * width + col]
            if pixel >= _INK_THRESHOLD or (ink and pixel >= 128):
                continue
            if any((r != row or c != col) and pixels[r * width + c] < _INK_THRESHOLD
                   for r in range(max(0, row - 2), min(height, row + 3))
                   for c in range(max(0, col - 2), min(width, col + 3))):
                if pixel < 128:
                    return "primary"
                ink = "faint"
    return ink


def _validate_columns(detected, faint, columns, gutter, width, height, pixels, permit):
    faint_boxes = {tuple(box) for box in faint}
    primary = ([], [])
    for box, column in zip(detected, columns, strict=True):
        kind = "faint" if tuple(box) in faint_boxes else "primary"
        if _band_ink(pixels, width, height, box, permit) != kind:
            raise ValueError("invalid column ink provenance")
        if kind == "primary":
            _, y, _, h = box
            primary[column - 1].append((y, y + h))
    if any(len(spans) < 2 for spans in primary):
        raise ValueError("too few primary lines in either column")
    top = max(spans[0][0] for spans in primary)
    bottom = min(spans[-1][1] for spans in primary)
    if top >= bottom:
        raise ValueError("primary column extents do not overlap")

    left_end, right_start = gutter
    minimum = (width + 5) // 6
    left_span = right_span = False
    for y in range(height):
        if permit is not None and y % 32 == 0 and permit.revoked():
            raise PermissionError("draft revoked")
        row = pixels[y * width:(y + 1) * width]
        if min(row[left_end:right_start]) < _INK_THRESHOLD:
            raise ValueError("gutter contains ink")
        left_span = left_span or min(row[:left_end - minimum + 1]) < _INK_THRESHOLD
        right_span = right_span or min(row[right_start + minimum - 1:]) < _INK_THRESHOLD
    if not (left_span and right_span):
        raise ValueError("insufficient ink span beside gutter")
    if (min(pixels[left_end - 1::width]) >= _INK_THRESHOLD
            or min(pixels[right_start::width]) >= _INK_THRESHOLD):
        raise ValueError("gutter must reach both ink edges")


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


def _validate_preparation(data, snapshot, permit):
    """Check the native proposal against the grant before deriving any OCR work."""
    reply = _parse_reply(data)
    fields = {"layout", "baseline", "reason", "regions", "classifications"}
    if type(reply) is not dict or reply.keys() != fields:
        raise ValueError("invalid preparation fields")
    baseline = ("compare-lines-v2" if snapshot.compare_lines else
                "script-slant-v2" if snapshot.classify_script else "print-grid-v6")
    if reply["baseline"] != baseline:
        raise ValueError("wrong draft mode")
    width, height = snapshot.width, snapshot.height
    layout = _layout_fields(reply["layout"], width, height, snapshot.pixels, permit)
    status, detected = layout[:2]
    # Independently enforce the dispatch limits, including for a blocked page.
    reason = {"Unsplit": "unsplit", "LimitReached": "layout_limit",
              "UnresolvedColumns": "unresolved_columns", "UnresolvedGrid": "unresolved_grid"}.get(status)
    if status == "Scanned":
        if not detected:
            reason = "no_lines"
        elif len(detected) > (_COMPARE_LINE_LIMIT if snapshot.compare_lines else 32):
            reason = "attempt_limit"
        elif any((w + 2 * PADDING) * (h + 2 * PADDING) > MAX_PIXELS for _, _, w, h in detected):
            reason = "crop_limit"
    regions, labels = reply["regions"], reply["classifications"]
    count = len(detected) if reason is None else 0
    if (reply["reason"] != reason or type(regions) is not list or len(regions) != count
            or type(labels) is not list or len(labels) != (count if snapshot.classify_script else 0)):
        raise ValueError("inconsistent preparation")
    if labels:
        from consumer.script import _valid_label

        if not all(map(_valid_label, labels)):
            raise ValueError("invalid script classification")
    # The derived permit checks typed fields, IDs, origins, routes and the exact
    # inward pixel round trip. Also reject alternate encodings of the same box.
    for region, box in zip(regions, detected):
        if type(region) is not dict or region.get("bbox") != _planner_bounds(box, width, height):
            raise ValueError("noncanonical draft region")
    return reply, layout


def draft_page(*, page, width, height, pixels, planner, layout, recognizer,
               vision=None, enabled=False, permit=None, classify_script=False,
               compare_lines=False, revcity=None, revcity_pin=None):
    """Return an unaccepted draft, or None when refused, invalid, or stale.

    Layout is unchanged; lines assume print unless classified or compared.
    Comparison keeps both attempts for review without choosing text. The caller
    must recheck source freshness and consent before publication.
    """
    if (enabled is not True or type(permit) is not DraftPermit
            or type(classify_script) is not bool or type(compare_lines) is not bool
            or (classify_script and compare_lines)
            or (not (classify_script or compare_lines)
                and (revcity is not None or revcity_pin is not None))):
        return None
    options = {}
    if classify_script or compare_lines:
        options.update(revcity=revcity, revcity_pin=revcity_pin)
        options["compare_lines" if compare_lines else "classify_script"] = True
    snapshot = permit._claim(page=page, width=width, height=height, pixels=pixels,
                             planner=planner, layout=layout, recognizer=recognizer,
                             vision=vision, **options)
    if snapshot is None or permit.revoked():
        return None
    page, width, height, pixels = snapshot.page, snapshot.width, snapshot.height, snapshot.pixels
    try:
        mode = "compare" if compare_lines else "script" if classify_script else "print"
        argv = [snapshot.layout, str(width), str(height), f"--prepare-{mode}-v1"]
        data = host.invoke(argv, pixels, _LAYOUT_LIMIT, permit=permit)
        if permit.revoked():
            return None
        prepared, geometry = _validate_preparation(data, snapshot, permit)
        status, detected, uncovered, faint, gutter, columns, grid, cells = geometry
    except (ImportError, OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        return None
    if permit.revoked():
        return None

    reason = prepared["reason"]
    result = dict(page=page, width=width, height=height, page_sha256=sha256(pixels).hexdigest(),
                  review_required=True, baseline=prepared["baseline"],
                  layout_status=status,
                  detected=detected, faint=faint, uncovered=uncovered, gutter=gutter, grid=grid,
                  reason=reason, lines=[])
    if reason is not None:
        return None if permit.revoked() else result

    regions, classifications = prepared["regions"], prepared["classifications"]
    workers = {} if snapshot.vision is None else {host.VISION: snapshot.vision}
    reviewed = dict(page=page, width=width, height=height, pixels=pixels, regions=regions,
                    planner=snapshot.planner, recognizer=snapshot.recognizer, workers=workers)
    if (classify_script or compare_lines) and snapshot.revcity is not None:
        workers[host.REVCITY] = snapshot.revcity
        reviewed["revcity_pin"] = snapshot.revcity_pin
    if permit.revoked():
        return None
    child = permit._derive(detected=detected, classifications=classifications, **reviewed)
    if child is None or permit.revoked():
        return None
    report = document.run_page(**reviewed, enabled=True, permit=child)
    if report is None or permit.revoked():
        return None

    for i, (box, column, cell, step) in enumerate(zip(detected, columns, cells, report["steps"],
                                                      strict=True)):
        attempts = step["attempts"]
        text, outcome = None, "comparison" if compare_lines else "manual"
        if not compare_lines and attempts:
            text, outcome = attempts[0]["text"], attempts[0]["status"]
        line = dict(step, id=step["region"]["id"], pixel_bounds=box, column=column,
                    cell=cell, detection="faint" if box in faint else "primary",
                    policy=report["policy"], text=text, status=outcome)
        if classify_script:
            line["classification"] = classifications[i]
        result["lines"].append(line)
    return None if permit.revoked() else result
