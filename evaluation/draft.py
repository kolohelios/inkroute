"""Synthetic whole-page draft smoke test; no reviewed regions or repairs."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import struct
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageOps

from consumer.draft import DraftPermit, draft_page
from consumer.host import VISION
from evaluation.document import digits, launcher_digest, require, run_layout
from evaluation.metrics import alignment, edits, normalize


# This worker knows only the wire protocol. Its append-only audit sees every
# received frame, including retries and calls whose replies the host discards.
WORKER = """
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

frame = sys.stdin.buffer.read()
fingerprint = sha256(frame).hexdigest()
payload_digest = sha256(frame[12:]).hexdigest()
with Path(__file__).with_name('frames').open('a', encoding='ascii') as audit:
    audit.write(f'{fingerprint} {payload_digest}\\n')
assert sys.argv[1:] == ['--inkroute-worker-v1']
magic, width, height = struct.unpack('>4sII', frame[:12])
assert magic == b'INK1' and width > 0 and height > 0 and len(frame) == 12 + width * height
print(json.dumps({'version': 1, 'text': f'  Crop {fingerprint} \\t'}))
"""


def ink_box(tile, limit):
    return tile.point(lambda p: 255 if p < limit else 0).getbbox()


def pages():
    with Image.open(Path(__file__).with_name("register.png")) as fixture:
        require(fixture.mode == "L" and fixture.size == (1000, 500), "unexpected fixture")
        title = fixture.crop((225, 45, 780, 130)), "PARISH REGISTER", "primary"
        date = fixture.crop((325, 150, 680, 250)), "17 April 1842", "primary"
        faint = fixture.crop((370, 386, 630, 451)), "Filed 1863", "faint"
    # Change ink tone so repeated text still yields distinct worker frames.
    darker_title, darker_date = (
        (tile.point(lambda p: p // 2 if p < 128 else p), text, detection)
        for tile, text, detection in (title, date)
    )
    lift = 230 - faint[0].getextrema()[0]
    pale = faint[0].point(lambda p: min(p + lift, 255)), faint[1], "unresolved"
    # Align the first two-column ink tops; stagger the second rows so that
    # the right one comes before the left one in page-row order.
    aligned_y = 17 + ink_box(title[0], 128)[1] - ink_box(date[0], 128)[1]
    for size, left_column, right_column in (
        ((1000, 320), [(title, 210, 14), (date, 310, 115), (faint, 365, 225)], []),
        ((863, 473), [(date, 263, 20), (faint, 290, 130), (title, 113, 211),
                      (darker_date, 240, 337)], []),
        ((1000, 320), [(title, 210, 14), (pale, 365, 225)], []),
        ((1261, 309), [(title, 27, 17), (darker_date, 119, 194)],
         [(date, 772, aligned_y), (darker_title, 680, 126)]),
    ):
        page = Image.new("L", size, 255)
        reference = []
        for (tile, text, detection), x, y in left_column + right_column:
            page.paste(tile, (x, y))
            darkest = tile.getextrema()[0]
            contrast = "primary" if darkest < 128 else "faint" if darkest < 208 else "unresolved"
            require(detection == contrast, "unexpected fixture contrast")
            # Measure isolated tiles, not detector output. For light ink use
            # the original or lifted paper tone, not the draft ink threshold.
            limit = {"primary": 128, "faint": 249, "unresolved": 255}[detection]
            left, top, right, bottom = ink_box(tile, limit)
            reference.append(([x + left, y + top, right - left, bottom - top], text, detection))
        gutter = None
        if right_column:
            # Half-open ink edges from the placed tiles, not a page scan.
            gutter = [max(x + ink_box(tile, 208)[2] for (tile, _, _), x, _ in left_column),
                      min(x + ink_box(tile, 208)[0] for (tile, _, _), x, _ in right_column)]
        yield page, reference, gutter


def crop_digests(page, rect):
    x, y, w, h = rect
    crop = ImageOps.expand(page.crop((x, y, x + w, y + h)), 12, fill=255)
    payload = crop.tobytes()
    frame = struct.pack(">4sII", b"INK1", *crop.size) + payload
    return sha256(frame).hexdigest(), sha256(payload).hexdigest()


def check_cover(page, detected, uncovered, *, two_columns=False):
    # A y sweep can split a line's surrounding space at the other column's edges.
    require(len(uncovered) <= (5 if two_columns else 3) * len(detected) + 1,
            "uncovered rectangles not bounded")
    covered = Image.new("1", page.size)
    for x, y, w, h in [*detected, *uncovered]:
        require(0 <= x < x + w <= page.width and 0 <= y < y + h <= page.height,
                "out-of-page rectangle")
        box = (x, y, x + w, y + h)
        require(not covered.crop(box).getbbox(), "overlapping coverage rectangles")
        covered.paste(1, box)
    require(covered.getextrema() == (1, 1), "uncovered rectangles do not account for the page")


def check_layout(page, reference, detected, uncovered, *, two_columns=False):
    check_cover(page, detected, uncovered, two_columns=two_columns)
    matched = alignment([rect for rect, _, _ in reference], detected)
    require(not any(matched[key] for key in ("split", "merged", "spurious", "inversions")),
            "unexpected detected geometry or reading order")
    for ((x, y, w, h), text, _), i in zip(reference, matched["matches"], strict=True):
        if i is None:
            require(any(a <= x and b <= y and x + w <= a + c and y + h <= b + d
                        for a, b, c, d in uncovered), f"omitted {text!r} is not uncovered")
    return matched["matches"]


def check_baseline(page, reference, baseline, gutter):
    require(baseline["status"] == "Scanned", "baseline layout was not scanned")
    detected, uncovered = baseline["lines"], baseline["uncovered"]
    primary = [rect for rect, _, kind in reference if kind == "primary"]
    if gutter is None:
        require(detected == primary, "unexpected baseline geometry or reading order")
        return check_layout(page, reference, detected, uncovered)

    (x, y, _, h), left_lower, (a, b, w, d), right_lower = primary
    merged = [x, y, a + w - x, max(h, d)]
    require(y == b and detected == [merged, right_lower, left_lower],
            "expected baseline to merge the aligned row and interleave the staggered rows")
    check_cover(page, detected, uncovered)
    comparison = alignment([rect for rect, _, _ in reference], detected)
    require(comparison["merged"] == 1 and comparison["inversions"] == 1,
            "expected a merge and an order inversion in the original detector")
    return None  # No OCR comparison for merged crops we did not recognize.


def dispatch(page, planner, layout, recognizer, vision):
    inputs = dict(page=1, width=page.width, height=page.height, pixels=page.tobytes(),
                  planner=planner, layout=layout, recognizer=recognizer, vision=vision)
    return draft_page(**inputs, enabled=True, permit=DraftPermit(**inputs))


def check_report(report, page, reference, gutter, *, worker_sha=None):
    require(isinstance(report, dict), "draft was refused")
    require(report["review_required"] is True and report["baseline"] == "print-grid-v6",
            "expected a review-only draft")
    require(report["grid"] is None and report["gutter"] == gutter, "unexpected table or gutter")
    require((report["page"], report["width"], report["height"], report["page_sha256"])
            == (1, *page.size, sha256(page.tobytes()).hexdigest()), "wrong page provenance")
    require(report["layout_status"] == "Scanned" and report["reason"] is None,
            "draft layout was not scanned")
    detected = report["detected"]
    matches = check_layout(page, reference, detected, report["uncovered"],
                           two_columns=gutter is not None)
    primary, faint = [], []
    for ((a, b, c, d), text, detection), i in zip(reference, matches, strict=True):
        require((i is None) == (detection == "unresolved"), f"wrong detection for {text!r}")
        if i is None:
            continue
        rect = detected[i]
        if detection == "primary":
            primary.append(rect)
        else:
            x, y, w, h = rect
            require(max(abs(x - a), abs(y - b), abs(x + w - a - c), abs(y + h - b - d)) <= 3,
                    f"faint detection does not fit {text!r}")
            faint.append(rect)
    require(primary == [rect for rect, _, kind in reference if kind == "primary"],
            "wrong primary geometry or column reading order")
    require(report["faint"] == faint, "wrong faint detection rectangles")
    lines = report["lines"]
    require(len(lines) == len(detected), "extra or missing draft lines")
    for i, (line, rect) in enumerate(zip(lines, detected), 1):
        key = f"line-{i}"
        x, y, w, h = rect
        left, top = x * 10_000 // page.width, y * 10_000 // page.height
        right = -(-(x + w) * 10_000 // page.width)
        bottom = -(-(y + h) * 10_000 // page.height)
        column = 2 if gutter is not None and x >= gutter[1] else 1
        require(line["id"] == key and line["pixel_bounds"] == rect and line["cell"] is None
                and type(line["column"]) is int and line["column"] == column
                and line["detection"] == ("faint" if rect in faint else "primary")
                and line["origin"] == "detected" and line["policy"] == "local-lines-v1"
                and line["region"] == dict(id=key, kind="print",
                                           bbox=[left, top, right - left, bottom - top]),
                f"{key}: wrong draft policy or region provenance")
        route = line["action"], line["engines"], line["missing"]
        if worker_sha is None:
            require(route == ("manual", [], [VISION]) and line["status"] == "manual"
                    and line["text"] is None and line["attempts"] == []
                    and "padding" not in line and "crop_sha256" not in line,
                    f"{key}: missing Vision did not leave the line manual")
        else:
            require(route == ("recognize", [VISION], []) and len(line["attempts"]) == 1,
                    f"{key}: expected one Vision attempt")
            _, payload_sha = crop_digests(page, rect)
            require((line["padding"], line["crop_sha256"]) == (12, payload_sha),
                    f"{key}: wrong padded crop provenance")
            attempt, = line["attempts"]
            require(attempt["engine"] == VISION and attempt["status"] == line["status"] == "text"
                    and isinstance(line["text"], str) and attempt["text"] == line["text"],
                    f"{key}: wrong recognition status or text provenance")
            require(attempt["worker_sha256"] == worker_sha and attempt["runtime_sha256"] is None,
                    f"{key}: wrong Vision launcher or runtime provenance")
    return lines, matches


def score_vision(reference, lines, matches, baseline_matches):
    # Only single-column pages have a comparable primary-only score.
    # Include every reference line, even when no text was returned.
    pairs = [(normalize(text), normalize(lines[i]["text"]) if i is not None else "")
             for (_, text, _), i in zip(reference, matches, strict=True)]
    omitted = [kind == "unresolved" for _, _, kind in reference]
    counts = []
    for unit, tokenize in (("char", str), ("word", str.split)):
        sizes = [len(tokenize(a)) for a, _ in pairs]
        errors = [edits(tokenize(a), tokenize(b)) for a, b in pairs]
        for (a, b), size, error, missed in zip(pairs, sizes, errors, omitted, strict=True):
            if missed:
                require(error == size, f"Vision {unit} edits did not charge omitted print")
            elif unit == "char":
                require(error <= 1 and digits(a) == digits(b), f"Vision misread {a!r}")
        total = sum(sizes)
        score = f"{sum(errors)}/{total} {unit} edits"
        if baseline_matches is not None:
            before = sum(size if i is None else error
                         for size, error, i in zip(sizes, errors, baseline_matches, strict=True))
            score = f"{before}/{total} -> {score}"
        counts.append(score)
    return ", ".join(counts)


def run(planner, layout, recognizer, vision=None):
    with TemporaryDirectory(prefix="inkroute-draft-") as tmp:
        worker = Path(tmp).resolve() / "worker"
        audit = worker.with_name("frames")
        worker.write_text(f"#!{Path(sys.executable).resolve()} -IB\n{WORKER}", encoding="utf-8")
        worker.chmod(0o700)
        worker_sha = launcher_digest(worker)
        vision_sha = launcher_digest(vision) if vision is not None else None
        for number, (page, reference, gutter) in enumerate(pages(), 1):
            baseline = run_layout(layout, page)  # No draft flag: the original Rust detector.
            baseline_matches = check_baseline(page, reference, baseline, gutter)
            audit.write_text("", encoding="ascii")
            report = dispatch(page, planner, layout, recognizer, worker)
            lines, matches = check_report(report, page, reference, gutter, worker_sha=worker_sha)
            # Hash placement-defined primary crops in reference order, with fresh white
            # padding. Only the tolerance-checked faint crops use reported bounds.
            expected = [crop_digests(page, rect if kind == "primary" else lines[i]["pixel_bounds"])
                        for (rect, _, kind), i in zip(reference, matches, strict=True)
                        if i is not None]
            observed = audit.read_text(encoding="ascii").splitlines()
            require(observed == [f"{frame} {payload}" for frame, payload in expected],
                    "wrong padded crop bytes, order or worker call count")
            for line, entry in zip(lines, observed, strict=True):
                frame, payload = entry.split()
                require(line["crop_sha256"] == payload, "reported crop differs from worker payload")
                require(line["text"] == f"  Crop {frame} \t", "worker text was not returned verbatim")
            recovered = len(report["faint"])
            report = dispatch(page, planner, layout, recognizer, None)
            manual, _ = check_report(report, page, reference, gutter)
            comparison = (f"primary-only omissions: {baseline_matches.count(None)}"
                          if baseline_matches is not None else "two columns: 0 merges, 0 inversions")
            message = (f"Draft {number}: {len(lines) - recovered} primary, {recovered} recovered, "
                       f"{matches.count(None)} unresolved ({comparison}); "
                       f"transport OK; no engine: {len(manual)} manual")
            if vision is not None:
                report = dispatch(page, planner, layout, recognizer, vision)
                native, native_matches = check_report(report, page, reference, gutter,
                                                       worker_sha=vision_sha)
                score = score_vision(reference, native, native_matches, baseline_matches)
                message += f"; Vision: {score}"
                # Exercise the packaged path on the two-column page, without
                # exposing reference regions or Python imports to the command.
                if gutter and (binary := os.environ.get("INKROUTE_DRAFT_BIN")):
                    image = BytesIO()
                    page.save(image, "PNG")
                    result = subprocess.run(
                        [binary, "draft", "--allow-synthetic-draft", "--page", "1",
                         "--vision-worker", vision], input=image.getvalue(), cwd=tmp, env={},
                        capture_output=True, timeout=200, check=True)
                    packaged = json.loads(result.stdout)
                    require(packaged["draft_version"] == 1 and not result.stderr, "draft CLI contract")
                    rows, matched = check_report(packaged, page, reference, gutter, worker_sha=vision_sha)
                    message += f"; packaged Vision: {score_vision(reference, rows, matched, None)}"
            require(audit.read_text(encoding="ascii").splitlines() == observed,
                    "unexpected fallback to fake worker")
            print(message, file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("planner", type=Path, metavar="PLANNER")
    parser.add_argument("layout", type=Path, metavar="LAYOUT")
    parser.add_argument("recognizer", type=Path, metavar="RECOGNIZER")
    parser.add_argument("--vision", type=Path)
    args = parser.parse_args()
    run(args.planner.resolve(), args.layout.resolve(), args.recognizer.resolve(),
        args.vision.resolve() if args.vision is not None else None)
