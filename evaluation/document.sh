#!/bin/bash
# Exercise a fixed synthetic page, never a caller-supplied document.
set -euo pipefail
runtime=${1:-}
if [[ -n $runtime ]]; then
  runtime=$(CDPATH='' cd -- "$runtime" && pwd -P)
  bash adapters/revcity/verify.sh "$runtime"
fi
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
# CI reuses the binaries it already built for the packaged contract suites.
planner=${INKROUTE_PLANNER_BIN:-$(nix build --no-update-lock-file --no-link --print-out-paths .)/bin/inkroute}
recognizer=${INKROUTE_RECOGNIZE_BIN:-$(nix build --no-update-lock-file --no-link --print-out-paths .#recognition)/bin/inkroute-recognize}
nix develop --no-update-lock-file --command cargo build --locked \
  --manifest-path tools/inkroute/Cargo.toml --target-dir "$out/target" --example evaluate
set -- "$planner" "$out/target/debug/examples/evaluate" "$recognizer"
# Real page preparation and planner; synthetic paired worker replies only.
INKROUTE_PLANNER_BIN="$1" INKROUTE_PREPARE_BIN="$2" \
  nix develop --no-update-lock-file .#document --command python3 -B -m unittest \
    consumer.test_compare_draft.NativeCompareTests
if [[ $(uname -s) == Darwin ]]; then
  bash adapters/vision/swiftc.sh -warnings-as-errors adapters/vision/{VisionWorker,main}.swift -o "$out/vision"
  set -- "$@" --vision "$out/vision"
fi
# Unassisted print uses the same binaries, but never the reviewed fixture labels.
nix develop --no-update-lock-file .#document --command python3 -B -m evaluation.draft "$@"
if [[ -n $runtime ]]; then
  set -- "$@" --revcity "$runtime/inkroute-revcity"
fi
nix develop --no-update-lock-file .#document --command python3 -B -m evaluation.document "$@"
