"""Offline whole-page comparison for E45. No image or provider access."""

from collections import Counter

from evaluation.bentham_priority import _words
from evaluation.preparation_scores import _align, score


def _checked(value):
    if value is not None and not isinstance(value, str):
        raise ValueError("expected a string or explicit failure")
    return value or ""


def page(report, reference, reading):
    """Compare one independent page string to primary Vision bands, not lines.

    Null failures count as deletions. Never concatenate supplemental windows,
    omission notices, labels or second opinions into the independent draft.
    """
    if not isinstance(reference, str) or not _words(reference):
        raise ValueError("missing page reference")
    bands = [item for item in report["items"] if item["role"] == "band"]
    if not bands:
        raise ValueError("no page bands")
    parts = []
    for item in bands:
        attempts = item["attempts"]
        if not attempts:
            parts.append("")
            continue
        primary, = attempts
        if primary["engine"] != "apple_vision":
            raise ValueError("expected independent Vision bands")
        parts.append(_checked(primary["text"]))
    vision = " ".join(parts)
    text = _checked(reading)
    # Keep quadratic alignment confined to the public preview experiment.
    truth, old, new = map(_words, (reference, vision, text))
    if max(map(len, (truth, old, new))) > 2048:
        raise ValueError("page exceeds scoring limit")
    before, first = _align(truth, old)
    after, second = _align(truth, new)
    digits = {i for i, word in enumerate(truth) if any(c.isdigit() for c in word)}
    extra = Counter(new) - (Counter(truth) | Counter(old))
    return Counter(pages=1, words=len(truth), before_edits=before, after_edits=after,
                   before_correct=len(first), after_correct=len(second),
                   gained=len(second - first), lost=len(first - second),
                   numbers=len(digits), before_numbers=len(first & digits),
                   after_numbers=len(second & digits), numbers_gained=len((second - first) & digits),
                   numbers_lost=len((first - second) & digits), extra=sum(extra.values()),
                   better=int(after < before), worse=int(after > before),
                   before_exact=int(vision == reference), after_exact=int(reading == reference),
                   empty=int(reading is not None and not text.strip()), after_failed=int(reading is None))


def paired_lines(lines, isolated, contextual):
    """Diagnose how changing context affects the same ordered reference lines.

    Inputs are ordered (item ID, string or None) pairs. Unmatched reference
    envelopes have None for the reference, never a guessed transcript.
    """
    result = Counter()
    seen = set()
    for (key, ref), (i, first), (j, second) in zip(lines, isolated, contextual, strict=True):
        if key in seen or key != i or key != j:
            raise ValueError("changed or duplicate item")
        seen.add(key)
        _checked(first)
        _checked(second)
        if ref is None:
            result["unmatched"] += 1
            continue
        counts = score(ref, first, second)
        result.update(counts)
        result.update(matched=1, better=int(counts["after_edits"] < counts["before_edits"]),
                      worse=int(counts["after_edits"] > counts["before_edits"]))
    return result
