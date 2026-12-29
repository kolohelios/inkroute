"""One synthetic page through the packaged planner, layout API and packaged OCR CLI."""

import argparse
import json
from pathlib import Path
import subprocess

from PIL import Image, ImageOps

from consumer import host
from evaluation.metrics import edits, normalize


# Simulate a reviewer labeling proposals in page order. These row intervals
# check layout; they must never be used as the OCR crops.
FIELDS = [
    ("title", "print", "PARISH REGISTER", 30, 145),
    ("date", "print", "17 April 1842", 146, 260),
    ("name", "unknown_line", "Nora Vale", 261, 370),
]
FAINT = [370, 386, 260, 65]  # Only the missed annotation has a manual box.


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def plan(cli, workers, regions):
    request = dict(version=1, page=1, available=list(workers), regions=regions)
    preview = host.preview(cli, request, enabled=True)
    require(preview is not None, "planner unavailable or response failed validation")
    return preview["steps"]


def run_image(binary, image, *args):
    return json.loads(subprocess.check_output(
        [binary, *map(str, args)], input=image.tobytes(), timeout=100))


def region(key, kind, bounds):
    # Exact conversion on this 1000 x 500 upright page, with no rounding.
    return dict(id=key, kind=kind, bbox=[v * s for v, s in zip(bounds, (10, 20, 10, 20))])


def review(layout):
    require(layout["status"] == "Scanned", "layout was incomplete")
    require(len(layout["lines"]) == len(FIELDS), "unexpected missing, split or extra line")
    regions = []
    for (key, kind, _, top, bottom), bounds in zip(FIELDS, layout["lines"]):
        _, y, _, h = bounds
        require(top <= y < y + h <= bottom, f"wrong order or merged line: {key}")
        regions.append(region(key, kind, bounds))
    x, y, w, h = FAINT
    require(any(a <= x and b <= y and x + w <= a + c and y + h <= b + d
                for a, b, c, d in layout["uncovered"]), "missed annotation not exposed")
    print("Layout: 3 detected; 1 missed (filing note), supplied by simulated reviewer")
    regions.append(region("filing", "print", FAINT))
    return regions


def digits(text):
    return "".join(ch for ch in text if ch.isdigit())


def run(cli, layout_driver, recognizer, workers):
    with Image.open(Path(__file__).with_name("register.png")) as page:
        require(page.mode == "L" and page.size == (1000, 500), "unexpected fixture geometry")
        parent, = plan(cli, workers, [region("page", "mixed", [0, 0, *page.size])])
        require(parent["action"] == "segment" and not parent["engines"], "unsafe page route")
        regions = review(run_image(layout_driver, page, *page.size))
        steps = plan(cli, workers, regions)
        truth = {key: text for key, _, text, _, _ in FIELDS}
        truth["filing"] = "Filed 1863"
        calls = []
        name_edits = []
        for step in steps:
            key = step["region"]["id"]
            if step["action"] == "manual":
                print(f"{key}: manual; missing {step['missing']}")
                continue
            require(step["action"] in ("recognize", "compare"), "unexpected line route")
            x, y, w, h = [v // s for v, s in zip(step["region"]["bbox"], (10, 20, 10, 20))]
            # Add white pixels, never expand into neighboring text. Comparisons
            # use the very same image, not engine-specific reference crops.
            crop = ImageOps.expand(page.crop((x, y, x + w, y + h)), 12, fill=255)
            for engine in step["engines"]:
                result = run_image(recognizer, crop, "--worker", workers[engine],
                                   "--width", crop.width, "--height", crop.height)
                calls.append((key, engine))
                require(result["status"] == "text", f"{key}/{engine}: {result['status']}")
                actual, expected = normalize(result["text"]), normalize(truth[key])
                distance = edits(expected, actual)
                print(f"{key} {engine}: {result['text']!r} ({distance} normalized edits)")
                if key == "name":
                    name_edits.append(distance)
                else:
                    # Real OCR may vary across macOS releases. Check content,
                    # not just nonempty output; never tolerate changed digits.
                    require(distance <= 1 and digits(actual) == digits(expected),
                            f"{key}: incorrect printed content")
        expected_calls = []
        if host.VISION in workers:
            expected_calls = [("title", host.VISION), ("date", host.VISION)]
            if host.REVCITY in workers:
                expected_calls.extend([("name", host.VISION), ("name", host.REVCITY)])
            expected_calls.append(("filing", host.VISION))
        require(calls == expected_calls, "substitution, omission or partial comparison")
        if name_edits:
            require(min(name_edits) <= 2, "neither candidate resembles the script name")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cli", type=Path)
    parser.add_argument("layout_driver", type=Path)
    parser.add_argument("recognizer", type=Path)
    parser.add_argument("--vision", type=Path)
    parser.add_argument("--revcity", type=Path)
    args = parser.parse_args()
    if args.revcity and not args.vision:
        parser.error("this comparison requires both Vision and RevCity")
    workers = {name: path.resolve() for name, path in
               [(host.VISION, args.vision), (host.REVCITY, args.revcity)] if path}
    run(args.cli.resolve(), args.layout_driver.resolve(), args.recognizer.resolve(), workers)
