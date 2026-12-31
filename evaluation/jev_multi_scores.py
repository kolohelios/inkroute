"""Score a small set of JEV proposals by geometry, then by OCR text."""

from itertools import combinations
from math import fsum

from evaluation.jev_pages import score_box
from evaluation.metrics import edits, normalize


def score(targets, predictions):
    """Match up to three xyxy boxes per side, then count normalized text errors."""
    eligible = []
    for i, (target_box, _) in enumerate(targets):
        for j, (proposal_box, _) in enumerate(predictions):
            iou = score_box(proposal_box, target_box)
            if iou >= 0.5:
                eligible.append((i, j, iou))

    # Combinations preserve target/proposal index order and include no matches.
    assignments = (
        pairs
        for n in range(min(len(targets), len(predictions)) + 1)
        for pairs in combinations(eligible, n)
        if len({i for i, _, _ in pairs}) == len({j for _, j, _ in pairs}) == n
    )
    pairs = min(assignments, key=lambda p: (-len(p), -fsum(iou for _, _, iou in p), p))
    matched = {i: j for i, j, _ in pairs}
    used = set(matched.values())

    exact = units = char_edits = 0
    for i, (_, reference) in enumerate(targets):
        reference = normalize(reference)
        units += len(reference)
        text = predictions[matched[i]][1] if i in matched else None
        if text is None:
            char_edits += len(reference)
        else:
            text = normalize(text)
            exact += reference == text
            char_edits += edits(reference, text)
    char_edits += sum(len(normalize(text)) for j, (_, text) in enumerate(predictions)
                      if j not in used and text is not None)

    return dict(targets=len(targets), proposals=len(predictions), matches=len(pairs),
                missed=len(targets) - len(pairs), extra=len(predictions) - len(pairs),
                exact=exact, units=units, char_edits=char_edits,
                pairs=[list(pair) for pair in pairs])
