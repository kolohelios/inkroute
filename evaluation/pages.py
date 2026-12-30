"""Score complete synthetic development pages. Never accept document paths."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform

from PIL import __version__ as pillow_version

from evaluation.page_fixtures import pages
from evaluation.page_runner import BASELINE, invoke
from evaluation.page_scores import score_page, summarize


def benchmark(binary, vision=None):
    # Every fixture gets a separate process and exactly the same arguments.
    # Only the image enters invoke; reference order and fields stay here.
    results = []
    for key, image, reference in pages(native=vision is not None):
        report, elapsed = invoke(binary, image, vision)
        counts = score_page(reference, report)
        results.append(dict(fixture=key, page_sha256=report["page_sha256"],
                            elapsed_ms=elapsed, counts=counts))
    if len(results) != 5 or len({r["fixture"] for r in results}) != 5:
        raise ValueError("incomplete development set")
    totals = summarize(r["counts"] for r in results)
    if vision is None:
        # No worker: don't publish deletion rates as if an engine were tested.
        def layout_only(counts):
            result = {key: counts[key] for key in ("pages", "geometry", "cell_localization_proxy",
                                                  "layout_statuses", "layout_failures",
                                                  "attempt_blocked_pages", "reasons", "statuses")}
            result["cell_structure"] = {key: counts["cell_structure"][key]
                                        for key in ("total", "correct", "spurious")}
            return result

        for result in results:
            result["counts"] = layout_only(result["counts"])
        totals = layout_only(totals)
    return dict(protocol="synthetic-pages-v2", split="development",
                mode="vision" if vision else "portable_layout_only",
                platform=platform.system(), macos=platform.mac_ver()[0] or None,
                machine=platform.machine(), pillow=pillow_version,
                launcher_sha256=sha256(binary.read_bytes()).hexdigest(),
                worker_sha256=sha256(vision.read_bytes()).hexdigest() if vision else None,
                draft_version=1, baseline=BASELINE, review_seconds=None,
                elapsed_ms=sum(r["elapsed_ms"] for r in results), pages=results, totals=totals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--vision", type=Path)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.binary, args.vision), allow_nan=False, indent=2))
