#!/bin/bash
# Run the synthetic page demo from the Inkroute root.
set -euo pipefail

fail() { echo "$*" >&2; exit 2; }
case "$#:${1:-}" in
  0:) native=true ;;
  1:--layout-only) native=false ;;
  *) fail 'usage: bash evaluation/demo.sh [--layout-only]' ;;
esac

if "$native"; then
  [[ $(uname -s) == Darwin ]] || fail 'Vision requires macOS; use --layout-only instead'
  [[ -x /usr/bin/xcrun ]] || fail 'Vision requires xcrun and the macOS SDK'
fi
command -v nix >/dev/null || fail 'Nix is required for the document development shell'

binary=${INKROUTE_DRAFT_BIN:-}
if [[ -z $binary ]]; then
  out=$(nix build --no-update-lock-file --no-link --print-out-paths .#draft)
  binary=$out/bin/inkroute
fi
[[ -f $binary && -x $binary ]] || fail "Draft binary is not executable: $binary"
set -- "$binary"

if "$native"; then
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  bash adapters/vision/swiftc.sh -warnings-as-errors adapters/vision/{VisionWorker,main}.swift -o "$tmp/vision" ||
    fail 'Could not compile the Vision worker; check the Swift toolchain and macOS SDK'
  set -- "$@" --vision "$tmp/vision"
fi

nix develop --no-update-lock-file .#document --command python3 -B -m evaluation.demo "$@"
