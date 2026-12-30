#!/bin/bash
# No document input, model installation or network inference.
set -euo pipefail
usage() { echo 'usage: bash evaluation/vlm.sh [--native-fonts] [--vision] [--transcribe | --show] [--qwen /absolute/runtime]' >&2; exit 2; }
args=()
if [[ ${1:-} == --native-fonts ]]; then args+=(--native-fonts); shift; fi
vision=false
if [[ ${1:-} == --vision ]]; then vision=true; shift; fi
if [[ ${1:-} == --show && ${2:-} != --qwen ]]; then usage; fi
if [[ ${1:-} == --transcribe || ${1:-} == --show ]]; then args+=("$1"); shift; fi
if [[ ${1:-} == --qwen && $# == 2 && $2 == /* ]]; then args+=(--qwen "$2"); shift 2; fi
[[ $# == 0 ]] || usage
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
if "$vision"; then
  bash adapters/vision/swiftc.sh -warnings-as-errors adapters/vision/{VisionWorker,main}.swift -o "$out/vision"
  args+=(--vision "$out/vision")
fi
package=$(nix build --no-update-lock-file --no-link --print-out-paths .#draft)
nix develop --no-update-lock-file . --command cargo build --locked \
  --manifest-path tools/inkroute/Cargo.toml --example vlm_reply
nix develop --no-update-lock-file .#document --command python3 -B -m evaluation.vlm \
  "$package/bin/inkroute" "$PWD/tools/inkroute/target/debug/examples/vlm_reply" ${args[@]+"${args[@]}"}
