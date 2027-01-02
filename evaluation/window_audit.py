"""Offline Bentham diagnostic. No reference data is available to the aligner."""

from collections import Counter
from copy import deepcopy

from evaluation.alignment_audit import _lines, _locator
from evaluation.bentham_priority import _box
from evaluation.popp_scores import _assignment, _edges


def audit(items, reading, before, after, references):
    """Check v2 pair preservation, then compare linked windows with line envelopes.

    Count even differences without a window or a usable reference. An IoU
    assignment is not proof that the reading actually belongs to the box.
    """
    if before["policy"] != "band-lines-v2" or before["status"] != "ready":
        raise ValueError("wrong alignment policy")
    stripped = deepcopy(after)
    if "source_policy" in stripped or "source_status" in stripped:
        if (stripped.pop("source_policy", None) != "local-window-v1"
                or stripped.pop("source_status", None) not in ("checked", "limit")):
            raise ValueError("invalid source policy")
    proposed = []
    counts = Counter()
    for band in stripped["bands"]:
        for row in band["lines"]:
            if row["status"] == "different":
                counts["differences"] += 1
            if "source_item_id" in row:
                if row["status"] != "different" or after.get("source_status") != "checked":
                    raise ValueError("unexpected source link")
                proposed.append((band["item_id"], row.pop("source_item_id"), row))
    if stripped != before:
        raise ValueError("line alignment changed")

    by_id = {item["id"]: item for item in items}
    candidates = [item for item in items if item["role"] in ("text", "writing")]
    boxes = [item["bounds"] for item in candidates]
    assigned = _assignment([dict(_edges(_box(line), boxes)) for line in references])
    geometry = {candidates[j]["id"]: i for i, j in assigned.items()}
    texts = [line["text"] for line in references]
    if any(len(_lines(t)) != 1 for t in texts):
        raise ValueError("expected one nonblank reference per envelope")
    locate = _locator("\n".join(texts))
    cloud = _lines(reading)
    seen = set()
    for band_id, item_id, row in proposed:
        source = by_id[item_id]
        band = by_id[band_id]
        x, y, w, h = source["bounds"]
        bx, by, bw, bh = band["bounds"]
        if (item_id in seen or source["role"] not in ("text", "writing")
                or source["status"] != "candidate" or band["role"] != "band"
                or x < bx or y < by or x + w > bx + bw or y + h > by + bh
                or 2 * h > bh or 3 * h > w):
            raise ValueError("invalid or reused source window")
        seen.add(item_id)
        counts["linked"] += 1
        counts[row.get("basis", "word")] += 1
        if item_id not in geometry:
            counts["unmatched"] += 1
            continue
        local = _lines(band["attempts"][0]["text"])[row["local_line"]]
        positions = (locate(local), locate(cloud[row["cloud_line"]]))
        if any(pos is not None and pos != geometry[item_id] for pos in positions):
            counts["conflict"] += 1
        elif None in positions:
            counts["inconclusive"] += 1
        else:
            counts["agree"] += 1
    counts["without_window"] = counts["differences"] - counts["linked"]
    return counts
