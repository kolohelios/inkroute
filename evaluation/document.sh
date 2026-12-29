#!/bin/bash
# Exercise a fixed synthetic page, never a caller-supplied document.
set -euo pipefail
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
package=$(nix build --no-update-lock-file --no-link --print-out-paths .)
nix develop --no-update-lock-file --command cargo build --locked \
  --manifest-path tools/inkroute/Cargo.toml --target-dir "$out/target" --example evaluate
runtime=${1:-}
set -- "$package/bin/inkroute" "$out/target/debug/examples/evaluate"
if [[ $(uname -s) == Darwin ]]; then
  xcrun swiftc -warnings-as-errors adapters/vision/{VisionWorker,main}.swift -o "$out/vision"
  set -- "$@" --vision "$out/vision"
fi
if [[ -n $runtime ]]; then
  for name in inkroute-revcity worker.py macos-arm64.txt; do
    cmp "adapters/revcity/$name" "$runtime/$name"
  done
  set -- "$@" --revcity "$runtime/inkroute-revcity"
fi
nix develop --no-update-lock-file .#document --command python3 -B -m evaluation.document "$@"
