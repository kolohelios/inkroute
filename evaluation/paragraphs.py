"""Score paragraph grouping on synthetic development pages only."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import platform

from PIL import __version__ as pillow_version

from consumer.document import _worker_digest
from evaluation.page_runner import BASELINE, invoke
from evaluation.page_scores import score_page, summarize
from evaluation.pages import _Parser, layout_only
from evaluation.paragraph_fixtures import paragraph_pages
from evaluation.paragraph_scores import score_paragraphs


def benchmark(binary, vision=None):
    """Measure the paragraph-enabled draft without running a separate baseline."""
    native = vision is not None
    launcher = sha256(binary.read_bytes()).hexdigest()
    worker = _worker_digest(vision) if native else None
    if native and worker is None:
        raise ValueError("invalid Vision worker")

    def check_worker():
        if native and _worker_digest(vision) != worker:
            raise ValueError("changed worker")

    def publish(page_counts, groups):
        return dict(page_counts if native else layout_only(page_counts), paragraphs=dict(groups))

    results, page_scores, group_totals = [], [], Counter()
    for key, image, reference in paragraph_pages(native=native):
        page_hash = sha256(image.tobytes()).hexdigest()
        check_worker()
        # Only the raster, never its fixture key or reference, enters the runner.
        report, elapsed = invoke(binary, image, vision, paragraphs=True)
        if report.get("page_sha256") != page_hash:
            raise ValueError("mismatched source")
        if (type(report.get("draft_version")) is not int or report["draft_version"] != 1
                or report.get("baseline") != BASELINE
                or type(report.get("paragraphs_version")) is not int or report["paragraphs_version"] != 1
                or type(report.get("paragraphs")) is not list):
            raise ValueError("invalid paragraph draft")
        if any(attempt["worker_sha256"] != worker
               for line in report["lines"] for attempt in line["attempts"]):
            raise ValueError("changed worker")

        counts = score_page(reference, report)
        groups = score_paragraphs(reference, report)
        if not native:
            del groups["text_exact_groups"]
        page_scores.append(counts)
        group_totals.update(groups)
        results.append(dict(fixture=key, page_sha256=page_hash, elapsed_ms=elapsed,
                            counts=publish(counts, groups)))

    if len(results) != 3 or len({row["fixture"] for row in results}) != 3:
        raise ValueError("incomplete development set")
    check_worker()
    if sha256(binary.read_bytes()).hexdigest() != launcher:
        raise ValueError("changed launcher")
    return dict(protocol="synthetic-paragraphs-v1", split="development",
                mode="vision" if native else "portable_layout_only",
                platform=platform.system(), macos=platform.mac_ver()[0] or None,
                machine=platform.machine(), pillow=pillow_version,
                launcher_sha256=launcher, worker_sha256=worker,
                draft_version=1, paragraphs_version=1, baseline=BASELINE, review_seconds=None,
                elapsed_ms=sum(row["elapsed_ms"] for row in results), pages=results,
                totals=publish(summarize(page_scores), group_totals))


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--vision", type=Path)
    args = parser.parse_args(argv)
    try:
        result = benchmark(args.binary, args.vision)
    except (ValueError, OSError, RuntimeError):
        parser.exit(1, "paragraph benchmark failed\n")
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
