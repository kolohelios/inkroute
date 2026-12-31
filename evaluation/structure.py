"""Review-only overlays for synthetic structure fixtures."""

import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess

from PIL import Image, ImageDraw, ImageFont


COLORS = {"shape": "#ae3629", "ruled": "#265bb2", "texture": "#7344a6", "text": "#22704d"}
STYLES = {"print": "P", "cursive": "C", "unknown": "?"}
TIMEOUT = 10


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate detector JSON field")
        result[key] = value
    return result


def _validate(report, size):
    fields = {"version", "width", "height", "review_required", "truncated", "regions"}
    if not isinstance(report, dict) or report.keys() != fields:
        raise ValueError("invalid detector report fields")
    if (type(report["version"]) is not int or report["version"] != 1
            or type(report["width"]) is not int or type(report["height"]) is not int
            or (report["width"], report["height"]) != size
            or report["review_required"] is not True or type(report["truncated"]) is not bool):
        raise ValueError("invalid detector report header")
    regions = report["regions"]
    if not isinstance(regions, list) or len(regions) > 128:
        raise ValueError("invalid detector region list")
    for region in regions:
        if not isinstance(region, dict) or region.keys() != {"kind", "bounds", "style"}:
            raise ValueError("invalid detector region fields")
        if (not isinstance(region["kind"], str) or region["kind"] not in COLORS
                or not isinstance(region["style"], str) or region["style"] not in STYLES):
            raise ValueError("invalid detector region kind or style")
        if region["kind"] != "text" and region["style"] != "unknown":
            raise ValueError("style requires a text proposal")
        bounds = region["bounds"]
        if (not isinstance(bounds, list) or len(bounds) != 4
                or any(type(value) is not int for value in bounds)):
            raise ValueError("invalid detector region bounds")
        x, y, w, h = bounds
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > size[0] or y + h > size[1]:
            raise ValueError("detector region outside image or empty")
    return report


def _detect(detector: Path, image: Image.Image, *, connections=False, fields=False, mixed=False) -> dict:
    """Run the trusted detector with only a clean RGB PNG on stdin."""
    clean = Image.new("RGB", image.size)
    clean.paste(image.convert("RGB"))
    flags = [flag for flag, enabled in (("--connections", connections), ("--fields", fields),
                                        ("--mixed", mixed)) if enabled]
    with BytesIO() as png:
        clean.save(png, format="PNG")
        result = subprocess.run(
            [str(detector.resolve()), *flags],
            input=png.getvalue(), stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env={}, timeout=TIMEOUT, check=True,
        )
    if len(result.stdout) > 256 * 1024:
        raise ValueError("oversize structure reply")
    return json.loads(result.stdout.decode("utf-8"), object_pairs_hook=_unique_object)


def invoke(detector: Path, image: Image.Image) -> dict:
    return _validate(_detect(detector, image), image.size)


def overlay(image: Image.Image, report: dict) -> Image.Image:
    """Draw outlines and numbered style badges; append a legend below the source."""
    _validate(report, image.size)
    scale = min(3, 1 + image.width // 800)
    font = ImageFont.load_default(size=10 * scale)
    measure = ImageDraw.Draw(image)
    status = "Review required" + (" (truncated)" if report["truncated"] else "")
    styles = "Slant hints:  P print-like   C cursive-like   ? unknown"
    kind_widths = {kind: 20 * scale + round(measure.textlength(kind, font=font)) for kind in COLORS}
    width = max(image.width, 12 * scale + sum(kind_widths.values()),
                12 * scale + round(max(measure.textlength(s, font=font) for s in (status, styles))))
    panel_height = max(image.height, 14 * scale)
    canvas = Image.new("RGB", (width, panel_height + 52 * scale), "#f2f2f2")
    canvas.paste(image.convert("RGB"))
    draw = ImageDraw.Draw(canvas)
    badges = []
    occupied = [r["bounds"] for r in report["regions"]]
    bh = 14 * scale
    for number, region in enumerate(report["regions"], 1):
        x, y, w, h = region["bounds"]
        color = COLORS[region["kind"]]
        draw.rectangle((x, y, x + w - 1, y + h - 1), outline=color, width=min(scale, w, h))
        label = str(number) + (STYLES[region['style']] if region['kind'] == 'text' else '')
        badge_width = 6 * scale + round(draw.textlength(label, font=font))
        options = [(x - badge_width, y), (x, y - bh), (x + w, y), (x, y + h),
                   (x + w - badge_width, y - bh), (x + w - badge_width, y + h)]
        options = [(min(max(0, u), width - badge_width), min(max(0, v), panel_height - bh))
                   for u, v in options]

        def overlap(position):
            u, v = position
            return sum(max(0, min(u + badge_width, a + c) - max(u, a))
                       * max(0, min(v + bh, b + d) - max(v, b)) for a, b, c, d in occupied)

        bx, by = min(options, key=overlap)
        occupied.append((bx, by, badge_width, bh))
        badges.append((bx, by, badge_width, color, label))
    for x, y, w, color, label in badges:
        draw.rectangle((x, y, x + w - 1, y + 14 * scale - 1), fill=color)
        draw.text((x + 3 * scale, y + scale), label, fill="white", font=font)
    y = panel_height
    draw.text((6 * scale, y + 3 * scale), status, fill="black", font=font)
    x = 6 * scale
    for kind, color in COLORS.items():
        draw.rectangle((x, y + 22 * scale, x + 8 * scale, y + 30 * scale), fill=color)
        draw.text((x + 12 * scale, y + 19 * scale), kind, fill="black", font=font)
        x += kind_widths[kind]
    draw.text((6 * scale, y + 35 * scale), styles, fill="black", font=font)
    return canvas


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--detector", required=True, type=Path, help="trusted Rust example executable")
    parser.add_argument("--output", required=True, type=Path, help="new overlay directory")
    args = parser.parse_args(argv)
    from evaluation.structure_fixtures import fixtures

    counts = Counter()
    try:
        args.output.mkdir()
        for key, image in fixtures():
            if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
                raise ValueError("invalid synthetic fixture key")
            report = invoke(args.detector, image)
            annotated = overlay(image, report)
            with (args.output / f"{key}.png").open("xb") as file:
                annotated.save(file, format="PNG")
            counts["images"] += 1
            counts["truncated"] += report["truncated"]
            counts.update(region["kind"] for region in report["regions"])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    total = sum(counts[kind] for kind in COLORS)
    print(f"images={counts['images']} regions={total} truncated={counts['truncated']}",
          *(f"{kind}={counts[kind]}" for kind in COLORS))


if __name__ == "__main__":
    main()
