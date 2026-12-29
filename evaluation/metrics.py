"""Pure scoring for synthetic, disjoint field lines. No engine dependencies."""

from collections import Counter
import unicodedata


def partitions(groups):
    result = {"development": [], "held_out": []}
    for group in groups:
        result[group["split"]].append(group)
    if not all(result.values()):
        raise ValueError("both splits are required")
    for key in ("hand", "volume"):
        dev, held = ({group[key] for group in split} for split in result.values())
        if dev & held:
            raise ValueError(f"{key} crosses splits")
    return result


def overlap(a, b):
    x, y, w, h = a
    u, v, s, t = b
    return x < u + s and u < x + w and y < v + t and v < y + h


def alignment(reference, proposed):
    """Use positive-area intersections with the fixture's disjoint line slots."""
    hits = [[j for j, box in enumerate(proposed) if overlap(slot, box)] for slot in reference]
    counts = Counter(j for row in hits for j in row)
    matches = [row[0] if len(row) == 1 and counts[row[0]] == 1 else None for row in hits]
    order = [j for j in matches if j is not None]
    return {
        "matches": matches,
        "missed": hits.count([]),
        "split": sum(len(row) > 1 for row in hits),
        "merged": sum(n > 1 for n in counts.values()),
        "spurious": len(proposed) - len(counts),
        "order_pairs": len(order) * (len(order) - 1) // 2,
        "inversions": sum(a > b for i, a in enumerate(order) for b in order[i + 1:]),
    }


def replay(attempts, plans, match):
    """Use the chosen execution, never an oracle picking the lower edit count."""
    outcomes = dict(attempts)
    for key, engine in plans.items():
        outcomes[key] = attempts[engine]
    outcomes["layout_gated"] = (outcomes["automatic"] if match is not None else
                                 {"status": "unmatched", "text": ""})
    return outcomes


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def edits(a, b):
    row = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        previous, row = row, [i]
        for j, right in enumerate(b, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (left != right)))
    return row[-1]


def score(rows, strategy):
    """Micro-average by reference units, never by successful attempts."""
    pairs = [(row["truth"], row["outcomes"][strategy]["text"]) for row in rows]
    result = {}
    for mode, transform in (("raw", str), ("normalized", normalize)):
        texts = [(transform(a), transform(b)) for a, b in pairs]
        for unit, tokenize in (("char", str), ("word", str.split)):
            total = sum(len(tokenize(a)) for a, _ in texts)
            errors = sum(edits(tokenize(a), tokenize(b)) for a, b in texts)
            result[f"{mode}_{unit}"] = {
                "edits": errors, "units": total, "rate": errors / total if total else None,
            }
        for field in ("name", "date"):
            exact = [a == b for row, (a, b) in zip(rows, texts) if row["field"] == field]
            result[f"{mode}_{field}"] = {"exact": sum(exact), "total": len(exact)}
    result["missing_text"] = sum(not b for _, b in pairs)
    attempts = [row["outcomes"][strategy] for row in rows]
    result["statuses"] = dict(Counter(a["status"] for a in attempts))
    measured = [a for a in attempts if a["status"] != "unmatched"]
    result["total_worker_ms"] = sum(a["elapsed_ms"] for a in measured)
    peaks = [a["peak_rss_bytes"] for a in measured]
    result["peak_rss_bytes"] = max(peaks) if peaks and None not in peaks else None
    return result
