#!/usr/bin/env bash
# Run only the pinned synthetic handwriting probe. No page input or auto-pinning.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# != 1 || $1 != /* || -z ${INKROUTE_REVCITY_PIN:-} ]]; then
    echo 'Set INKROUTE_REVCITY_PIN and pass an absolute RevCity runtime path.' >&2
    exit 2
fi
python=$(nix develop --offline --no-update-lock-file .#revcity --command \
    python3.11 -IB -c 'import sys; print(sys.executable)')
nix develop --offline --no-update-lock-file . --command cargo build --locked \
    --manifest-path tools/inkroute/Cargo.toml --features local-recognition --example revcity_evidence
nix develop --offline --no-update-lock-file .#document --command python3 -B -c '
import sys
from evaluation.jev_fixtures import regions
sys.stdout.buffer.write(next(image.tobytes() for key, image, _ in regions() if key == "cursive_river"))
' | tools/inkroute/target/debug/examples/revcity_evidence \
    "${1%/}/inkroute-revcity" "$INKROUTE_REVCITY_PIN" "$python" "$(pwd -P)/adapters/revcity/runtime_pin.py"
