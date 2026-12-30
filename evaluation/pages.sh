#!/bin/bash
# Synthetic pages only; no supplied image or reference data.
set -euo pipefail
suite=pages
case ${1:-} in
  --pen) suite=pen; shift ;;
  --skew) suite=skew; shift ;;
  --paragraphs) suite=paragraphs; shift ;;
  --field-pairs) suite=field_pairs; shift ;;
  --side-fields) suite=side_fields; shift ;;
esac
recovery=false
if [[ $suite == side_fields && ${1:-} == --allow-missing-value ]]; then
  recovery=true
  shift
fi
case "$#:${1:-}" in
  0:) native=false ;;
  1:--vision) native=true ;;
  *) echo 'usage: bash evaluation/pages.sh [--pen|--skew|--paragraphs|--field-pairs|--side-fields [--allow-missing-value]] [--vision]' >&2; exit 2 ;;
esac
if "$native" && [[ $(uname -s) != Darwin ]]; then
  echo 'Vision benchmark requires macOS and the native SDK' >&2
  exit 2
fi
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
binary=${INKROUTE_DRAFT_BIN:-$(nix build --no-update-lock-file --no-link --print-out-paths .#draft)/bin/inkroute}
set -- "$binary"
module=evaluation.pages
case $suite in
  pen) set -- "$@" --pen ;;
  skew) module=evaluation.skew ;;
  paragraphs) module=evaluation.paragraphs ;;
  field_pairs) module=evaluation.field_pairs ;;
  side_fields) module=evaluation.side_fields ;;
esac
if "$recovery"; then
  set -- "$@" --allow-missing-value
fi
if "$native"; then
  bash adapters/vision/swiftc.sh -warnings-as-errors adapters/vision/{VisionWorker,main}.swift -o "$out/vision"
  set -- "$@" --vision "$out/vision"
fi
nix develop --no-update-lock-file .#document --command python3 -B -m "$module" "$@"
