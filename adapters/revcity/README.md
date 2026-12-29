# RevCity: optional offline line worker

Experimental, **synthetic crops only**. The host supplies one upright, tightly
localized grayscale line through [adapter v1](../../tools/inkroute/SPEC.md).
No page detection, language selection, file arguments or model discovery. The
planner never invokes this worker. The default Nix package needs no Python,
Torch, model weights or Apple SDK.

## Provenance

David Ragnar Nelson (American Philosophical Society), [RevCity, Zenodo record
19238205](https://doi.org/10.5281/zenodo.19238205), Apache-2.0. The [model
card](https://zenodo.org/api/records/19238205/files/README.md/content) describes
an English handwriting recognizer trained on 18th-century material. The training
collection has separate terms. Neither the collection nor weights are bundled.

- `revcity_july_2025.mlmodel`, 16,156,526 bytes
- Zenodo MD5 `3b79fab68f094939540560abe85453be`
- Verified SHA-256 `b8553455110cc5b4ed871655ea3f1637030423c2a2b7c4c001b3b37a00c72f4b`

[Kraken 7.3](https://pypi.org/project/kraken/7.3/) declares Apache-2.0. The
wheel hashes in `macos-arm64.txt` pin the resolved PyPI dependencies, not the
interpreter or OS. Dependencies retain their own licenses; this is not a
redistribution clearance for a packaged environment.

## Provision outside the checkout

Use native arm64 CPython 3.11 on macOS 14+ (tested with 3.11.14). From the repo
root, prepare the wheels **once**, separately from recognition. Obtain the
unmodified model from the record above and set `MODEL` to its absolute path.
Keep the runtime directory private and do not move the venv after creation.

```sh
runtime=$(mktemp -d)
python3.11 -m venv "$runtime/venv"
py="$runtime/venv/bin/python"
cp adapters/revcity/{inkroute-revcity,worker.py,macos-arm64.txt} "$runtime/"
cp "${MODEL:?set MODEL to the separately obtained checkpoint}" "$runtime/revcity_july_2025.mlmodel"
"$py" -Im pip --isolated download --only-binary=:all: --require-hashes \
  -r "$runtime/macos-arm64.txt" -d "$runtime/wheels"
```

Install from that wheelhouse without an index. Do not relax hashes or build
from source on an unsupported platform.

```sh
"$py" -Im pip --isolated install --no-index --find-links "$runtime/wheels" \
  --only-binary=:all: --require-hashes -r "$runtime/macos-arm64.txt"
"$py" -Im pip check
bash adapters/revcity/check.sh "$runtime"
```

The local check needs the host Swift SDK, Snell Roundhand font and the Nix dev
shell. It renders a script font (not authentic handwriting) and sends **the
same bytes** to Vision and RevCity through the Rust host. It checks nonempty
candidates and RevCity's white-crop outcome, not spelling or accuracy. Hosted
CI runs only `python3 -B adapters/revcity/test_worker.py` for this adapter.

## Runtime boundary

Pin the absolute `$runtime/inkroute-revcity` executable. Its launcher requires
macOS `sandbox-exec` to deny network access to the Python process. This legacy
utility may not be available on future systems; there is no unrestricted retry.
It does not isolate local files or enforce a memory quota. Apply additional host
controls before considering real material. Python runs isolated (`-IB`), checks
installed versions and verifies the model before importing Kraken. The loader
receives a temporary copy of the verified bytes. Protect the launcher, lock,
venv and model together: version checks do not authenticate installed code.

The worker rejects crops wider than 64 times their height to bound resizing.
It treats the given crop as an already extracted baseline line, uses Kraken's
120-pixel grayscale transform with 16-pixel horizontal padding, and returns the
CPU model's decoded string without text correction. White crops return no text.
The `.mlmodel` is a Kraken VGSL checkpoint: coremltools may warn that native
Core ML prediction is unavailable. Inference here uses PyTorch, not Core ML.
Missing or changed weights and incompatible package pins return unavailable
(exit 3). The worker never fetches replacements or substitutes another engine.
