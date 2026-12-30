"""Terminal walkthrough of packaged drafts on fixed synthetic pages only."""

import argparse
from itertools import chain
from pathlib import Path

from consumer.document import _worker_digest
from evaluation.cursive import cursive_page
from evaluation.demo_view import render
from evaluation.metrics import normalize
from evaluation.page_fixtures import pages
from evaluation.page_runner import invoke
from evaluation.page_scores import localized_alignment, score_page
from evaluation.pen_fixtures import pen_pages


_TITLES = {
    "birth_certificate": "Birth certificate",
    "census": "Ruled census",
    "letter": "Letter (font)",
    "pen_slanted_joined": "Letter (individual glyphs with lowercase joins)",
    "cursive_letter": "Same letter (continuous word strokes)",
}


def _comparison(reference, report, native):
    counts = score_page(reference, report)
    geometry = counts["geometry"]
    summary = f"Synthetic check: {geometry['matches']}/{geometry['references']} lines localized"
    if not native:
        return summary
    chars = counts["char"]
    output = [f"{summary}; normalized character edits: {chars['edits']}/{chars['units']}"]
    # Show the known synthetic answer only after recognition, never as a
    # replacement for OCR. A missed or merged line has no attributable ID.
    _, matches = localized_alignment(reference, report["detected"])
    lines = {tuple(line["pixel_bounds"]): line for line in report["lines"]}
    for slot, match in zip(reference, matches, strict=True):
        line = lines.get(tuple(report["detected"][match])) if match is not None else None
        if not line or normalize(line["text"] or "") != normalize(slot["text"]):
            label = line["id"] if line else "no matched draft line"
            output.append(f"  Reference ({label}): {slot['text']}")
    return "\n".join(output)


def walkthrough(binary, vision):
    native = vision is not None
    paths = [binary, vision] if native else [binary]
    digests = [_worker_digest(path) for path in paths]
    if None in digests:
        raise ValueError("missing executable")
    mode = "local Apple Vision" if native else "layout only, no OCR"
    yield f"Inkroute | Synthetic drafts for review | {mode}"
    seen = []
    for key, image, reference in chain(pages(native=native), pen_pages(), [cursive_page()]):
        if key not in _TITLES:
            continue
        seen.append(key)
        report, _ = invoke(binary, image, vision, paragraphs=True, field_pairs=True, side_fields=True)
        if ([_worker_digest(path) for path in paths] != digests
                or any(attempt["worker_sha256"] != digests[-1]
                       for line in report["lines"] for attempt in line["attempts"])):
            raise ValueError("changed executable")
        yield f"\n{_TITLES[key]}\n{render(report)}\n{_comparison(reference, report, native)}"
    if seen != list(_TITLES):
        raise ValueError("unexpected fixtures")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--vision", type=Path)
    args = parser.parse_args(argv)
    try:
        for section in walkthrough(args.binary, args.vision):
            print(section, flush=True)
    except (OSError, RuntimeError, ValueError):
        hint = " and the local worker, Arial and Apple Chancery" if args.vision else ""
        parser.exit(1, f"Inkroute demo incomplete: check the draft package{hint}.\n")


if __name__ == "__main__":
    main()
