"""Score stacked field-pair links on synthetic development pages only."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import platform

from PIL import __version__ as pillow_version

from consumer.document import _worker_digest
from evaluation.metrics import normalize
from evaluation.page_fixtures import _Page, pages
from evaluation.page_runner import BASELINE, invoke
from evaluation.page_scores import localized_alignment, score_page, summarize
from evaluation.pages import _Parser, layout_only


def field_pair_pages(*, native):
    """Yield fixture key, raster, reference lines, and zero-based directed links."""
    for key, image, reference in pages(native=native):
        yield key, image, reference, ((1, 2), (3, 4)) if key == "birth_certificate" else ()

    page = _Page(native)
    page.line(151, 119, "Certificate of Lantern Keeping", size=44)
    for label_y, value_y, label, value in (
        (259, 328, "Keeper", "Iven Dapplefen"),
        (475, 547, "Station", "North Lantern"),
        (695, 765, "Term", "Third Frostmoon"),
    ):
        page.line(151, label_y, label, size=32)
        page.line(195, value_y, value, size=46)
    page.line(151, 964, "Office of Gleamwick", size=29)
    yield (*page.finish("lantern_certificate"), ((1, 2), (3, 4), (5, 6)))

    page = _Page(native)
    for x, y, text, size in (
        (151, 119, "Lantern Walk Notes", 44),
        (151, 259, "We shall meet", 32),
        (195, 328, "near the lantern.", 46),
        (151, 475, "The quay path is open", 32),
        (151, 695, "Follow the river bends", 32),
        (151, 964, "Leave the gate unlatched", 29),
    ):
        page.line(x, y, text, size=size)
    yield (*page.finish("isolated_indent"), ())

    # Deliberate visual confounder: indented verse has no form fields, even
    # when the couplets have exactly the kind of spacing a form might use.
    page = _Page(native)
    page.line(132, 64, "Morning mist", size=51)
    for x, y, text in ((132, 224, "Softly it falls"), (168, 294, "over the quiet quay"),
                       (132, 420, "Slowly it lifts"), (168, 490, "into the light of day")):
        page.line(x, y, text, size=40)
    yield (*page.finish("indented_verse"), ())


def score_field_pairs(reference, expected_links, report, *, native=False, side_fields=False,
                      expected_unpaired=None):
    """Score directed links between IoU-localized reference lines, not pair boxes.

    Each expected link can earn credit once. Wrong or unattributed links count
    as FP, and unclaimed expected links count as FN even on refused pages.
    """
    detected = report["detected"]
    _, matches = localized_alignment(reference, detected)
    by_box = {tuple(detected[j]): i for i, j in enumerate(matches) if j is not None}
    by_id = {line["id"]: line for line in report["lines"]}
    remaining = set(expected_links)
    tp = text_exact = 0
    pairs = report["side_fields" if side_fields else "field_pairs"]
    for pair in pairs:
        label = by_id[pair["label_line_id"]]
        value = by_id[pair["value_line_id"]]
        link = (by_box.get(tuple(label["pixel_bounds"])), by_box.get(tuple(value["pixel_bounds"])))
        if link not in remaining:
            continue
        remaining.remove(link)
        tp += 1
        if native:
            actual = tuple(normalize(line["text"] or "") for line in (label, value))
            truth = tuple(normalize(reference[i]["text"]) for i in link)
            text_exact += all(actual) and actual == truth

    emitted = len(pairs)
    counts = dict(reference_pairs=tp + len(remaining), emitted_pairs=emitted,
                  pair_tp=tp, pair_fp=emitted - tp, pair_fn=len(remaining))
    if native:
        counts["text_exact_pairs"] = text_exact
    if side_fields and report.get("side_fields_version") == 2:
        # Linking the three surviving rows is not enough if the detector
        # dropped the unmatched label entirely. Score its localization too.
        marker = report["unpaired_label_line_id"]
        hit = (marker is not None and expected_unpaired is not None
               and by_box.get(tuple(by_id[marker]["pixel_bounds"])) == expected_unpaired)
        counts.update(unpaired_tp=int(hit), unpaired_fp=int(marker is not None and not hit),
                      unpaired_fn=int(expected_unpaired is not None and not hit))
    return counts


def benchmark(binary, vision=None):
    return run_benchmark(binary, vision, fixtures=field_pair_pages, count=8,
                         protocol="synthetic-field-pairs-v1")


def run_benchmark(binary, vision, *, fixtures, count, protocol, side_fields=False,
                  allow_missing_value=False, unpaired_targets=None):
    """Measure one opt-in link type at a time; publish counts, not text."""
    key_name = "side_fields" if side_fields else "field_pairs"
    version_key = key_name + "_version"
    version = 2 if allow_missing_value else 1
    options = {key_name: True}
    if allow_missing_value:
        if not side_fields:
            raise ValueError("recovery requires side fields")
        options["allow_missing_value"] = True
    native = vision is not None
    launcher = _worker_digest(binary)
    if launcher is None:
        raise ValueError("invalid launcher")
    worker = _worker_digest(vision) if native else None
    if native and worker is None:
        raise ValueError("invalid Vision worker")

    def check_worker():
        if native and _worker_digest(vision) != worker:
            raise ValueError("changed worker")

    def publish(page_counts, pair_counts):
        return {**(page_counts if native else layout_only(page_counts)), key_name: dict(pair_counts)}

    results, page_counts, pair_totals = [], [], Counter()
    for key, image, reference, links in fixtures(native=native):
        page_hash = sha256(image.tobytes()).hexdigest()
        check_worker()
        report, elapsed = invoke(binary, image, vision, **options)
        if report.get("page_sha256") != page_hash:
            raise ValueError("mismatched source")
        if (type(report.get("draft_version")) is not int or report["draft_version"] != 1
                or report.get("baseline") != BASELINE
                or type(report.get(version_key)) is not int or report[version_key] != version
                or type(report.get(key_name)) is not list):
            raise ValueError("invalid field link draft")
        if any(attempt["worker_sha256"] != worker
               for line in report["lines"] for attempt in line["attempts"]):
            raise ValueError("changed worker")

        counts = score_page(reference, report)
        pairs = score_field_pairs(reference, links, report, native=native, side_fields=side_fields,
                                  expected_unpaired=(unpaired_targets or {}).get(key))
        page_counts.append(counts)
        pair_totals.update(pairs)
        results.append(dict(fixture=key, page_sha256=page_hash, elapsed_ms=elapsed,
                            counts=publish(counts, pairs)))

    if len(results) != count or len({row["fixture"] for row in results}) != count:
        raise ValueError("incomplete development set")
    check_worker()
    if _worker_digest(binary) != launcher:
        raise ValueError("changed launcher")
    return dict(protocol=protocol, split="development",
                mode="vision" if native else "portable_layout_only",
                platform=platform.system(), macos=platform.mac_ver()[0] or None,
                machine=platform.machine(), pillow=pillow_version,
                launcher_sha256=launcher, worker_sha256=worker,
                draft_version=1, **{version_key: version}, baseline=BASELINE, review_seconds=None,
                elapsed_ms=sum(row["elapsed_ms"] for row in results), pages=results,
                totals=publish(summarize(page_counts), pair_totals))


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--vision", type=Path)
    args = parser.parse_args(argv)
    try:
        result = benchmark(args.binary, args.vision)
    except (ValueError, OSError, RuntimeError):
        parser.exit(1, "field-pairs benchmark failed\n")
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
