#!/bin/bash
# Run from the repository root, with or without the Nix shell.
set -euo pipefail
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
export INKROUTE_VISION_TEST_DIR
INKROUTE_VISION_TEST_DIR=$(cd "$out" && pwd -P)
(
  cd adapters/vision
  bash swiftc.sh -warnings-as-errors VisionWorker.swift main.swift -o "$INKROUTE_VISION_TEST_DIR/inkroute-vision"
  bash swiftc.sh -warnings-as-errors VisionWorker.swift Synthetic.swift -o "$INKROUTE_VISION_TEST_DIR/synthetic"
)
"$out/synthetic" > "$out/pixels"
nix develop --no-update-lock-file --command cargo test --locked \
  --manifest-path tools/inkroute/Cargo.toml --test vision -- --ignored
