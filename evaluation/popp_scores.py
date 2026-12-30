"""Geometry-only scoring for overlapping POPP row boxes (at most 30 rows)."""

from fractions import Fraction


def _edges(box, detected):
    x, y, w, h = box
    for j, (u, v, s, t) in enumerate(detected):
        iw = min(x + w, u + s) - max(x, u)
        ih = min(y + h, v + t) - max(y, v)
        if iw > 0 and ih > 0:
            intersection = iw * ih
            union = w * h + s * t - intersection
            if 2 * intersection >= union:
                yield j, Fraction(intersection, union)


def _assignment(edges):
    """Augment one match at a time, maximizing total IoU at each cardinality.

    A move to an occupied proposal displaces its owner and subtracts that
    match's weight. An optimal matching has no positive alternating cycle,
    so at most len(edges) relaxation rounds find the best augmenting path.
    Strict improvements only: equal gains retain the first path encountered.
    """
    matched = {}
    while len(matched) < len(edges):
        owner = {j: i for i, j in matched.items()}
        gain = {i: 0 for i in range(len(edges)) if i not in matched}
        parent = {}
        best, end = None, None
        for _ in edges:
            changed = False
            for i, score in list(gain.items()):
                for j, weight in edges[i].items():
                    value = score + weight
                    if j not in owner:
                        if best is None or value > best:
                            best, end = value, j
                            parent[j] = i
                    else:
                        other = owner[j]
                        value -= edges[other][j]
                        if other not in gain or value > gain[other]:
                            gain[other] = value
                            parent[j] = i
                            changed = True
            if not changed:
                break
        if end is None:
            break
        while end is not None:
            i = parent[end]
            end, matched[i] = matched.get(i), end
    return matched


def score_rows(reference, detected):
    """Match integer xywh boxes without using expected order to repair predictions."""
    matched = _assignment([dict(_edges(box, detected)) for box in reference])
    order = [matched[i] for i in sorted(matched)]
    count = len(order)
    return dict(references=len(reference), proposals=len(detected), matches=count,
                unmatched_references=len(reference) - count, unmatched_proposals=len(detected) - count,
                inversions=sum(a > b for k, a in enumerate(order) for b in order[k + 1:]),
                order_pairs=count * (count - 1) // 2)
