"""Offline proxy for checking band-line links, never for choosing a reading."""

from collections import Counter


def _lines(text):
    # As for Rust str::lines, only LF and CRLF split records.
    return {i: line for i, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1)
            if line.strip()}


def _grams(text):
    key = "".join(char for char in text.lower() if char.isalnum())
    return {key[i:i + 5] for i in range(len(key) - 4)}


def _locator(reference):
    grams = [_grams(line) for line in _lines(reference).values()]
    frequency = Counter(g for line in grams for g in line)
    unique = [{g for g in line if frequency[g] == 1} for line in grams]

    def locate(text):
        query = _grams(text)
        scores = [len(line & query) for line in unique]
        first, second = sorted([*scores, 0, 0], reverse=True)[:2]
        if first >= 4 and first - second >= 3:
            return scores.index(first)
        return None

    return locate


def _pairs(alignment, policy, local, cloud):
    if alignment["policy"] != policy or alignment["status"] != "ready":
        raise ValueError("expected complete alignment")
    rows = [((band["item_id"], row["local_line"]), row)
            for band in alignment["bands"] for row in band["lines"]]
    if [key for key, _ in rows] != list(local):
        raise ValueError("local coverage or order mismatch")
    matched = []
    for key, row in rows:
        n = row["cloud_line"]
        status = "unplaced"
        if n is not None:
            if type(n) is not int or n not in cloud or (matched and n <= matched[-1]):
                raise ValueError("invalid, repeated or crossing cloud line")
            matched.append(n)
            status = "same" if local[key] == cloud[n] else "different"
        if status != row["status"]:
            raise ValueError("line status mismatch")
    if alignment["unplaced_cloud_lines"] != [n for n in cloud if n not in matched]:
        raise ValueError("cloud coverage mismatch")
    return dict(rows)


def audit(items, reading, before, after, reference):
    """Audit two alignments of the same saved strings against page-local reference lines.

    Input: extraction items, cloud text, v1 and v2 alignment objects and a
    newline-separated reference. Agreement is textual overlap, not geometry.
    """
    local = {(item["id"], n): text for item in items
             if item["role"] == "band" and item["status"] == "candidate"
             for n, text in _lines(item["attempts"][0]["text"]).items()}
    cloud = _lines(reading)
    baseline = _pairs(before, "band-lines-v1", local, cloud)
    revised = _pairs(after, "band-lines-v2", local, cloud)
    locate = _locator(reference)
    result = {kind: Counter() for kind in ("word", "spelling")}
    for key, row in revised.items():
        kind = "word"
        if {k: v for k, v in row.items() if k != "source_item_id"} != baseline[key]:
            if (baseline[key]["cloud_line"] is not None or row["status"] != "different"
                    or row.get("basis") != "spelling" or after["spelling"] != "checked"):
                raise ValueError("displaced word pair or unexplained change")
            kind = "spelling"
        if row["cloud_line"] is None:
            continue
        a = locate(local[key])
        b = locate(cloud[row["cloud_line"]])
        outcome = "inconclusive" if None in (a, b) else "agree" if a == b else "conflict"
        result[kind][outcome] += 1
    return result
