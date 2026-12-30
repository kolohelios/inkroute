"""Offline, count-only page layout pilot on POPP Generic training pages."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
from zipfile import BadZipFile

from consumer.document import _worker_digest
from evaluation.page_runner import BASELINE, invoke
from evaluation.popp_data import cache_dir, fetch, training_pages
from evaluation.popp_scores import score_rows


def benchmark(binary, directory):
    launcher = _worker_digest(binary)
    if launcher is None:
        raise ValueError("invalid draft package")
    pages, totals, reasons = [], Counter(), Counter()
    for key, image, rows in training_pages(directory):
        report, _ = invoke(binary, image, None, public_layout=True)
        if _worker_digest(binary) != launcher:
            raise ValueError("changed draft package")
        # Count actual detections even for blocked drafts, never OCR results.
        counts = score_rows(rows, report["detected"])
        totals.update(counts)
        if report["reason"] is not None:
            reasons[report["reason"]] += 1
        pages.append(dict(page=key, page_sha256=report["page_sha256"],
                          status=report["layout_status"], reason=report["reason"], counts=counts))
    if len(pages) != 10 or totals["references"] != 299:
        raise ValueError("incomplete pilot")
    return dict(protocol="popp-generic-train-layout-v1", source="https://doi.org/10.5281/zenodo.6581158",
                attribution="Constum et al. (2022), POPP Datasets, CC BY 4.0; grayscale layout evaluation",
                baseline=BASELINE, launcher_sha256=launcher, pages=pages, totals=dict(totals),
                reasons=dict(reasons), unboxed_slots=1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--fetch", action="store_true", help="download verified ranges only")
    action.add_argument("--draft", type=Path, help="evaluate offline with the trusted draft package")
    args = parser.parse_args(argv)
    try:
        if args.fetch:
            fetch(cache_dir())
            print("Verified POPP 6581158 pilot cache.")
        else:
            print(json.dumps(benchmark(args.draft, cache_dir()), indent=2))
    except (OSError, ValueError, RuntimeError, KeyError, BadZipFile, subprocess.SubprocessError):
        parser.exit(1, "POPP pilot failed; check the verified cache and draft package. See evaluation/POPP.md.\n")


if __name__ == "__main__":
    main()
