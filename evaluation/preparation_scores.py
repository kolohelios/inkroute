"""Ordered word accounting for offline paired Bentham readings."""

from collections import Counter

from evaluation.bentham_priority import _box, _words
from evaluation.popp_scores import _assignment, _edges


def _align(truth: list[str], reading: list[str]) -> tuple[int, set[int]]:
    """Minimize edits, then maximize matches; prefer diagonal, deletion, insertion."""
    n, m = len(truth), len(reading)
    diagonal, delete, insert = range(3)
    steps = [bytearray(m) for _ in truth]
    # Suffix scores let traceback apply the tie break from the start of the line.
    below = [(m - j, 0) for j in range(m + 1)]
    for i in range(n - 1, -1, -1):
        row = [(0, 0)] * m + [(n - i, 0)]
        for j in range(m - 1, -1, -1):
            same = truth[i] == reading[j]
            cost, matches = below[j + 1]
            cost, matches, steps[i][j] = min(
                (cost + (not same), matches - same, diagonal),
                (below[j][0] + 1, below[j][1], delete),
                (row[j + 1][0] + 1, row[j + 1][1], insert),
            )
            row[j] = cost, matches
        below = row

    exact = set()
    i = j = 0
    while i < n and j < m:
        step = steps[i][j]
        if step == diagonal and truth[i] == reading[j]:
            exact.add(i)
        i += step != insert
        j += step != delete
    return below[0][0], exact


def score(reference: str, before: str | None, after: str | None, *,
          vision: str | None = None) -> Counter:
    """Return additive counts; gains and losses compare matched reference positions."""
    truth = _words(reference)
    before_edits, first = _align(truth, _words(before) if before is not None else [])
    after_edits, second = _align(truth, _words(after) if after is not None else [])
    counts = Counter(
        words=len(truth),
        before_edits=before_edits,
        after_edits=after_edits,
        before_correct=len(first),
        after_correct=len(second),
        gained=len(second - first),
        lost=len(first - second),
        before_exact=int(before == reference),
        after_exact=int(after == reference),
        before_failed=int(before is None),
        after_failed=int(after is None),
    )
    if vision is not None:
        # An oracle for availability, not a proposed composite transcription.
        _, primary = _align(truth, _words(vision))
        counts.update(vision_correct=len(primary), before_available=len(first | primary),
                      after_available=len(second | primary),
                      newly_available=len(second - first - primary),
                      no_longer_available=len(first - second - primary))
    return counts


def paired(report, lines, selected, before, after):
    """Score a fixed list of writing IDs, with one result per ID per arm.

    Pass explicit None for inference failures. A missing, duplicated or
    reordered result is a broken comparison, not an abstention. Each arm
    supplies (item ID, literal reading or None) pairs in selection order.
    """
    candidates = [i for i in report["items"] if i["role"] in ("writing", "text")]
    ids = [i["id"] for i in candidates]
    selected = list(selected)
    writing = {i["id"]: i for i in candidates if i["role"] == "writing"}
    if (len(set(ids)) != len(ids) or len(selected) != len(set(selected))
            or not set(selected) <= writing.keys()):
        raise ValueError("invalid writing selection")
    bounds = [i["bounds"] for i in candidates]
    pairs = _assignment([dict(_edges(_box(line), bounds)) for line in lines])
    refs = {ids[j]: lines[k]["text"] for k, j in pairs.items()}
    result = Counter(selected=len(selected), localized=len(pairs), references=len(lines))
    for key, (a, first), (b, second) in zip(selected, before, after, strict=True):
        if a != key or b != key:
            raise ValueError("unexpected reading order")
        if any(value is not None and not isinstance(value, str) for value in (first, second)):
            raise ValueError("invalid reading")
        result["changed"] += first != second
        if key not in refs:
            result.update(unmatched=1, unmatched_before_failed=int(first is None),
                          unmatched_after_failed=int(second is None))
            continue
        primary, = writing[key]["attempts"]
        if primary["engine"] != "apple_vision" or not primary["text"]:
            raise ValueError("expected a Vision reading")
        counts = score(refs[key], first, second, vision=primary["text"])
        result.update(counts)
        result.update(matched=1, better=int(counts["after_edits"] < counts["before_edits"]),
                      worse=int(counts["after_edits"] > counts["before_edits"]))
    return result
