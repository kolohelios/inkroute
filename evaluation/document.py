"""One synthetic page through the packaged planner, layout API and packaged OCR CLI."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from PIL import Image, ImageOps

from consumer import document, host
from consumer.permit import PagePermit
from evaluation.metrics import edits, normalize


# Simulate a reviewer labeling proposals in page order. The row intervals
# and inset horizontal landmarks check layout; neither defines OCR crops.
FIELDS = [
    ("title", "print", "PARISH REGISTER", (30, 145), (260, 740)),
    ("date", "print", "17 April 1842", (146, 260), (365, 635)),
    ("name", "unknown_line", "Nora Vale", (261, 370), (360, 645)),
]
FAINT = [370, 386, 260, 65]  # Only the missed annotation has a manual box.
MAX_LAUNCHER_BYTES = 64 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def run_layout(binary, image):
    return json.loads(subprocess.check_output(
        [binary, str(image.width), str(image.height)], input=image.tobytes(), timeout=100))


def region(key, kind, bounds):
    # Exact conversion on this 1000 x 500 upright page, with no rounding.
    return dict(id=key, kind=kind, bbox=[v * s for v, s in zip(bounds, (10, 20, 10, 20))])


def review(layout):
    require(layout["status"] == "Scanned", "layout was incomplete")
    require(len(layout["lines"]) == len(FIELDS), "unexpected missing, split or extra line")
    regions = []
    for (key, kind, _, (top, bottom), (left, right)), bounds in zip(FIELDS, layout["lines"]):
        x, y, w, h = bounds
        require(top <= y < y + h <= bottom, f"wrong order or merged line: {key}")
        require(x <= left < right <= x + w, f"insufficient horizontal coverage: {key}")
        regions.append(dict(region(key, kind, bounds), origin="detected"))
    x, y, w, h = FAINT
    require(any(a <= x and b <= y and x + w <= a + c and y + h <= b + d
                for a, b, c, d in layout["uncovered"]), "missed annotation not exposed")
    regions.append(dict(region("filing", "print", FAINT), origin="manual"))
    return regions


def digits(text):
    return "".join(ch for ch in text if ch.isdigit())


def launcher_digest(path):
    digest = sha256()
    remaining = MAX_LAUNCHER_BYTES
    with open(path, "rb") as launcher:
        while remaining:
            chunk = launcher.read(min(remaining, 1024 * 1024))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
        require(remaining or not launcher.read(1), f"launcher exceeds 64 MiB: {path}")
    return digest.hexdigest()


def check_report(report, page, pixels, regions, workers, diagnostics, *, revcity_pin=None):
    require(report["version"] == 1 and report["policy"] == "local-lines-v1"
            and report["review_required"] is True, "expected a v1 review-only report")
    require((report["page"], report["width"], report["height"], report["page_sha256"])
            == (1, *page.size, sha256(pixels).hexdigest()), "wrong page provenance")
    steps = report["steps"]
    require(len(steps) == len(regions), "wrong number of reviewed steps")
    expected_calls = []
    if host.VISION in workers:
        expected_calls = [("title", host.VISION), ("date", host.VISION)]
        if host.REVCITY in workers:
            expected_calls.extend([("name", host.VISION), ("name", host.REVCITY)])
        expected_calls.append(("filing", host.VISION))
    calls = [(step["region"]["id"], attempt["engine"])
             for step in steps for attempt in step["attempts"]]
    require(calls == expected_calls, "substitution, omission or out-of-order attempts")

    truth = {key: text for key, _, text, _, _ in FIELDS}
    truth["filing"] = "Filed 1863"
    worker_hashes = {engine: launcher_digest(path) for engine, path in workers.items()}
    runtime_hashes = {host.VISION: None}
    if any(engine == host.REVCITY for _, engine in expected_calls):
        require(type(revcity_pin) is str and re.fullmatch(r"[0-9a-fA-F]{64}", revcity_pin),
                "expected an explicit RevCity runtime pin")
        runtime_hashes[host.REVCITY] = revcity_pin.lower()
    name_edits = []
    messages = []
    for reviewed, step in zip(regions, steps):
        key, kind, bbox = reviewed["id"], reviewed["kind"], reviewed["bbox"]
        require(step["region"] == dict(id=key, kind=kind, bbox=bbox)
                and step["origin"] == reviewed["origin"], f"{key}: wrong region provenance")
        action, required = host.RULES[kind]
        missing = [engine for engine in required if engine not in workers]
        expected_route = ("manual", [], missing) if missing else (action, required, [])
        require((step["action"], step["engines"], step["missing"]) == expected_route,
                f"{key}: unexpected line route")
        if missing:
            messages.append(f"{key}: manual; missing {missing}")
            continue
        x, y, w, h = [v // s for v, s in zip(bbox, (10, 20, 10, 20))]
        # Independently confirm the hash of the exact padded crop; don't rerun OCR.
        crop = ImageOps.expand(page.crop((x, y, x + w, y + h)), 12, fill=255)
        require((step["pixel_bounds"], step["padding"], step["crop_sha256"])
                == ([x, y, w, h], 12, sha256(crop.tobytes()).hexdigest()),
                f"{key}: wrong crop provenance")
        for attempt in step["attempts"]:
            engine = attempt["engine"]
            require(attempt["worker_sha256"] == worker_hashes[engine],
                    f"{key}/{engine}: wrong worker provenance")
            require(attempt["runtime_sha256"] == runtime_hashes[engine],
                    f"{key}/{engine}: wrong runtime provenance")
            require(attempt["status"] == "text", f"{key}/{engine}: {attempt['status']}")
            actual, expected = normalize(attempt["text"]), normalize(truth[key])
            distance = edits(expected, actual)
            messages.append(f"{key} {engine}: {attempt['text']!r} ({distance} normalized edits)")
            if key == "name":
                name_edits.append(distance)
            else:
                # Real OCR may vary across macOS releases; never tolerate changed digits.
                require(distance <= 1 and digits(actual) == digits(expected),
                        f"{key}: incorrect printed content")
    if name_edits:
        require(min(name_edits) <= 2, "neither candidate resembles the script name")
    for message in messages:
        print(message, file=diagnostics)


def run(cli, layout_driver, recognizer, workers, *, revcity_pin=None, json_output=False):
    diagnostics = sys.stderr if json_output else sys.stdout
    with Image.open(Path(__file__).with_name("register.png")) as page:
        require(page.mode == "L" and page.size == (1000, 500), "unexpected fixture geometry")
        request = dict(version=1, page=1, available=list(workers),
                       regions=[region("page", "mixed", [0, 0, *page.size])])
        preview = host.preview(cli, request, enabled=True)
        require(preview is not None, "planner unavailable or response failed validation")
        parent, = preview["steps"]
        require(parent["action"] == "segment" and not parent["engines"], "unsafe page route")
        regions = review(run_layout(layout_driver, page))
        print("Layout: 3 detected; 1 missed (filing note), supplied by simulated reviewer",
              file=diagnostics)
        pixels = page.tobytes()
        reviewed_page = dict(planner=cli, recognizer=recognizer, workers=workers,
                             page=1, width=page.width, height=page.height, pixels=pixels,
                             regions=regions, revcity_pin=revcity_pin)
        # Simulate the reviewer explicitly granting consent for this synthetic snapshot.
        # Keep the opt-in switch and the host-local permit out of the reviewed inputs.
        dispatch = dict(reviewed_page, enabled=True, permit=PagePermit(**reviewed_page))
        report = document.run_page(**dispatch)
        require(report is not None, "reviewed page was refused")
        check_report(report, page, pixels, regions, workers, diagnostics, revcity_pin=revcity_pin)
        if json_output:
            print(json.dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("layout_driver", type=Path)
    parser.add_argument("recognizer", type=Path)
    parser.add_argument("--vision", type=Path)
    parser.add_argument("--revcity")
    args = parser.parse_args()
    workers = {}
    if args.vision is not None:
        workers[host.VISION] = args.vision.resolve()
    revcity_pin = None
    if args.revcity is not None:
        if host.VISION not in workers:
            parser.error("this comparison requires both Vision and RevCity")
        # The shell wrapper supplies the physical runtime root. Preserve the
        # launcher spelling so the host can refuse aliases instead of fixing them.
        workers[host.REVCITY] = args.revcity
        revcity_pin = os.environ.get("INKROUTE_REVCITY_PIN")
    run(args.cli.resolve(), args.layout_driver.resolve(), args.recognizer.resolve(), workers,
        revcity_pin=revcity_pin, json_output=os.environ.get("INKROUTE_DOCUMENT_JSON") == "1")
