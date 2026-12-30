"""Count-only evaluation of ordered reference slots against an unreviewed draft."""

from collections import Counter

from evaluation.metrics import alignment, edits, normalize

_MAX_CHARS = 100_000
_MAX_EDIT_CELLS = 4_000_000
_ATTEMPT_LIMITS = {"attempt_limit", "crop_limit"}


def _text_counts():
    return {unit: dict(edits=0, units=0) for unit in ("char", "word")}


def _counts():
    return dict(
        pages=0, **_text_counts(),
        geometry=dict(references=0, proposals=0, missed=0, split=0, merged=0, spurious=0,
                      matches=0, weak_overlap=0,
                      inversions=0, order_pairs=0),
        fields={field: dict(exact=0, total=0) for field in ("name", "date")},
        styles={style: dict(total=0, matches=0, missing_text=0, **_text_counts())
                for style in ("script", "print")},
        cell_localization_proxy=dict(localized=0, total=0),
        cell_structure=dict(total=0, correct=0, exact_text=0, spurious=0),
        missing_text=0, unresolved_text=0, emitted_without_text=0,
        layout_failures=0, attempt_blocked_pages=0, attempt_failures=0,
        layout_statuses={}, reasons={}, statuses={},
    )


def _compare(counts, truth, actual):
    for unit, a, b in (("char", truth, actual), ("word", truth.split(), actual.split())):
        counts[unit]["units"] += len(a)
        counts[unit]["edits"] += edits(a, b) if a and b else len(a) + len(b)


def _localized(a, b):
    # One-to-one contact alone could be a single pixel. Require IoU >= 1/2.
    x, y, w, h = a
    u, v, s, t = b
    intersection = (min(x + w, u + s) - max(x, u)) * (min(y + h, v + t) - max(y, v))
    return 3 * intersection >= w * h + s * t


def localized_alignment(reference, detected):
    """Return geometry counts and target-to-proposal matches after the IoU gate."""
    geometry = alignment([slot["box"] for slot in reference], detected)
    matches = geometry.pop("matches")
    for i, match in enumerate(matches):
        if match is not None and not _localized(reference[i]["box"], detected[match]):
            matches[i] = None
            geometry["weak_overlap"] = geometry.get("weak_overlap", 0) + 1
    return geometry, matches


def score_page(reference, report):
    """Score all emitted text in output order, regardless of geometry or status.

    Field exactness and style diagnostics use normalized text from one-to-one
    matches only. Missing text counts refs without attributable nonblank text;
    unresolved text is the subset without a one-to-one geometry match. The cell
    proxy counts localized cell slots regardless of row, column, or order.
    Cell structure requires localization and the right cell tag on the matched
    line. Reading order is scored independently, not by absolute line index.
    Raise ValueError rather than truncate a page exceeding the edit budget.
    """
    if not reference:
        raise ValueError("page reference must be nonempty")
    lines = report["lines"]
    expected = [normalize(slot["text"]) for slot in reference]
    emitted = [normalize(line["text"] or "") for line in lines]
    truth, actual = (" ".join(filter(None, texts)) for texts in (expected, emitted))
    if max(len(truth), len(actual)) > _MAX_CHARS or len(truth) * len(actual) > _MAX_EDIT_CELLS:
        raise ValueError("normalized page exceeds edit budget")

    result = _counts()
    _compare(result, truth, actual)
    result["pages"] = 1
    detected = report.get("detected", [])
    geometry, matches = localized_alignment(reference, detected)
    order = [m for m in matches if m is not None]
    result["unresolved_text"] = matches.count(None)
    result["geometry"].update(geometry)
    result["geometry"].update(references=len(reference), proposals=len(detected), matches=len(order),
                              order_pairs=len(order) * (len(order) - 1) // 2,
                              inversions=sum(a > b for i, a in enumerate(order) for b in order[i + 1:]))
    # Limits may retain detections without emitting any corresponding lines.
    by_box = {tuple(line["pixel_bounds"]): text for line, text in zip(lines, emitted)}
    structure = result["cell_structure"]
    for slot, want, match in zip(reference, expected, matches, strict=True):
        found = match is not None
        got = by_box.get(tuple(detected[match]), "") if found else ""
        result["missing_text"] += not got
        style = result["styles"][slot["style"]]
        style["total"] += 1
        style["matches"] += found
        style["missing_text"] += not got
        _compare(style, want, got)
        if slot["field"] in result["fields"]:
            field = result["fields"][slot["field"]]
            field["total"] += 1
            field["exact"] += bool(got) and got == want
        if slot["cell"] is not None:
            proxy = result["cell_localization_proxy"]
            proxy["total"] += 1
            proxy["localized"] += found
            structure["total"] += 1
            if (found and match < len(lines) and lines[match]["pixel_bounds"] == detected[match]
                    and lines[match]["cell"] == slot["cell"]):
                structure["correct"] += 1
                structure["exact_text"] += bool(got) and got == want
    structure["spurious"] = sum(line["cell"] is not None for line in lines) - structure["correct"]

    statuses = Counter(line["status"] for line in lines)
    reason = report["reason"]
    result.update(
        emitted_without_text=emitted.count(""), statuses=dict(statuses),
        layout_statuses={report["layout_status"]: 1}, reasons={reason: 1} if reason else {},
        layout_failures=int(reason is not None and reason not in _ATTEMPT_LIMITS),
        attempt_blocked_pages=int(reason in _ATTEMPT_LIMITS),
        attempt_failures=sum(n for status, n in statuses.items()
                             if status not in {"manual", "text", "no_text"}),
    )
    return result


def summarize(scores):
    """Sum page counts in the same schema, including for an empty list."""
    def add(target, source):
        for key, value in source.items():
            if isinstance(value, dict):
                add(target[key], value)
            else:
                target[key] = target.get(key, 0) + value

    total = _counts()
    for score in scores:
        add(total, score)
    return total
