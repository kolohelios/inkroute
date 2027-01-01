"""Score two completed Bentham runs. No images, model calls or routing.

Both reports must have the same primary evidence. Assign references once,
before considering which items either run sent to the historical reader.
"""

from collections import Counter
import re

from evaluation.metrics import edits, normalize
from evaluation.popp_scores import _assignment, _edges


def _words(text):
    return re.findall(r"[^\W_]+", normalize(text))


def _box(line):
    x, y = zip(*line["coords"])
    return min(x), min(y), max(x) - min(x) + 1, max(y) - min(y) + 1


def _dispatch(report, policy):
    header = report["recovery"]["historical"]
    if header["policy"] != policy or header["engine"] != "aps_trocr_18c_obb":
        raise ValueError("unexpected historical reader")
    readings = {}
    for item in report["items"]:
        for attempt in item.get("recovery", {}).get("attempts", []):
            if attempt["engine"] != header["engine"]:
                continue
            key = item["id"]
            if (key in readings or item["role"] not in ("writing", "text")
                    or not item["attempts"] or not item["attempts"][0]["text"]
                    or attempt["status"] not in ("candidate", "unread", "failed")
                    or attempt["frame_sha256"] != item["attempts"][0]["frame_sha256"]
                    or attempt["runtime_sha256"] != header["runtime_sha256"]):
                raise ValueError("inconsistent historical attempt")
            readings[key] = attempt
    if len(readings) != header["attempts"] or len(readings) > min(12, header["comparison_limit"]):
        raise ValueError("inconsistent historical budget")
    if policy == "historical-lines-v3" and sorted(header["item_ids"]) != sorted(readings):
        raise ValueError("inconsistent historical dispatch IDs")
    if policy == "historical-lines-v2":
        expected = [i["id"] for role in ("writing", "text") for i in report["items"]
                    if i["role"] == role and i["id"] in readings]
        if header["item_ids"] != expected:
            raise ValueError("inconsistent historical order")
    return readings


def _score(attempts, items, references):
    result = Counter(attempts=len(attempts))
    for key, attempt in attempts.items():
        result[attempt["status"]] += 1
        if key not in references:
            result["unmatched"] += 1
            continue
        reference = references[key]
        vision = items[key]["attempts"][0]["text"]
        raw = attempt["text"] if attempt["status"] == "candidate" else ""
        truth, primary, other = map(_words, (reference, vision, raw))
        expected, seen, proposed = map(Counter, (truth, primary, other))
        result.update(matched=1, words=len(truth), vision_edits=edits(truth, primary),
                      aps_edits=edits(truth, other), vision_exact=int(vision == reference),
                      aps_exact=int(attempt["status"] == "candidate" and raw == reference),
                      additional=sum(((proposed - seen) & (expected - seen)).values()),
                      missing=sum(((seen - proposed) & (expected - proposed)).values()),
                      extra=sum((proposed - (seen | expected)).values()))
    return result


def compare(before, after, lines, *, reprovisioned=False, pilot=False):
    """Return additive counts, retaining displaced crops and unmatched attempts."""
    def primary(report):
        return [{k: v for k, v in i.items() if k != "recovery"} for i in report["items"]]

    if (before["source_png_sha256"] != after["source_png_sha256"]
            or primary(before) != primary(after)):
        raise ValueError("primary evidence changed")
    first, second = (r["recovery"]["historical"] for r in (before, after))
    if first["comparison_limit"] != second["comparison_limit"]:
        raise ValueError("comparison cap changed")
    pin_changed = first["runtime_sha256"] != second["runtime_sha256"]
    if pin_changed and not reprovisioned:
        raise ValueError("historical runtime changed")
    items = {i["id"]: i for i in before["items"] if i["role"] in ("text", "writing")}
    keys = list(items)
    boxes = [item["bounds"] for item in items.values()]
    pairs = _assignment([dict(_edges(_box(line), boxes)) for line in lines])
    references = {keys[j]: lines[k]["text"] for k, j in pairs.items()}
    old = _dispatch(before, "historical-lines-v1")
    new = _dispatch(after, "historical-lines-v2" if pilot else "historical-lines-v3")
    same = old.keys() & new.keys()
    groups = {"before": old, "after": new,
              "displaced": {k: old[k] for k in old.keys() - same},
              "gained": {k: new[k] for k in new.keys() - same}}
    scores = {name: _score(group, items, references) for name, group in groups.items()}
    scores["coverage"] = Counter(references=len(lines), localized=len(pairs), retained=len(same),
                                 pin_changed=int(pin_changed),
                                 changed=sum((old[k]["status"], old[k]["text"]) !=
                                             (new[k]["status"], new[k]["text"]) for k in same))
    return scores
