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
    return _compare(before, after, lines, reprovisioned, "historical-lines-v1",
                    "historical-lines-v2" if pilot else "historical-lines-v3")


def _compare(before, after, lines, reprovisioned, old_policy, new_policy):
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
    old = _dispatch(before, old_policy)
    new = _dispatch(after, new_policy)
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


def _visual(report):
    attempts = {}
    count = 0
    for item in report["items"]:
        for attempt in item.get("recovery", {}).get("attempts", []):
            count += 1
            if attempt["engine"] == "aps_trocr_18c_obb":
                continue
            if (attempt["engine"] != "apple_vision" or item["id"] in attempts
                    or attempt["status"] not in ("candidate", "unread", "failed")):
                raise ValueError("expected only visual recovery and APS")
            attempts[item["id"]] = attempt
    summary = report["recovery"]
    if count != summary["attempts"] or count > min(summary["attempt_limit"], 24):
        raise ValueError("inconsistent recovery budget")
    return attempts


def compare_recovery(before, after, lines, *, shared=False):
    """E40 or E43 (shared): separate displaced visual crops from APS comparisons.

    A label can straddle lines, so don't force an assignment. Count distinct
    page vocabulary appearing in only one version, including all successful
    primary and recovery readings. This says nothing about word location.
    """
    versions = (4, 5) if shared else (3, 4)
    if ([r["recovery"]["policy"] for r in (before, after)] !=
            [f"local-recovery-v{v}" for v in versions] or
            before["recovery"]["attempt_limit"] != after["recovery"]["attempt_limit"]):
        raise ValueError("unexpected recovery policies or limits")
    if shared:
        recovery = after["recovery"]
        header = recovery["historical"]
        share = header["line_share"]
        if (type(share) is not int or not 0 <= share <= min(
                recovery["attempt_limit"] // 2, header["comparison_limit"], 12)):
            raise ValueError("unexpected historical share")
        if before["budget"] != after["budget"] or any(
                sum(r["budget"]["batch_attempts"]) + r["recovery"]["attempts"] > 96
                for r in (before, after)):
            raise ValueError("unexpected page budget")
    scores = _compare(before, after, lines, False, "historical-lines-v3", "historical-lines-v3")
    old, new = map(_visual, (before, after))
    same = old.keys() & new.keys()
    scores["visual"] = Counter(before=len(old), after=len(new), retained=len(same),
                               changed=sum(old[k] != new[k] for k in same))
    for name, a, b in (("lost", old, new), ("gained", new, old)):
        for key in a.keys() - b.keys():
            scores["visual"][name + "_" + a[key]["status"]] += 1

    def vocabulary(report):
        return {word for item in report["items"] for section in (item, item.get("recovery", {}))
                for a in section.get("attempts", []) if a["status"] == "candidate"
                for word in _words(a["text"])}

    first, second = map(vocabulary, (before, after))
    truth = {word for line in lines for word in _words(line["text"])}
    scores["vocabulary"] = Counter(lost_reference=len((first - second) & truth),
                                   gained_reference=len((second - first) & truth),
                                   lost_other=len(first - second - truth),
                                   gained_other=len(second - first - truth))
    return scores
