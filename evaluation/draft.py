"""Synthetic whole-page draft smoke test; no reviewed regions or repairs."""

import argparse
from hashlib import sha256
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageOps

from consumer.draft import DraftPermit, draft_page
from consumer.host import VISION
from evaluation.document import digits, launcher_digest, require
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


def pages():
    with Image.open(Path(__file__).with_name("register.png")) as fixture:
        require(fixture.mode == "L" and fixture.size == (1000, 500), "unexpected fixture")
        title = fixture.crop((225, 45, 780, 130)), "PARISH REGISTER", True
        date = fixture.crop((325, 150, 680, 250)), "17 April 1842", True
        faint = fixture.crop((370, 386, 630, 451)), "Filed 1863", False
    # Change ink tone for the repeated date so each worker frame in a run is distinct.
    darker_date = date[0].point(lambda p: p // 2 if p < 128 else p), date[1], True
    for size, placements in (
        ((1000, 320), [(title, 210, 14), (date, 310, 115), (faint, 365, 225)]),
        ((863, 473), [(date, 263, 20), (faint, 290, 130), (title, 113, 211),
                      (darker_date, 240, 337)]),
    ):
        page = Image.new("L", size, 255)
        reference = []
        for (tile, text, visible), x, y in placements:
            page.paste(tile, (x, y))
            require(visible == (tile.getextrema()[0] < 128), "unexpected fixture contrast")
            # The scorer uses the ink extent of each isolated print tile, not
            # rectangles supplied by the host. Faint ink is darker than paper (249).
            limit = 128 if visible else 249
            left, top, right, bottom = tile.point(lambda p: 255 if p < limit else 0).getbbox()
            reference.append(([x + left, y + top, right - left, bottom - top], text, visible))
        yield page, reference


def crop_digests(page, rect):
    x, y, w, h = rect
    crop = ImageOps.expand(page.crop((x, y, x + w, y + h)), 12, fill=255)
    payload = crop.tobytes()
    frame = struct.pack(">4sII", b"INK1", *crop.size) + payload
    return sha256(frame).hexdigest(), sha256(payload).hexdigest()


def check_layout(report, page, reference):
    detected, uncovered = report["detected"], report["uncovered"]
    require(detected == [rect for rect, _, visible in reference if visible],
            "unexpected detected geometry or reading order")
    require(len(uncovered) <= 3 * len(detected) + 1, "uncovered rectangles not bounded")
    covered = Image.new("1", page.size)
    for x, y, w, h in [*detected, *uncovered]:
        require(0 <= x < x + w <= page.width and 0 <= y < y + h <= page.height,
                "out-of-page rectangle")
        box = (x, y, x + w, y + h)
        require(not covered.crop(box).getbbox(), "overlapping coverage rectangles")
        covered.paste(1, box)
    require(covered.getextrema() == (1, 1), "uncovered rectangles do not account for the page")
    x, y, w, h = next(rect for rect, _, visible in reference if not visible)
    require(any(a <= x and b <= y and x + w <= a + c and y + h <= b + d
                for a, b, c, d in uncovered), "faint print is not exposed as uncovered")
    return alignment([rect for rect, _, _ in reference], detected)


def dispatch(page, planner, layout, recognizer, vision):
    inputs = dict(page=1, width=page.width, height=page.height, pixels=page.tobytes(),
                  planner=planner, layout=layout, recognizer=recognizer, vision=vision)
    return draft_page(**inputs, enabled=True, permit=DraftPermit(**inputs))


def check_report(report, page, reference, *, worker_sha=None):
    require(isinstance(report, dict), "draft was refused")
    require(report["review_required"] is True and report["baseline"] == "single-column-print-v1",
            "expected a review-only draft")
    require((report["page"], report["width"], report["height"], report["page_sha256"])
            == (1, *page.size, sha256(page.tobytes()).hexdigest()), "wrong page provenance")
    require(report["layout_status"] == "Scanned" and report["reason"] is None,
            "draft layout was not scanned")
    matched = check_layout(report, page, reference)
    lines = report["lines"]
    require(len(lines) == len(report["detected"]), "extra or missing draft lines")
    for i, (line, rect) in enumerate(zip(lines, report["detected"]), 1):
        key = f"line-{i}"
        x, y, w, h = rect
        left, top = x * 10_000 // page.width, y * 10_000 // page.height
        right = -(-(x + w) * 10_000 // page.width)
        bottom = -(-(y + h) * 10_000 // page.height)
        require(line["id"] == key and line["pixel_bounds"] == rect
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
    return lines, matched


def score_vision(reference, lines, matched):
    # Score every reference line, including omitted print, with no recovery.
    truth = [normalize(text) for _, text, _ in reference]
    pairs = [(a, normalize(lines[i]["text"]) if i is not None else "")
             for a, i in zip(truth, matched["matches"], strict=True)]
    visible = [a for a, (_, _, shown) in zip(truth, reference) if shown]
    omitted = [a for a, (_, _, shown) in zip(truth, reference) if not shown]
    visible_pairs = list(zip(visible, (normalize(line["text"]) for line in lines), strict=True))
    for a, b in visible_pairs:
        require(edits(a, b) <= 1 and digits(a) == digits(b), "Vision misread visible print")
    counts = []
    for unit, tokenize in (("char", str), ("word", str.split)):
        errors = sum(edits(tokenize(a), tokenize(b)) for a, b in pairs)
        visible_errors = sum(edits(tokenize(a), tokenize(b)) for a, b in visible_pairs)
        require(errors == visible_errors + sum(len(tokenize(a)) for a in omitted),
                f"Vision {unit} edits did not charge omitted print")
        counts.append(f"{errors}/{sum(len(tokenize(a)) for a in truth)} {unit} edits")
    return ", ".join(counts)


def run(planner, layout, recognizer, vision=None):
    with TemporaryDirectory(prefix="inkroute-draft-") as tmp:
        worker = Path(tmp).resolve() / "worker"
        audit = worker.with_name("frames")
        worker.write_text(f"#!{Path(sys.executable).resolve()} -IB\n{WORKER}", encoding="utf-8")
        worker.chmod(0o700)
        worker_sha = launcher_digest(worker)
        vision_sha = launcher_digest(vision) if vision is not None else None
        for number, (page, reference) in enumerate(pages(), 1):
            audit.write_text("", encoding="ascii")
            report = dispatch(page, planner, layout, recognizer, worker)
            lines, matched = check_report(report, page, reference, worker_sha=worker_sha)
            expected = [crop_digests(page, rect) for rect, _, visible in reference if visible]
            observed = audit.read_text(encoding="ascii").splitlines()
            require(observed == [f"{frame} {payload}" for frame, payload in expected],
                    "wrong padded crop bytes, order or worker call count")
            for line, entry in zip(lines, observed, strict=True):
                frame, payload = entry.split()
                require(line["crop_sha256"] == payload, "reported crop differs from worker payload")
                require(line["text"] == f"  Crop {frame} \t", "worker text was not returned verbatim")
            require(matched["missed"] == 1, "expected exactly one layout omission")
            report = dispatch(page, planner, layout, recognizer, None)
            manual, _ = check_report(report, page, reference)
            message = (f"Draft {number}: {len(lines)}/{len(reference)} detected, "
                       f"{matched['missed']} omitted; transport OK; no engine: {len(manual)} manual")
            if vision is not None:
                report = dispatch(page, planner, layout, recognizer, vision)
                native, native_matches = check_report(report, page, reference, worker_sha=vision_sha)
                message += f"; Vision print {score_vision(reference, native, native_matches)}"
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
