# Experimental local recognition

`inkroute-recognize` is opt-in via the `local-recognition` Cargo feature or
`nix build .#recognition` on macOS arm64 and x86_64 Linux. The default package
does not install it, and `inkroute plan` never invokes it.

```sh
# crop.gray contains exactly 128 * 32 raw grayscale bytes.
inkroute-recognize --worker /absolute/path/to/trusted-worker \
  --width 128 --height 32 --timeout-ms 5000 < crop.gray
```

Flags may appear in any order, once each. Width and height are positive
unsigned 32-bit decimal integers, with at most 4,194,304 pixels in total.
Stdin must be exactly width × height upright, tightly packed 8-bit grayscale
bytes (top row first, 0 is black), followed by EOF. The timeout is optional,
1–90,000 ms (default 90,000 ms), and applies to worker transport, not stdin
validation. Invalid input is rejected before any worker runs. The CLI uses
only the host-pinned worker path, with no discovery. The
[v1 worker contract](SPEC.md#experimental-adapter-v1-rust-library-only-linux-and-macos)
defines executable requirements and launch behavior.

A host that spawns the CLI directly can also pass `--parent-pid PID` (its
own decimal PID, greater than 1). A mismatch before input is rejected with
exit 2. During input and recognition the CLI samples its actual parent about
every 10 ms. Observed loss cancels active work and exits 1 (`parent_lost`)
without returning a candidate. This watches the **direct** parent only: do
not insert a persistent shell or wrapper. To cancel by ending a dedicated
parent, leave the CLI alive to clean up. `--parent-pid` works as before when
used alone.

The optional valueless `--cancel-on-disconnect` requires `--parent-pid` and
pipe/FIFO stdout (otherwise exit 2). Give the CLI a private stdout pipe and
keep the sole read end in the supervising host; do not duplicate, inherit or
hand off readers. To signal cancellation on revocation or a host deadline,
close that read end and close stdin. Closing stdin alone is not a disconnect.
The CLI checks for disconnect even while stdin or a worker is stalled. When
it observes disconnect, it requests worker cancellation if active and exits 1
with `inkroute-recognize: disconnected` on stderr and no stdout reply.

These are cooperative host signals, not human consent or atomic publication:
parent loss or disconnect can race the final write, and neither recalls bytes
already delivered. Drain output promptly while connected; there is no
output-write timeout. Discard stale or cancelled results independently.

Exit 0 writes exactly one newline-terminated JSON object, for example
`{"version":1,"status":"text","text":"Example"}`. Text is returned verbatim.
All other statuses have `"text":null`: `no_text` (empty worker reply text),
`unavailable` (including a missing executable), `timeout`, `malformed`,
`truncated`, `failed`, and `cancelled` (transport status, not parent loss or
disconnect).
Exit 2 means invalid invocation or crop; exit 1 means CLI I/O or supervision
failure. Both
use a fixed, non-sensitive diagnostic on stderr. Discard stdout on every
nonzero exit, including write failure, which may leave partial output.

The host manages consent, the trusted worker path and source mapping, and
rechecks consent and review state before presentation or separately approved
persistence. Set the host deadline longer than the worker timeout. A live
CLI kills the worker process group on timeout or cancellation; allow time
for that cleanup before escalating. A hard kill can bypass Rust cleanup
and does not guarantee worker termination. The optional RevCity
launcher execs `inkroute-guard-v2`, whose outer guard exits on CLI loss. If the
inner reaper survives CLI or outer-guard death, it can kill and reap its own
sandbox child, unlink the staged checkpoint and attempt identity-checked,
empty-only scratch removal. This does not cover loss of the inner as well or
of the whole process group; there is no sweep.

Rebuild the guard from trusted source, freshly provision the matching runtime
and record a fresh pin for model-backed checks; see the
[RevCity instructions](../../adapters/revcity/README.md#provision-outside-the-checkout).
The CLI transport is not a sandbox, and guard RSS checks are not a hard memory
boundary. Recognition remains synthetic-only, not approved for private or
research material.

## Experimental page executor (Rust library only)

`Crop::preflight_page` takes a v1 planner **request** from a trusted host,
not instructions to execute an arbitrary plan. It shares `inkroute plan`'s
validator and routing rules. It checks all dispatchable crops and the 32-attempt
limit before returning a schedule bound to the borrowed pixels. Missing engines
leave the step manual; comparisons count twice. Inspect `PreparedPage::plan()`
to bind the review and baseline all planned workers, including RevCity even if
its padded aspect ratio will prevent dispatch.

After authorization, `PreparedPage::execute` consumes the schedule. It builds
one inward-rounded crop at a time with a 12-pixel white border and calls the
host's provenance function once, before the first attempt. Both comparison
engines see the same frame. `Outcome::AspectLimit` occupies the RevCity slot
above 16:1 without invoking its callback. Other per-attempt results, including
worker failures, stay in order without retries or selection. A stale checkpoint
or callback error discards the whole return value, not just the current line.

The schedule is **not** a one-shot grant. Callbacks must guard launch and I/O,
handle active cancellation, enforce runtime verification and admission, and
withhold provisional results. The packaged draft uses the grant and local
supervisor below. The [Python host](../../consumer/document.py) is a separate
reference implementation.

### One-shot scheduled-page grant (`local-recognition`)

A trusted host can move a prepared schedule into `PageGrant::new` along with
its worker paths and optional RevCity pin. The configured engine set must
match the request, even for unused engines. Paths must be absolute and
lexically normalized. A scheduled RevCity attempt requires a 64-hex-digit
pin. The grant owns those inputs, borrows the exact page pixels and is
consumed by `execute`, even on failure. It does not prove human consent,
bind external review metadata or replace the separate automatic layout grant.

Keep a `revoker()` handle. Its clones can stop work but cannot dispatch it.
Trusted callbacks must serialize each short spawn or nonblocking input write
with `Dispatch::authorized` and poll `revoked()` during waits. Never wait for
OCR under that lock: revocation can be delayed by a stalled operation. An
observed revocation discards the page; independently check before display or
save because a returned report cannot be recalled.

The grant hashes the page and padded frames and samples all active launcher
files before and after dispatch and at completion. A missing Vision launcher
stays unavailable; a missing active RevCity launcher aborts the page. Reads
require a regular executable of at most 64 MiB. The nonblocking, process-local
RevCity slot covers verification, OCR and postverification, including ordinary
worker failures. A busy slot or aspect refusal has no runtime digest. If a
callback panics while holding the slot, later RevCity attempts fail closed in
that process; do not resume work without confirming cleanup. The host
must supply an independent, trusted installation verifier, including physical
path and interpreter checks as in [runtime.py](../../consumer/runtime.py).
These samples do not authenticate provisioning or exclude replacement between
checks.

### Native supervision (`PageGrant::execute_local`)

This Rust library method supplies both callbacks. Pass the trusted absolute
`inkroute-recognize` path and, for scheduled RevCity, the trusted host Python
and physical `runtime_pin.py` paths. Never derive these from a document or
an unverified installation. It invokes the recognizer directly with the host
PID, disconnect cancellation and the existing 90-second worker budget. The
host allows 100 seconds for the CLI including transfer and cleanup, and at
most 65,664 reply bytes. It requires complete input delivery, EOF, success
and the v1 envelope. Ordinary OCR failures remain per-attempt results.

Each admitted RevCity attempt requires silent success from
`HOST_PYTHON -IB SCRIPT verify RUNTIME PIN` before and after OCR, including
ordinary OCR failures. Each invocation has empty stdin and a 30-second
budget. Neither host path may traverse the runtime, even through an alias.
The launcher and verifier must be physical paths. These checks do not make
an operator-supplied interpreter or script trustworthy.

Use a dedicated noninteractive host with exclusive responsibility for
reaping its children (no competing waiter or automatic `SIGCHLD` reaping).
Children run in `/` with empty environments, private pipes, discarded stderr
and separate process groups, not detached terminal sessions. Revocation
closes the recognizer pipes and allows two seconds for cooperative cleanup.
A signalled recognizer, forced escalation or unconfirmed group cleanup
withholds the page; killing the CLI cannot guarantee worker cleanup. These
are cooperative budgets, not hard deadlines. The caller must monitor its
own parent, signals and page deadline, revoke as needed, and check again
before publication.

### Single-line RevCity evidence (`local-recognition`)

`authorization::EvidenceGrant::new(crop, revcity)` binds a separately authorized
synthetic grayscale line (at most 16:1, **no** implicit padding) to host-trusted
`RevCity` configuration. Obtain `revoker()` before consuming `execute_local()`.
This grant is not a page grant or proof of consent. The host remains responsible
for parent monitoring, overall deadlines, exclusive reaping and checking
revocation immediately before use. Do not issue grants from document content.

One attempt holds the shared nonblocking RevCity slot. It uses the same
independent verifier, pre/post launcher sampling and physical path rules as
page execution. It supervises the launcher directly, with private pipes,
cleared environment, process group, macOS scratch and host PID. The separate
worker flag is `--inkroute-revcity-evidence-v1` with the same `INK1` input.
No fallback to the JSON worker. Verification allows 30 seconds per check,
the worker 90 seconds, and Rust decoding a cooperative 10 seconds. Failure,
revocation or invalid evidence withholds the report. As before, sampled
integrity does not protect against swaps between checks or untrusted setup.
Keep the trusted installation, verifier, interpreter and their ancestors
unchanged throughout execution. Synthetic scope is a host obligation; only
the demonstration executable additionally enforces a fixed fixture digest.

The private binary reply is at most 65,536 bytes, exact EOF, big endian:
`CTC1`, `u16` UTF-8 byte length, exact greedy bytes, `u16` step count and `u8`
labels per step. Zero steps and zero labels mean greedy only. Otherwise each
of 1–384 steps has 2–17 `(u32 scalar, f32 emission)` pairs: blank (zero),
then up to 16 distinct nonblank scalars by descending emission, ties in class
ID order. Non-finite, out-of-range, duplicate, unsorted or inconsistent data
is rejected. The Rust side reconstructs the greedy sequence before decoding.
Only single-label, single-scalar codecs are supported for alternatives. Empty
readings, incompatible codecs, overlong sequences or complete beam underflow
can yield no alternatives. The raw worker limit is not a JSON report size.

`evidence::Evidence` records the runtime pin, raw pixel SHA-256, dimensions,
original text and optional bounded [review evidence](../../evaluation/ALTERNATIVES.md).
The line itself has no page coordinate system; callers must bind its source
region and transform. No automatic winner selection or identity inference.

For [synthetic page evidence](../../consumer/DRAFT.md#revcity-alternatives-on-detected-lines),
call `DraftGrant::with_revcity_evidence()` before execution. This requires
script or comparison mode and a configured RevCity runtime. The page grant
retains its slot and verification checks; it does not nest an `EvidenceGrant`.
Transport failure becomes a failed attempt, invalid evidence a malformed
attempt and decode timeout a timeout. Integrity or cleanup uncertainty and
revocation still withhold the page. Ordinary drafts and the planner are unchanged.

### Automatic source-to-report grant (`local-recognition`)

Use `DraftGrant::new(&page, options)` for a synthetic page already
approved for local processing, or for the separate worker-free
[public layout evaluation](../../evaluation/POPP.md). `page` is the complete upright grayscale
`Crop`, not an operator-selected line. `DraftOptions` owns the page number,
mode, deskew and reconstruction flags, trusted recognizer and optional
workers. Add `allow_missing_value: false` to existing experimental
`DraftOptions` literals to keep the prior report shape. Setting it to true
requires `side_fields: true` and requests [side fields v2](../../consumer/DRAFT.md#one-unpaired-label).
`field_pairs` controls stacked links independently.
`RevCity` bundles a launcher, pin, host interpreter and verifier. Missing
engines do not trigger discovery. Comparison requires both engines; deskew
is print-only. No caller-supplied proposals, routing labels or answers are
accepted.

Keep the `revoker()` handle. `execute_local(self)` consumes the grant, derives
layout and routes internally, checks the pixel round trip and rechecks script
labels, then shares the source revocation state with the derived `PageGrant`.
Revocation is cooperative: in-memory analysis can finish before a checkpoint.
The caller still owns deadlines, parent monitoring and publication checks.
This is a host signal, not evidence of consent or source identity.

Success is one compact UTF-8 JSON report with a trailing LF (16 MiB maximum),
following the [draft contract](../../consumer/DRAFT.md). A blocked layout is
still reviewable and runs no workers. Manual lines omit crop provenance;
comparisons retain both attempts without selecting text. Optional paragraphs,
[stacked field links](../../consumer/DRAFT.md#field-pair-candidates) and
[side-by-side links](../../consumer/DRAFT.md#side-by-side-field-candidates)
belong to the analysis report. Field links reference line IDs without copying
text or changing authorization, crops, routing or attempts. Deskew wraps the
analysis report with source geometry and hash,
even at zero slope. An abort returns no report. Unlike the Python reference,
a recognizer killed by a signal withholds the page rather than continuing
with a failed attempt.

### Native experimental launcher (`draft-cli`)

Only `.#draft` enables this command. The [launcher](src/draft_cli.rs) decodes
one bounded PNG and runs the source grant in-process. The package binds the
private recognizer, trusted verifier and CPython interpreter at build time;
no runtime environment variable supplies them. An unconfigured Cargo build
cannot process drafts. Neither the default nor the recognition package enables
this feature. Non-draft invocations use the ordinary planner entry point.

The launcher polls dedicated descriptors without changing their blocking mode.
During grant execution a monitor checks atomic signal flags, the original
parent and a monotonic deadline every 50 ms and requests revocation. Input,
decode and output have their own checkpoints under the same 180-second budget.
Only accept a complete report with exit zero. No output rollback is possible.
