"""Synthetic count-gated cursive localization. Offline planning and replay only."""

import argparse
from hashlib import sha256
import json
from math import ceil, floor
from pathlib import Path
from struct import pack

from consumer.host import invoke, unique
from evaluation.jev import CANONICAL, _answer, image_request, rectangle, validated_answers
from evaluation.jev_multi_pages import pages
from evaluation.jev_multi_scores import score
from evaluation.jev_pages import score_box
from evaluation.jev_refine import refine
from evaluation.metrics import edits, normalize

ARMS = ("tight", "expanded", "refined_tight", "refined", "reference", "reference_expanded")

ORDINALS = ("first", "second", "third")
COUNTS = {"none": 0, "one": 1, "two": 2, "three": 3}
QUESTIONS = {
    "count": dict(type="choice", instructions=(
        "How many distinct lines of handwritten cursive ink are visible in this document image? "
        "Count a signature or a margin note. Ignore typed text, empty rules and printed labels."),
        criteria={name: f"{n} handwritten cursive lines" for name, n in COUNTS.items()}),
    **{name: dict(type="box", instructions=(
        f"The tight rectangle around the entire {name} handwritten cursive line from the top "
        "of this document image, counting signatures and marginal notes. "
        "Exclude other lines, printed labels and rules.")) for name in ORDINALS},
}


def proposals(answers, size):
    """Gate ordinal boxes on a separate count. Do not replace duplicates or gaps."""
    choice = _answer(answers, "count", "choice").get("choice")
    count = COUNTS.get(choice) if isinstance(choice, str) else None
    boxes = []
    for name in ORDINALS[:count or 0]:
        rect = rectangle(answers, name)
        if rect:
            x, y, u, v = rect
            w, h = size
            boxes.append((floor(x * w), floor(y * h), ceil(u * w), ceil(v * h)))
    return count, boxes


def frame(image, box, margin):
    x, y, u, v = box
    crop = image.crop((max(0, x - margin), max(0, y - margin),
                       min(image.width, u + margin), min(image.height, v + margin)))
    return b"INK1" + pack(">II", *crop.size) + crop.tobytes()


def layout_control(evaluator, image, targets):
    """Any-line coverage only: Rust detects printed lines too, not just handwriting."""
    raw = invoke([Path(evaluator).absolute(), *map(str, image.size), "--prepare-print-v1"],
                 image.tobytes(), 131072)
    prepared = json.loads(raw, object_pairs_hook=unique)
    lines = [(x, y, x + w, y + h) for x, y, w, h in prepared["layout"]["lines"]]
    covered = sum(any(score_box(line, box) >= 0.5 for line in lines) for box, _ in targets)
    return dict(proposed=len(lines), covered=covered, reason=prepared["reason"])


def benchmark(predict, recognize, evaluator=None):
    rows = []
    for key, image, targets in pages():
        body = image_request(image, QUESTIONS)
        answers = validated_answers(predict(body), QUESTIONS)
        count, boxes = proposals(answers, image.size)
        row = dict(id=key, count=count, count_correct=count == len(targets), boxes=boxes,
                   raw_boxes=sum(rectangle(answers, name) is not None for name in ORDINALS))
        row["refined_boxes"] = [refine(image, box) for box in boxes]
        references = [b for b, _ in targets]
        for arm, candidates, margin in (("tight", boxes, 0), ("expanded", boxes, 12),
                                        ("refined_tight", row["refined_boxes"], 0),
                                        ("refined", row["refined_boxes"], 12),
                                        ("reference", references, 0),
                                        ("reference_expanded", references, 12)):
            # Attribute each reading to its proposed box, never the extra context.
            readings = [(box, recognize(frame(image, box, margin))) for box in candidates]
            row[arm] = score(targets, readings)
            # Geometry-independent diagnostic: preserve the predicted ordinal order.
            truth = normalize(" ".join(text for _, text in targets))
            text = normalize(" ".join(text or "" for _, text in readings))
            row[arm].update(ordered_units=len(truth), ordered_edits=edits(truth, text))
        if evaluator:
            row["layout"] = layout_control(evaluator, image, targets)
        rows.append(row)
    totals = dict(count_correct=sum(row["count_correct"] for row in rows))
    for arm in ARMS:
        totals[arm] = {k: sum(row[arm][k] for row in rows) for k in rows[0][arm] if k != "pairs"}
    return dict(protocol="synthetic-jev-ordinal-v1", pages=rows, totals=totals)


def replay(evaluator=None):
    path = Path(__file__).with_name("jev_multi_observations.json")
    saved = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    answers = saved["answers_by_request_sha256"]
    frames = saved["vision_by_frame_sha256"]
    used = set()

    def predict(body):
        key = sha256(body).hexdigest()
        if key not in answers:
            raise ValueError("unrecorded Jev request")
        return json.dumps(dict(model=CANONICAL, provider="TypeSafe", answers=answers.pop(key))).encode()

    def recognize(data):
        key = sha256(data).hexdigest()
        if key not in frames:
            raise ValueError("unrecorded Vision crop")
        used.add(key)
        return frames[key]

    report = benchmark(predict, recognize, evaluator)
    if answers or used != frames.keys():
        raise ValueError("unused observations")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluator", type=Path, help="also measure Rust any-line coverage")
    args = parser.parse_args()
    print(json.dumps(replay(args.evaluator), indent=2))
