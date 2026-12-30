"""Count-only scoring of paired OCR attempts on complete-page drafts."""

from evaluation.metrics import normalize
from evaluation.page_scores import localized_alignment, score_page, summarize


_ENGINES = ("apple_vision", "revcity")
_PAIR_KEYS = ("agreement", "disagreement", "single_text", "neither", "revcity_not_dispatched",
              "both_exact", "vision_only_exact", "revcity_only_exact", "neither_exact")


def score_comparison(reference, report):
    """Score each engine independently, then count line readings and target exactness.

    Takes a validated comparison report. All emitted lines count toward reading
    agreement, but only localized one-to-one matches can be exact on a target.
    """
    if report is None:
        raise ValueError("comparison draft was refused")

    projected = {engine: [] for engine in _ENGINES}
    for line in report["lines"]:
        for attempt in line["attempts"]:
            projected[attempt["engine"]].append(
                dict(line, text=attempt["text"], status=attempt["status"]))
    scores = {engine: score_page(reference, dict(report, lines=lines))
              for engine, lines in projected.items()}

    pairs = dict.fromkeys(_PAIR_KEYS, 0)
    readings = {}
    for line, vision, revcity in zip(report["lines"], projected["apple_vision"],
                                     projected["revcity"], strict=True):
        a, b = (normalize(row["text"] or "") for row in (vision, revcity))
        readings[tuple(line["pixel_bounds"])] = a, b
        attempt = line["attempts"][1]
        if attempt["status"] == "unavailable" and attempt["runtime_sha256"] is None:
            pairs["revcity_not_dispatched"] += 1
        if a and b:
            pairs["agreement" if a == b else "disagreement"] += 1
        else:
            pairs["single_text" if a or b else "neither"] += 1

    detected = report["detected"]
    _, matches = localized_alignment(reference, detected)
    for slot, match in zip(reference, matches, strict=True):
        a, b = readings.get(tuple(detected[match]), ("", "")) if match is not None else ("", "")
        want = normalize(slot["text"])
        if a and a == want:
            key = "both_exact" if b == want else "vision_only_exact"
        else:
            key = "revcity_only_exact" if b and b == want else "neither_exact"
        pairs[key] += 1
    return dict(scores, pairs=pairs)


def summarize_comparisons(iterable_of_scores):
    """Sum comparison counts, including empty input or already summarized groups."""
    scores = list(iterable_of_scores)
    totals = {engine: summarize(score[engine] for score in scores) for engine in _ENGINES}
    return dict(totals, pairs={key: sum(score["pairs"][key] for score in scores) for key in _PAIR_KEYS})
