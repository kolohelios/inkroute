#!/bin/bash
# Explicit local smoke test only; never fetch weights or install dependencies.
set -euo pipefail
root=$(cd "${1:?provide the external runtime directory}" && pwd -P)
for name in inkroute-revcity revcity.sb worker.py macos-arm64.txt; do
  cmp "adapters/revcity/$name" "$root/$name"
done
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
export INKROUTE_LINE_TEST_DIR
INKROUTE_LINE_TEST_DIR=$(cd "$out" && pwd -P)
export INKROUTE_REVCITY="$root/inkroute-revcity"
xcrun swiftc adapters/vision/{VisionWorker,main}.swift -o "$out/inkroute-vision"
"$root/venv/bin/python" -IB - > "$out/line" <<'PY'
import sys
from PIL import Image, ImageDraw, ImageFont

image = Image.new("L", (640, 104), 255)
font = ImageFont.truetype("/System/Library/Fonts/Supplemental/SnellRoundhand.ttc", 57)
ImageDraw.Draw(image).text((12, 5), "November the third", font=font, fill=0)
sys.stdout.buffer.write(image.tobytes())
PY
nix develop --no-update-lock-file --command cargo test --locked \
  --manifest-path tools/inkroute/Cargo.toml --test revcity -- --ignored
