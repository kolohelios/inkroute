#!/bin/bash
# Run from the repository root, outside the Nix shell so xcrun uses the host SDK.
set -euo pipefail
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
export INKROUTE_VISION_TEST_DIR
INKROUTE_VISION_TEST_DIR=$(cd "$out" && pwd -P)
(
  cd adapters/vision
  xcrun swiftc -warnings-as-errors VisionWorker.swift main.swift -o "$INKROUTE_VISION_TEST_DIR/inkroute-vision"
  xcrun swiftc -warnings-as-errors VisionWorker.swift Synthetic.swift -o "$INKROUTE_VISION_TEST_DIR/synthetic"
)
"$out/synthetic" > "$out/pixels"
nix develop --no-update-lock-file --command cargo test --locked \
  --manifest-path tools/inkroute/Cargo.toml --test vision -- --ignored
