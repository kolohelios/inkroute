#!/bin/bash
# From the checkout root, with the separately provisioned macOS arm64 runtime.
set -euo pipefail
root=$(cd "${1:?provide the external runtime directory}" && pwd -P)
shift
for name in inkroute-revcity revcity.sb worker.py macos-arm64.txt; do
  cmp "adapters/revcity/$name" "$root/$name"
done
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
xcrun swiftc adapters/vision/{VisionWorker,main}.swift -o "$out/inkroute-vision"
nix develop --no-update-lock-file --command cargo build --locked --manifest-path tools/inkroute/Cargo.toml \
  --target-dir "$out/target" --bin inkroute --example evaluate >&2
"$root/venv/bin/python" -B evaluation/run.py "${1:?choose development or held_out}" \
  "$out/target/debug" "$out/inkroute-vision" "$root/inkroute-revcity" "${@:2}"
