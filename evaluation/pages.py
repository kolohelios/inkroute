"""Score complete synthetic development pages. Never accept document paths."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import platform
import re

from PIL import __version__ as pillow_version

from consumer.document import _worker_digest
from evaluation.compare_scores import score_comparison, summarize_comparisons
from evaluation.page_fixtures import pages
from evaluation.page_runner import BASELINE, invoke
from evaluation.page_scores import localized_alignment, score_page, summarize


_SCRIPT_BASELINE = "script-slant-v1"


def _routing_counts():
    return {style: dict.fromkeys(("print", "cursive_line", "unknown", "unmatched"), 0)
            for style in ("print", "script")}


def _score_routing(reference, report):
    detected = report["detected"]
    _, matches = localized_alignment(reference, detected)
    labels = {tuple(line["pixel_bounds"]): line["classification"]["kind"] for line in report["lines"]}
    routing = _routing_counts()
    for slot, match in zip(reference, matches, strict=True):
        kind = labels.get(tuple(detected[match]), "unmatched") if match is not None else "unmatched"
        routing[slot["style"]][kind] += 1
    attempts = Counter(attempt["engine"] for line in report["lines"] for attempt in line["attempts"])
    return dict(routing=routing, attempts_by_engine=dict(attempts))


def benchmark(binary, vision=None, *, classify_script=False, compare_lines=False,
              revcity=None, revcity_pin=None, pen=False):
    """Score one development suite. Never select text from the paired attempts."""
    if (type(classify_script) is not bool or type(compare_lines) is not bool
            or (classify_script and compare_lines)):
        raise ValueError("invalid benchmark mode")
    native_mode = classify_script or compare_lines
    if native_mode and vision is None:
        raise ValueError("routing and comparison require --vision")
    if compare_lines or revcity is not None or revcity_pin is not None:
        if not native_mode or revcity is None or revcity_pin is None:
            raise ValueError("expected a worker and pin in routing or comparison mode")
        revcity = Path(revcity)
        if (not revcity.is_absolute() or not isinstance(revcity_pin, str)
                or not re.fullmatch(r"[0-9a-fA-F]{64}", revcity_pin)):
            raise ValueError("RevCity requires an absolute worker path and a 64-digit hex pin")
    options, provenance = {}, {}
    mode, baseline = ("vision" if vision else "portable_layout_only"), BASELINE
    score, aggregate = score_page, summarize
    if compare_lines:
        mode, baseline = "comparison", "compare-lines-v1"
        score, aggregate = score_comparison, summarize_comparisons
        options["compare_lines"] = True
    elif classify_script:
        mode, baseline = "script_routing", _SCRIPT_BASELINE
        options["classify_script"] = True
    if native_mode:
        options.update(revcity=revcity, revcity_pin=revcity_pin)
        digest = _worker_digest(revcity) if revcity is not None else None
        if revcity is not None and digest is None:
            raise ValueError("invalid RevCity worker")
        provenance = dict(revcity_worker_sha256=digest,
                          revcity_runtime_sha256=revcity_pin.lower() if revcity_pin is not None else None)

    if compare_lines:
        vision_digest = _worker_digest(vision)
        if vision_digest is None:
            raise ValueError("invalid Vision worker")
        workers = {"apple_vision": vision_digest, "revcity": digest}

    # Every fixture gets a separate process and exactly the same arguments.
    # Only the image enters invoke; reference order and fields stay here.
    results, script_counts = [], []
    if pen:
        from evaluation.pen_fixtures import pen_pages
        fixtures, expected = pen_pages(), 4
    else:
        fixtures, expected = pages(native=vision is not None), 5
    for key, image, reference in fixtures:
        report, elapsed = invoke(binary, image, vision, **options)
        if compare_lines:
            # A worker can change between otherwise valid page invocations.
            for line in report["lines"]:
                for attempt in line["attempts"]:
                    if attempt["worker_sha256"] != workers[attempt["engine"]]:
                        raise ValueError("worker changed during comparison")
        counts = score(reference, report)
        results.append(dict(fixture=key, page_sha256=report["page_sha256"],
                            elapsed_ms=elapsed, counts=counts))
        if classify_script:
            script_counts.append(_score_routing(reference, report))
    if len(results) != expected or len({r["fixture"] for r in results}) != expected:
        raise ValueError("incomplete development set")
    totals = aggregate(r["counts"] for r in results)
    if classify_script:
        routing, attempts = _routing_counts(), Counter()
        for result, counts in zip(results, script_counts, strict=True):
            result["counts"].update(counts)
            for style, row in counts["routing"].items():
                for kind, n in row.items():
                    routing[style][kind] += n
            attempts.update(counts["attempts_by_engine"])
        totals.update(routing=routing, attempts_by_engine=dict(attempts))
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
    return dict(protocol="synthetic-pen-v1" if pen else "synthetic-pages-v2", split="development",
                mode=mode,
                platform=platform.system(), macos=platform.mac_ver()[0] or None,
                machine=platform.machine(), pillow=pillow_version,
                launcher_sha256=sha256(binary.read_bytes()).hexdigest(),
                worker_sha256=(vision_digest if compare_lines else
                               sha256(vision.read_bytes()).hexdigest() if vision else None),
                draft_version=1, baseline=baseline,
                review_seconds=None, elapsed_ms=sum(r["elapsed_ms"] for r in results),
                pages=results, totals=totals, **provenance)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse diagnostics can echo unrecognized arguments verbatim.
        super().error("invalid arguments; see --help")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--vision", type=Path)
    parser.add_argument("--pen", action="store_true",
                        help="use the separate synthetic pen-stroke suite instead of the five font pages")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--classify-script", action="store_true",
                       help="score script routing on native fixtures (requires --vision)")
    modes.add_argument("--compare-lines", action="store_true",
                       help="score both workers on each proposal (requires both workers and pin)")
    parser.add_argument("--revcity-worker", type=Path, metavar="ABS_PATH",
                        help="requires a routing or comparison mode and --revcity-pin")
    parser.add_argument("--revcity-pin", metavar="HEX",
                        help="64-digit runtime digest; requires --revcity-worker")
    args = parser.parse_args(argv)
    try:
        result = benchmark(args.binary, args.vision, classify_script=args.classify_script,
                           compare_lines=args.compare_lines, pen=args.pen,
                           revcity=args.revcity_worker, revcity_pin=args.revcity_pin)
    except (ValueError, OSError, RuntimeError):
        parser.exit(1, "page benchmark failed\n")
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
