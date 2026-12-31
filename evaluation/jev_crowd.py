"""Controlled crop-context stress test. No Jev calls on modified pages."""

from hashlib import sha256
import json
from pathlib import Path

from PIL import ImageOps

from consumer.host import unique
from evaluation.jev_crowd_pages import variants
from evaluation.jev_multi import frame, replay as baseline
from evaluation.jev_multi_pages import pages
from evaluation.jev_multi_scores import score
from evaluation.jev_refine import refine
from evaluation.metrics import edits, normalize


# Each non-tight arm has the same final dimensions for a given box. The number
# is how many of the 12 margin pixels come from the source rather than white.
MARGINS = {"tight": None, "white": 0, "two": 2, "source": 12}


def context(image, box, source):
    if source is None:
        return frame(image, box, 0)
    x, y, u, v = box
    if min(x, y, image.width - u, image.height - v) < 12:
        raise ValueError("insufficient page margin for paired test")
    crop = image.crop((x - source, y - source, u + source, v + source))
    padded = ImageOps.expand(crop, border=12 - source, fill=255)
    return frame(padded, (0, 0, *padded.size), 0)


def split_below(image, box):
    """Post-hoc probe: separate a short lower band across a clear horizontal gap."""
    left, top, right, bottom = box
    mask = image.crop(box).point([255 if value < 208 else 0 for value in range(256)])
    _, rows = mask.getprojection()
    last = None
    for i, ink in enumerate(rows):
        if not ink:
            continue
        if last is not None and i - last >= 4 and last + 1 >= 2 * mask.height / 3:
            lower = mask.crop((0, i, mask.width, mask.height)).getbbox()
            upper = mask.crop((0, 0, mask.width, last + 1)).getbbox()
            if 3 * (lower[2] - lower[0]) < mask.width and 2 * (upper[2] - upper[0]) >= mask.width:
                return left, top, right, top + last + 1
        last = i
    return box


def benchmark(recognize):
    rows = []
    for (key, original, targets), old in zip(pages(), baseline()["pages"], strict=True):
        if key != old["id"]:
            raise ValueError("changed baseline page order")
        if not targets:
            continue  # No crop to perturb on the two negative controls.
        for variant, image in variants(original, targets):
            refit = [refine(image, box) for box in old["boxes"]]
            for mode, boxes in (("fixed", old["refined_boxes"]), ("refit", refit),
                                ("split", [split_below(image, box) for box in refit])):
                for arm, source in MARGINS.items():
                    readings = [(box, recognize(context(image, box, source))) for box in boxes]
                    result = score(targets, readings)
                    reference = normalize(" ".join(t for _, t in targets))
                    predicted = normalize(" ".join(t or "" for _, t in readings))
                    # Neither literal marker occurs in the synthetic handwritten targets.
                    result.update(nines=predicted.count("9"), notes=predicted.count("note"),
                                  ordered_edits=edits(reference, predicted), ordered_units=len(reference),
                                  failed=sum(t is None for _, t in readings))
                    rows.append(dict(page=key, variant=variant, mode=mode, arm=arm, result=result))
    totals = {}
    for row in rows:
        group = totals.setdefault(row["variant"], {}).setdefault(row["mode"], {}).setdefault(row["arm"], {})
        for field, n in row["result"].items():
            if field != "pairs":
                group[field] = group.get(field, 0) + n
    return dict(protocol="synthetic-crop-context-v1", totals=totals, rows=rows)


def replay():
    path = Path(__file__).with_name("jev_crowd_observations.json")
    saved = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    readings = saved["vision_by_frame_sha256"]
    used = set()

    def recognize(data):
        digest = sha256(data).hexdigest()
        if digest not in readings:
            raise ValueError("unrecorded Vision frame")
        used.add(digest)
        return readings[digest]

    report = benchmark(recognize)
    if used != readings.keys():
        raise ValueError("unused Vision frames")
    return report


if __name__ == "__main__":
    print(json.dumps(replay()["totals"], indent=2))
