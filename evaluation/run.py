"""Generate only built-in synthetic pages; never accept external documents."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import subprocess

from metrics import alignment, partitions, replay, score


# The hand is the script font. Each volume also has a distinct print font.
GROUPS = [
    dict(split="development", volume="v1", hand="Apple Chancery.ttf", print_font="Arial.ttf",
         fields=[("name", "Mira Vale", "cursive_line", 0), ("date", "12 April 1830", "print", 0)]),
    dict(split="held_out", volume="v2", hand="SnellRoundhand.ttc", print_font="Times New Roman.ttf",
         fields=[("date", "3 November 1794", "cursive_line", 0), ("name", "Renée Oak", "print", 0)]),
    dict(split="held_out", volume="v3", hand="Brush Script.ttf", print_font="../Helvetica.ttc",
         fields=[("date", "21 May 1816", "print", 150), ("name", "Lena Brook", "cursive_line", 0)]),
]
ENGINES = ("apple_vision", "revcity")
WIDTH, HEIGHT = 800, 250
SLOTS = [(0, 10, WIDTH, 100), (0, 140, WIDTH, 100)]


def render(group):
    from PIL import Image, ImageDraw, ImageFont

    page = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(page)
    for (_, y, _, h), (_, text, label, gray) in zip(SLOTS, group["fields"], strict=True):
        name = group["hand"] if label == "cursive_line" else group["print_font"]
        path = Path("/System/Library/Fonts/Supplemental") / name
        font = ImageFont.truetype(str(path.resolve()), 52)
        origin = (24, y + h // 2)
        left, top, right, bottom = draw.textbbox(origin, text, font=font, anchor="lm")
        if not (0 <= left < right <= WIDTH and y <= top < bottom <= y + h):
            raise ValueError("synthetic field would be clipped")
        draw.text(origin, text, font=font, anchor="lm", fill=gray)
    return page


def baseline(pixels):
    # Frozen weak comparator, not a classifier shipped with the planner.
    return "print" if sum(p < 128 for p in pixels) >= len(pixels) * 0.04 else "cursive_line"


def route(cli, slot, label):
    x, y, w, h = slot
    bbox = [x * 10000 // WIDTH, y * 10000 // HEIGHT, w * 10000 // WIDTH, h * 10000 // HEIGHT]
    request = {"version": 1, "page": 1, "available": ENGINES,
               "regions": [{"id": "line", "kind": label, "bbox": bbox}]}
    plan = subprocess.check_output([cli, "plan"], input=json.dumps(request).encode())
    step, = json.loads(plan)["steps"]
    if step["action"] != "recognize":
        raise ValueError("benchmark expects a single-engine route")
    engine, = step["engines"]
    return engine


def attempt(driver, worker, pixels):
    # macOS time -l reports bytes. Use a fresh driver and worker for every sample.
    proc = subprocess.run(["/usr/bin/time", "-l", driver, str(WIDTH), "100", worker],
                          input=pixels, capture_output=True, check=True, timeout=110)
    record = json.loads(proc.stdout)
    rss = re.search(rb"(\d+)\s+maximum resident set size", proc.stderr)
    record["peak_rss_bytes"] = int(rss[1]) if rss else None
    return record


def evaluate(group, cli, driver, workers, times):
    page = render(group)
    detected = json.loads(subprocess.check_output(
        [driver, str(WIDTH), str(HEIGHT)], input=page.tobytes()))
    layout = alignment(SLOTS, detected["lines"])
    rows = []
    for slot, field, match in zip(SLOTS, group["fields"], layout["matches"], strict=True):
        name, truth, reviewed, _ = field
        x, y, w, h = slot
        pixels = page.crop((x, y, x + w, y + h)).tobytes()
        automatic = baseline(pixels)
        plans = {key: route(cli, slot, label) for key, label in
                 (("reviewed", reviewed), ("automatic", automatic))}
        attempts = {engine: attempt(driver, path, pixels) for engine, path in workers.items()}
        outcomes = replay(attempts, plans, match)
        key = f"{group['volume']}/{name}"
        rows.append(dict(id=key, field=name, truth=truth, reviewed=reviewed, automatic=automatic,
                         crop_sha256=hashlib.sha256(pixels).hexdigest(), planned=plans,
                         outcomes=outcomes, review_seconds=times.get(key)))
    return {"fixture": group, "detected": detected, "layout": layout, "rows": rows}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("split", choices=["development", "held_out"])
    parser.add_argument("bin_dir", type=Path)
    parser.add_argument("vision", type=Path)
    parser.add_argument("revcity", type=Path)
    parser.add_argument("--review-times", type=Path)
    args = parser.parse_args()
    groups = partitions(GROUPS)[args.split]
    times = json.loads(args.review_times.read_text()) if args.review_times else {}
    ids = {f"{group['volume']}/{field[0]}" for group in groups for field in group["fields"]}
    if not isinstance(times, dict) or times.keys() - ids or any(
            type(t) not in (int, float) or not math.isfinite(t) or t < 0 for t in times.values()):
        raise ValueError("expected nonnegative seconds by selected field ID")
    workers = {"apple_vision": args.vision.resolve(), "revcity": args.revcity.resolve()}
    pages = [evaluate(group, args.bin_dir / "inkroute", args.bin_dir / "examples/evaluate",
                      workers, times) for group in groups]
    rows = [row for page in pages for row in page["rows"]]
    scores = {key: score(rows, key) for key in (*ENGINES, "reviewed", "automatic", "layout_gated")}
    print(json.dumps(dict(protocol="synthetic-lines-v1", split=args.split,
                          macos=platform.mac_ver()[0], machine=platform.machine(),
                          pages=pages, scores=scores,
                          label_disagreements=sum(r["reviewed"] != r["automatic"] for r in rows),
                          review_seconds=sum(times.values()) if len(times) == len(rows) else None),
                     ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
