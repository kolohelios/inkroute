# RevCity: optional offline line worker

Experimental, **synthetic crops only; no approval for research use or real
material**. The host supplies one upright, tightly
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

From a trusted checkout root on native arm64 macOS, enter
`nix develop --no-update-lock-file .#revcity` for Nix CPython 3.11 (tested with 3.11.14). No RevCity coverage is claimed for
Intel, Rosetta or other macOS configurations. Obtain the unmodified model
separately and set `MODEL` to its absolute path. Set `GCROOT` to a new absolute
path in a durable user-controlled directory outside the checkout and runtime.
The venv interpreter must be a symlink resolving to the native Nix store
CPython executable, not a copy or another Python build. The user must keep the
GC root for as long as the venv is in use; the venv symlink alone is not a root.

Create both directories outside the checkout. Keep the mode-0700 runtime
exclusively for the launcher, profile, worker, lock, checkpoint and venv. The
profile allows reads across that tree: no wheelhouse, source checkout, documents,
credentials or unrelated files belong there. Do not move the venv after creation.

```sh
umask 077
runtime=$(mktemp -d)
wheelhouse=$(mktemp -d)
python3.11 -m venv --symlinks "$runtime/venv"
py="$runtime/venv/bin/python"
interp=$(/bin/realpath "$py")
nix-store --add-root "${GCROOT:?set a durable absolute GC root path}" \
  --realise "${interp%/bin/python3.11}"
cp adapters/revcity/inkroute-revcity adapters/revcity/revcity.sb \
  adapters/revcity/worker.py adapters/revcity/macos-arm64.txt "$runtime/"
cp "${MODEL:?set MODEL to the separately obtained checkpoint}" "$runtime/revcity_july_2025.mlmodel"
"$py" -Im pip --isolated download --only-binary=:all: --require-hashes \
  -r "$runtime/macos-arm64.txt" -d "$wheelhouse"
```

Install from the separate wheelhouse without an index. Do not relax hashes or
build from source on an unsupported platform. The wheelhouse is not used at run time.

```sh
"$py" -Im pip --isolated install --no-index --find-links "$wheelhouse" \
  --only-binary=:all: --require-hashes -r "$runtime/macos-arm64.txt"
"$py" -Im pip check
```

## Record and verify a runtime pin

After provisioning, stop anything that might change the runtime. From the
trusted checkout root, use the absolute physical runtime path (for example,
`runtime=$(cd "$runtime" && pwd -P)`). Run the checker with Nix Python, not
with Python from the runtime being inspected:

```sh
nix develop --no-update-lock-file .#revcity --command python3.11 -IB \
  adapters/revcity/runtime_pin.py inspect "$runtime"
```

Only record the printed digest after independently trusting the initial
provisioning and its inputs. `inspect` records what is present; it does not
authenticate the initial venv. Save the digest as one line in a trusted file
**outside both the runtime and checkout**, with write access controlled
separately from the runtime. Keep the checkout, pin file, runtime, their
path ancestors, and the Nix installation trusted; keep the runtime unchanged
through the run. On subsequent runs, set `PIN_FILE` to the absolute path to
the separately stored digest, then verify and export it:

```sh
IFS= read -r pin < "${PIN_FILE:?set the trusted pin file path}" &&
  nix develop --no-update-lock-file .#revcity --command python3.11 -IB \
    adapters/revcity/runtime_pin.py verify "$runtime" "$pin" &&
  export INKROUTE_REVCITY_PIN="$pin"
```

The adapter smoke check and both model-backed evaluation scripts require this
variable and verify once at startup, before using the runtime. Running the
document smoke test without a runtime needs no pin. The check compares the
launcher, Seatbelt profile, worker and dependency lock against the checkout,
checks the published model hash and verifies the runtime tree and Nix Python
executable against the recorded pin. It does not cover the rest of the Nix
closure, the OS, ACLs or extended attributes, and it is not a filesystem
snapshot. It is not a per-launch check or required by the raw CLI. Failures
stop the smoke run, without fallback or automatic re-pinning. Investigate a
mismatch; record a new pin only after deliberate, trusted reprovisioning.

## Synthetic checks

From the checkout root (no checkpoint needed for these canaries):

```sh
python3 -B adapters/revcity/test_worker.py
nix develop .#revcity --command python3.11 -B adapters/revcity/test_runtime_pin.py
nix develop .#revcity --command python3.11 -B adapters/revcity/test_confinement.py
nix develop --command cargo test --locked --manifest-path tools/inkroute/Cargo.toml --test adapter
```

The native arm64 confinement canary checks refusal for a missing or changed
profile and missing or invalid scratch. It checks resource limits, allows
scratch writes, and tests denial of sibling access (including via a scratch
symlink), runtime writes and loopback bind. The Rust adapter test covers
scratch cleanup on success, timeout and cancellation on macOS and withholds
text on cleanup failure. These are contract checks, not proof of containment.
Hosted CI runs the portable worker and runtime pin suites plus the confinement
canary on macOS; it never installs the model.

With the provisioned runtime and exported pin,
`bash adapters/revcity/check.sh "$runtime"` also needs the host Swift SDK,
Snell Roundhand font and the Nix dev shell. It
sends **the same script-font pixels** to Vision and RevCity through Rust. It
checks nonempty candidates and RevCity's white-crop outcome, not spelling or
accuracy.

## Measuring memory

With the separately verified pin exported, run the launcher directly on four
fixed synthetic patterns. This intentionally exercises the worker's full range,
not the narrower reviewed-page policy. Allow several GiB of free memory.

```sh
nix develop .#revcity --command python3.11 -IB adapters/revcity/measure.py "$runtime"
```

On one Apple Silicon Mac, the 2048×2048, 8192×512 and 16384×256 inputs each
contained 4,194,304 pixels but used about 565, 966 and 2,243 MiB respectively
of peak RSS. Kraken normalizes to a fixed height, so wider lines produce longer
sequences. These are individual Darwin `wait4` observations, **not** upper
bounds or totals across processes. The [reviewed-page host](../../consumer/README.md)
therefore rejects padded aspect ratios over 16:1 and permits only one RevCity
attempt at a time per process. Neither restriction applies to a raw worker call.

## Runtime boundary

Pin the absolute `$runtime/inkroute-revcity` and its external sibling
`revcity.sb` as a matched pair from the same revision. Independently of the
smoke test preflight, the launcher checks the profile against its pinned
SHA-256 and passes the verified contents directly to Seatbelt. Protect the
pair and the runtime against replacement or modification through launch;
version checks do not authenticate installed code.

The launcher requires macOS `sandbox-exec` and the external Seatbelt profile;
there is no unrestricted retry if the legacy utility or profile is unavailable.
The profile denies network and process fork, allows execution of the resolved
Nix Python, permits reads of the dedicated runtime, interpreter and selected
system/library paths, and confines filesystem writes to scratch without
allowing executable mappings from it. Python runs with `-IB`, checks installed
versions and verifies the model before importing Kraken. The loader receives a
temporary copy of the verified bytes in scratch.

Rust starts the worker with `--inkroute-worker-v1`, private stdin/stdout pipes,
discarded stderr, cwd `/` and a cleared environment except for its per-call
`INKROUTE_SCRATCH` on macOS. The launcher requires that scratch directory to be
canonical, empty, caller-owned, mode 0700 and separate from the runtime; it
sets cwd, `HOME` and `TMPDIR` there. Requests carry pixels, not file paths.
Rust checks its wall-clock deadline and cancellation during nonblocking I/O,
kills the worker process group, reaps its leader and attempts scratch removal
on normal cleanup. The local smoke test uses a 90-second wall deadline.

Launcher ceilings are 85 CPU seconds, no core dumps, 128 open descriptors and
32 MiB per file. Input is capped at 4,194,304 pixels and the reply at 64 KiB;
PyTorch inference requests one compute thread. These are not memory, aggregate
scratch, or concurrency quotas. A hard kill of the host (e.g. `SIGKILL`) skips
in-process cleanup and can leave a worker or scratch behind. Before any real
material could be considered, independently reviewed host controls would need
hard-kill-safe supervision/descendant containment, scratch recovery, and
memory, disk and concurrency limits. This remains synthetic only; passing the
canaries does not grant research approval.

The worker rejects crops wider than 64 times their height to bound resizing.
It treats the given crop as an already extracted baseline line, uses Kraken's
120-pixel grayscale transform with 16-pixel horizontal padding, and returns the
CPU model's decoded string without text correction. White crops return no text.
The `.mlmodel` is a Kraken VGSL checkpoint: coremltools may warn that native
Core ML prediction is unavailable. Inference here uses PyTorch, not Core ML.
Missing or changed weights and incompatible package pins return unavailable
(exit 3). The worker never fetches replacements or substitutes another engine.
