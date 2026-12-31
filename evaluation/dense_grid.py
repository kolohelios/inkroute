"""Offline, count-only dense-grid pilot on verified POPP Generic training pages."""

import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from zipfile import BadZipFile

from PIL import Image

from consumer.document import _worker_digest
from evaluation.popp_data import cache_dir, training_pages
from evaluation.popp_scores import score_rows


_TIMEOUT = 30
_FIELDS = {"version", "width", "height", "drift", "lean", "horizontal", "vertical", "rows", "writing"}


def _require(condition):
    if not condition:
        raise ValueError("invalid detector reply")


def _object(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _validate(raw, size):
    width, height = size
    _require(len(raw) <= 64 * 1024)
    report = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    _require(type(report) is dict and report.keys() == _FIELDS)
    _require(all(type(report[key]) is int for key in ("version", "width", "height", "drift", "lean")))
    _require(report["version"] == 1 and (report["width"], report["height"]) == size)
    # Drift is the signed vertical offset across the page; horizontal y is at x=0.
    drift = report["drift"]
    _require(abs(drift) <= min(64, width // 20) and abs(report["lean"]) <= min(64, height // 20))
    horizontal, vertical = report["horizontal"], report["vertical"]
    for coords, limit in ((horizontal, height), (vertical, width)):
        _require(type(coords) is list and len(coords) <= 129)
        _require(all(type(v) is int and 0 <= v < limit for v in coords))
        _require(all(a < b for a, b in zip(coords, coords[1:])))
    if horizontal:
        _require(len(horizontal) >= 6 and len(vertical) >= 3 and 2 * (vertical[-1] - vertical[0]) >= width)
    else:
        _require(not vertical and not drift and not report["lean"])
    for field in ("rows", "writing"):
        rows = report[field]
        _require(type(rows) is list and len(rows) == max(0, len(horizontal) - 1))
        for row, a, b in zip(rows, horizontal, horizontal[1:]):
            _require(type(row) is list and len(row) == 4 and all(type(v) is int for v in row))
            if field == "writing":
                gap = b - a
                a, b = b - 3 * gap // 4, b + gap // 2
            top = max(0, a + min(0, drift))
            bottom = min(height, b + max(0, drift))
            _require(row == [vertical[0], top, vertical[-1] - vertical[0], bottom - top])
    return report


def invoke(detector, image):
    # Rebuild the image from pixels so no source metadata goes to the detector.
    gray = image.convert("L")
    with BytesIO() as png:
        Image.frombytes("L", gray.size, gray.tobytes()).save(png, format="PNG")
        result = subprocess.run([str(detector.resolve())], input=png.getvalue(),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env={}, timeout=_TIMEOUT, check=True)
    return _validate(result.stdout, gray.size)


def benchmark(detector, directory):
    launcher = _worker_digest(detector)
    if launcher is None:
        raise ValueError("invalid detector")
    pages, totals = [], {field: Counter() for field in ("rows", "writing")}
    for key, image, reference in training_pages(directory):
        report = invoke(detector, image)
        if _worker_digest(detector) != launcher:
            raise ValueError("changed detector")
        counts = {field: score_rows(reference, report[field]) for field in totals}
        for field in totals:
            totals[field].update(counts[field])
        pages.append(dict(page=key, page_sha256=sha256(image.tobytes()).hexdigest(),
                          horizontal_rules=len(report["horizontal"]), vertical_rules=len(report["vertical"]),
                          counts=counts))
    if len(pages) != 10 or totals["rows"]["references"] != 299:
        raise ValueError("incomplete pilot")
    return dict(protocol="popp-generic-train-dense-grid-v1", source="https://doi.org/10.5281/zenodo.6581158",
                attribution="Constum et al. (2022), POPP Datasets, CC BY 4.0; grayscale layout evaluation",
                launcher_sha256=launcher, pages=pages, totals=totals, unboxed_slots=1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--detector", type=Path, required=True, help="trusted Rust example binary")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(benchmark(args.detector, cache_dir()), indent=2))
    except (OSError, ValueError, RuntimeError, KeyError, BadZipFile, subprocess.SubprocessError):
        parser.exit(1, "Dense-grid pilot failed; check the verified POPP cache and detector.\n")


if __name__ == "__main__":
    main()
