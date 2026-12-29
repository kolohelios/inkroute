#!/bin/bash
# From the trusted checkout root, before using a provisioned runtime.
set -euo pipefail
root=${1:?provide the absolute external runtime directory}
pin=${INKROUTE_REVCITY_PIN:?set INKROUTE_REVCITY_PIN from the separate trusted runtime pin}
nix develop --no-update-lock-file .#revcity --command python3.11 -IB \
  adapters/revcity/runtime_pin.py verify "$root" "$pin" || {
  status=$?
  echo 'RevCity runtime verification failed; see adapters/revcity/README.md.' >&2
  exit "$status"
}
