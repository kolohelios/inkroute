"""Compare ordinary and automatically deskewed drafts of the same tilted notes."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform

from PIL import __version__ as pillow_version

from consumer.document import _worker_digest
from evaluation.page_runner import BASELINE, invoke
from evaluation.page_scores import score_page, summarize
from evaluation.pages import layout_only
from evaluation.skew_fixtures import ANGLES, projected_reference, skew_pages


def benchmark(binary, vision=None):
    native = vision is not None
    launcher = sha256(binary.read_bytes()).hexdigest()
    worker = _worker_digest(vision) if native else None
    if native and worker is None:
        raise ValueError("invalid Vision worker")

    def publish(counts):
        return counts if native else layout_only(counts)

    results = []
    scores = {"ordinary": [], "deskew": []}
    for angle, (key, image, reference) in zip(ANGLES, skew_pages(native), strict=True):
        # Neither the angle nor any reference information enters the command.
        row = dict(fixture=key, degrees=angle, page_sha256=sha256(image.tobytes()).hexdigest())
        for name, group in scores.items():
            enabled = name == "deskew"
            if native and _worker_digest(vision) != worker:
                raise ValueError("changed worker")
            report, elapsed = invoke(binary, image, vision, deskew=enabled)
            if report["page_sha256"] != row["page_sha256"]:
                raise ValueError("mismatched source")
            draft = report["draft"] if enabled else report
            if any(a["worker_sha256"] != worker for line in draft["lines"] for a in line["attempts"]):
                raise ValueError("changed worker")
            targets = reference
            if enabled:
                row["transform"] = report["transform"]
                slope = report["transform"]["slope_per_mille"]
                # Measure the original target ink in the detector's frame, not
                # the envelope of a rotated rectangle containing blank corners.
                targets = projected_reference(native, angle, slope)
            counts = score_page(targets, draft)
            group.append(counts)
            row[name] = dict(elapsed_ms=elapsed, raster_sha256=draft["page_sha256"], counts=publish(counts))
        results.append(row)
    if native and _worker_digest(vision) != worker:
        raise ValueError("changed worker")
    if sha256(binary.read_bytes()).hexdigest() != launcher:
        raise ValueError("changed launcher")
    return dict(protocol="synthetic-skew-v1", split="development", pages=results,
                baselines=dict(ordinary=BASELINE, deskew="deskew-v1"),
                mode="vision" if native else "portable_layout_only", review_seconds=None,
                platform=platform.platform(), pillow=pillow_version,
                launcher_sha256=launcher, worker_sha256=worker,
                totals={name: publish(summarize(group)) for name, group in scores.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--vision", type=Path)
    args = parser.parse_args()
    try:
        result = benchmark(args.binary, args.vision)
    except (ValueError, OSError, RuntimeError):
        parser.exit(1, "skew benchmark failed\n")
    print(json.dumps(result, allow_nan=False, indent=2))
