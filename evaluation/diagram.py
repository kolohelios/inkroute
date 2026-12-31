"""Synthetic visual-link review. No labels or fixture expectations enter the detector."""

import argparse
from pathlib import Path
import subprocess

from evaluation.diagram_fixtures import fixtures
from evaluation.diagram_view import overlay
from evaluation.structure import _detect


def _check(ok):
    if not ok:
        raise ValueError("invalid diagram report")


def _validate(data, size):
    w, h = size
    _check(type(data) is dict and data.keys() == {
        "version", "review_required", "width", "height", "truncated", "nodes", "links", "unresolved"})
    _check(all(type(data[k]) is int and data[k] == v for k, v in
               (("version", 1), ("width", w), ("height", h))))
    _check(data["review_required"] is True and type(data["truncated"]) is bool)
    _check(all(type(data[k]) is list and len(data[k]) <= 128 for k in ("nodes", "links", "unresolved")))
    boxes = {}
    for node in data["nodes"]:
        _check(type(node) is dict and node.keys() == {"id", "bounds", "ink"})
        key, box = node["id"], node["bounds"]
        _check(type(key) is int and 1 <= key <= 128 and key not in boxes)
        _check(node["ink"] in ("marked", "uncertain", "no_mark_detected"))
        _check(type(box) is list and len(box) == 4 and all(type(v) is int for v in box))
        x, y, width, height = box
        _check(0 <= x < x + width <= w and 0 <= y < y + height <= h)
        boxes[key] = box
    # Reconstruct overlapping vertical levels, not by report ID or ink state.
    levels = []
    for key in sorted(boxes, key=lambda k: boxes[k][1]):
        _, y, _, height = boxes[key]
        if not levels or y >= bottom:
            levels.append([])
            bottom = y + height
        levels[-1].append(key)
        bottom = max(bottom, y + height)
    targets = {a: row for prev, row in zip(levels, levels[1:]) for a in prev}
    seen = set()
    for key in data["unresolved"]:
        _check(type(key) is int and key in targets and key not in seen)
        seen.add(key)
    for link in data["links"]:
        _check(type(link) is dict and link.keys() == {"upper", "lower", "path", "continuation"})
        _check(link["continuation"] in ("supported", "partial"))
        a, b, path = link["upper"], link["lower"], link["path"]
        _check(type(a) is int and type(b) is int and a not in seen and b in targets.get(a, ()))
        seen.add(a)
        _check(type(path) is list and 2 <= len(path) <= 97)
        last = boxes[a][1] + boxes[a][3] - 1
        for point in path:
            _check(type(point) is list and len(point) == 2 and all(type(v) is int for v in point))
            x, y = point
            _check(0 <= x < w and last < y < boxes[b][1])
            last = y
        _check(boxes[b][0] <= path[-1][0] < boxes[b][0] + boxes[b][2])
    _check(seen == targets.keys())
    return data


def invoke(detector, image):
    return _validate(_detect(detector, image, connections=True), image.size)


def score(report, centers, expected):
    # Match only unique, one-to-one center containment. No nearest-node rescue.
    pairs = []
    for node in report["nodes"]:
        x, y, w, h = node["bounds"]
        hits = [i for i, (a, b) in enumerate(centers) if x <= a < x + w and y <= b < y + h]
        if len(hits) == 1:
            pairs.append((node["id"], hits[0]))
    assigned = {k: v for k, v in pairs if sum(j == v for _, j in pairs) == 1}
    proposed = [(assigned.get(link["upper"]), assigned.get(link["lower"])) for link in report["links"]]
    hits = len(set(proposed) & set(expected))
    return dict(nodes=len(assigned), extra_nodes=len(report["nodes"]) - len(assigned),
                missed_nodes=len(centers) - len(assigned), links=hits, extra_links=len(proposed) - hits,
                missed_links=len(expected) - hits, unresolved=len(report["unresolved"]),
                partial=sum(link["continuation"] == "partial" for link in report["links"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--detector", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        args.output.mkdir()
        for key, image, centers, edges in fixtures():
            report = invoke(args.detector, image)
            with (args.output / f"{key}.png").open("xb") as f:
                overlay(image, report).save(f, format="PNG")
            print(key, score(report, centers, edges), "truncated", report["truncated"])
    except (OSError, ValueError, subprocess.SubprocessError):
        parser.exit(1, "Diagram demo failed; check the detector and new output directory.\n")


if __name__ == "__main__":
    main()
