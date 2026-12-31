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

Rebuild the guard from trusted source and freshly provision the matching
runtime; do not rename or reuse the old guard or reuse its pin. Create both
directories outside the checkout. Keep the mode-0700 runtime exclusively for
the launcher, native guard, profile, worker, dependency lock,
checkpoint and venv. The profile allows reads across that tree: no wheelhouse,
source checkout, documents, credentials or unrelated files belong there. Do not
move the venv after creation.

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
/usr/bin/xcrun --sdk macosx clang -std=c11 -Wall -Wextra -Werror -O2 \
  adapters/revcity/guard.c -o "$runtime/inkroute-guard-v2"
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

## Optional single-line evidence

The [alternatives walkthrough](../../evaluation/ALTERNATIVES.md) uses a separate
worker flag to export bounded CTC emissions to Rust. The existing v1 flag and
JSON reply are unchanged. **The worker file has changed**: the current verifier
requires a matching installation even for ordinary v1 calls. Keep any older
runtime with its original trusted checkout. For this version provision a fresh
external runtime and independently record its pin. Do not refresh an existing
pin merely to get past verification.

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
variable and verify at startup, before using the runtime. The reviewed-page
[document host](../../consumer/README.md) additionally verifies immediately
before and after each dispatched RevCity attempt, discarding the whole page
on a failed check. It takes the expected digest as an explicit argument; the
smoke driver reads the variable on the caller's behalf. Running the
document smoke test without a runtime needs no pin. The check compares the
launcher, Seatbelt profile, worker and dependency lock against the checkout,
checks the published model hash and verifies the runtime tree and Nix Python
executable against the recorded pin. The installed `inkroute-guard-v2` must be
a regular executable at the runtime root. Its binary is pinned from trusted
initial provisioning, not compared to source. Record a fresh trusted pin after
provisioning. The pin does
not cover the rest of the Nix closure, the OS, ACLs or extended attributes,
and it is not a filesystem snapshot. The raw CLI and Rust transport do not
check the installation digest themselves. Failures
stop the smoke run, without fallback or automatic re-pinning. Investigate a
mismatch; record a new pin only after deliberate, trusted reprovisioning.

## Synthetic checks

From the checkout root (no real checkpoint needed for these canaries):

```sh
python3 -B adapters/revcity/test_worker.py
nix develop .#revcity --command python3.11 -B adapters/revcity/test_runtime_pin.py
recognizer=$(nix build --no-link --print-out-paths .#recognition)/bin/inkroute-recognize
nix develop .#revcity --command env INKROUTE_RECOGNIZE_TEST_BIN="$recognizer" \
  python3.11 -IB adapters/revcity/test_guard.py
nix develop .#revcity --command python3.11 -B adapters/revcity/test_confinement.py
nix develop --command cargo test --locked --manifest-path tools/inkroute/Cargo.toml --test adapter
```

The native arm64 confinement canary checks launcher refusals and resource
limits with a synthetic checkpoint: the staged file is readable but not
writable, other scratch writes are denied, and sibling access (including via a
runtime symlink), runtime writes and loopback bind are denied. The guard suite
uses synthetic stand-ins to check wall and RSS refusals, exit-status forwarding,
lock retention during interrupted staging, and cleanup
after host-only death or separate SIGKILLs to the host and outer guard with
the inner reaper left alive. Supplying the packaged CLI as above
also exercises timeout and forced CLI death during an admitted attempt. Both
`test_guard.py` and
`test_confinement.py` are required on macOS CI; the portable worker and runtime
pin suites need no model either. The Rust adapter test covers scratch cleanup
on success, timeout and cancellation on macOS and withholding text on cleanup
failure. These checks are not proof of containment.

With the provisioned runtime and exported pin,
`bash adapters/revcity/check.sh "$runtime"` also needs the host Swift SDK,
Snell Roundhand font and the Nix dev shell. It
sends **the same script-font pixels** to Vision and RevCity through Rust. It
checks nonempty candidates and RevCity's white-crop outcome, not spelling or
accuracy.

## Measuring memory

With the separately verified pin exported, run the guarded launcher on fixed
synthetic patterns from square through 16:1, plus a 64:1 stress case that
reports exit 5 as a guard RSS refusal. These are fresh invocations, not a
workload benchmark.

```sh
nix develop .#revcity --command python3.11 -IB adapters/revcity/measure.py "$runtime"
```

Historical, pre-guard observations on one Apple Silicon Mac: the 2048×2048,
8192×512 and 16384×256 inputs each contained 4,194,304 pixels and used about
565, 966 and 2,243 MiB respectively of peak RSS. Kraken normalizes to a fixed
height, so wider lines produce longer sequences. These Darwin `wait4`
observations are neither upper bounds nor process-tree totals. Separately,
the [reviewed-page host](../../consumer/README.md) rejects padded aspect ratios
over 16:1 and allows one RevCity attempt at a time per host process; those
host rules do not apply to direct launcher calls.

## Runtime boundary

Keep the Bash launcher, `revcity.sb`, native guard and worker from the same
revision. The launcher verifies the profile's pinned SHA-256 and `exec`s the
installed `inkroute-guard-v2` with the source checkpoint path and fixed
`/usr/bin/sandbox-exec` invocation using the verified inline profile. There is
no unrestricted retry or runtime switch to bypass the guard. Protect the
runtime against replacement or modification through launch.

Rust starts the launcher with `--inkroute-worker-v1`, private stdin/stdout
pipes, discarded stderr, cwd `/` and a cleared environment except for macOS
`INKROUTE_SCRATCH` and `INKROUTE_HOST_PID` (the decimal PID of the calling
process). The PID must be greater than 1 and identify the actual direct parent;
a direct harness must supply its own PID and remain the parent. The launcher
requires fresh, canonical, empty, caller-owned mode-0700 scratch outside the
runtime and sets cwd, `HOME` and `TMPDIR` there. The native outer guard validates
the host PID, then forks one inner reaper from the same single-threaded program
before opening, locking or staging the checkpoint. The outer closes its stdio,
monitors the original Rust host (including zombie state), and normally waits
for the inner and forwards its exact normal exit status, including 5. On host
loss it exits promptly so the inner sees the outer become a zombie or sees
reparenting. There is no detachment: both guards and the sandboxed worker stay
in the Rust-owned process group.

The inner validates private scratch/cwd and checks both the host and its
original outer parent (PID saved before the fork) throughout staging and
inference. A stopped outer does not prevent detection of host loss. It alone opens the regular source checkpoint without following a
final symlink and holds an exclusive nonblocking `flock` until exit: one
cooperating attempt per source inode, not per digest or across copies. It alone
creates one new mode-0400 `revcity_july_2025.mlmodel` at the scratch root;
accepted source size is 1–16,156,526 bytes (including synthetic stand-ins).
It spawns the sandboxed worker as its direct child with inherited stdio and
environment. Python runs with `-IB`, checks package
versions and verifies the staged file's exact size and digest before importing
Kraken, then loads it from cwd. Imports and inference use the read-only profile:
no writes even to scratch, no executable mappings from scratch, no network
or fork. Reads are limited to scratch, the dedicated runtime, interpreter and
selected system/library paths. Requests carry pixels, not file paths.

The inner enforces an independent monotonic 90-second wall deadline covering staging
and supervision; Rust also enforces its caller-supplied deadline and cancellation
(the smoke test uses 90 seconds). The guard checks direct-child RSS against
1280 MiB about every 20 ms and also checks peak RSS after exit via Darwin
`wait4`. Darwin can stop reporting task data before exit is observable, so
the guard tolerates five consecutive missing samples while waiting for a new
sample or a confirmed exit. Its RSS rejection exits 5, which Rust maps to
`failed`, not a candidate.
This is not a hard memory boundary or a process-tree limit: allocation can spike
between checks or trigger system pressure before rejection. Invalid parent PID
and lock contention are unavailable (exit 3). The guard preserves normal
worker exits unless it rejects the attempt; monitor and cleanup failures return
exit 1. The launcher applies
an inherited, per-process 85-CPU-second ceiling (not elapsed time or an aggregate
budget), no core dumps, 128 open descriptors and 32 MiB per file. Input is capped
at 4,194,304 pixels, reply at 64 KiB, and PyTorch requests one compute thread.
There is no aggregate disk or cross-runtime concurrency quota.

On normal exit or rejection, the inner reaps any sandbox child and unlinks
its staged file; the live host owns scratch removal. On observed host or outer
guard loss, the surviving inner kills only its own unreaped sandbox child if still
running, reaps it, unlinks the stage, and checks the scratch directory's
identity before attempting to remove it only if empty. A parent lookup can fail
before reparenting becomes visible. An inconclusive lookup at cleanup forces
failure and the same empty-directory removal attempt, even if the host is still
alive. Recovery requires the inner to have started and to survive; earlier
failures may leave empty scratch.

On cancellation or timeout, Rust still kills the worker process group, reaps
its leader and attempts scratch removal. The system, not Rust, must reap any
orphaned descendants; lingering zombies can prevent group confirmation, and
Rust withholds candidates on cleanup failure. Loss of the inner along with the
host or outer, loss of the process group, system loss, or cleanup failure can
leave scratch behind. There is no sweep: remove only known abandoned scratch
after confirming the attempt is no longer running.

The worker rejects crops wider than 64 times their height to bound resizing.
It treats the given crop as an already extracted baseline line, uses Kraken's
120-pixel grayscale transform with 16-pixel horizontal padding, and returns the
CPU model's decoded string without text correction. White crops return no text.
The `.mlmodel` is a Kraken VGSL checkpoint: coremltools may warn that native
Core ML prediction is unavailable. Inference here uses PyTorch, not Core ML.
Missing or changed weights and incompatible package pins return unavailable
(exit 3). The worker never fetches replacements or substitutes another engine.
