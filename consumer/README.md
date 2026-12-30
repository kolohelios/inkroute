# Planner consumer contract

The contract below covers an optional, read-only **planning preview** through
only the pinned `inkroute` executable. No OCR, image handling, model
installation, database writes or Rust library compatibility is implied. The
[experimental reference host](#experimental-reviewed-page-host) is separate.
Use synthetic fixtures for integration tests. This document does not authorize
processing private material or adopting Inkroute in another project. See the
[synthetic Kinledger handoff](KINLEDGER.md) and [private OCR readiness review](PRIVATE-OCR-READINESS.md).

## 1. Pin and probe

For example, this public revision includes strict v1 string validation. It is
an example pin, not a release tag:

```nix
inputs.inkroute.url = "github:kolohelios/inkroute/d610225c9bc4e3331a640b30fef0f83a0e5e7e26";
```

Use `${inputs.inkroute.packages.${system}.default}/bin/inkroute` in the host's
Nix expression. Commit the consumer's `flake.lock`, review the full revision
and source hash, and build with `--no-update-lock-file`. Resolve and provision
at build time. Do not run Nix, search `PATH`, accept a document-supplied
command or fetch anything when opening a page. Changing the pin requires a
reviewed dependency update and another acceptance run.

| Check | Accepted by this profile | Why it is separate |
| --- | --- | --- |
| Source | Reviewed commit and lock | Multiple commits can report the same package version. |
| `--version` | Exit 0 and `inkroute 0.1.0` plus LF | Identifies the installed CLI, not its protocol. |
| Request and response `version` | JSON integer `1` | Defines the wire shape, not routing behavior. |
| Response `policy` | `local-lines-v1` | Identifies the exact routing rules the host understands. |

No version ranges or automatic upgrades. Probe after opt-in and again when the
installation changes. Unsupported platform, missing executable or any mismatch
leaves manual review available. The hosted targets are the Linux and macOS
matrix runners. An exported flake attribute alone is not native test evidence.

## 2. Request a preview

- Default off. Obtain explicit installation opt-in and a user request for the
  current page. Until then, do not launch even the version probe.
- Bind the request to a host-local source revision, page and edit generation.
  Keep that identity **out** of the JSON. Snapshot the exact labeled regions in
  review order. Invalidate outstanding requests on edits, navigation, changed
  originals, cancellation or revoked permission, even if geometry is unchanged.
- Construct only the fields in the [v1 wire contract](../tools/inkroute/SPEC.md#implemented-inkroute-plan).
  Use opaque IDs. Never pass originals, paths, recognized text, names, database
  IDs, credentials or commands. Declare only permitted available local engines;
  `[]` is valid. An engine name is not permission to run it.
- Run the absolute executable directly with the single argument `plan`.
  Use private pipes and a minimal environment. Write one UTF-8 object, close
  stdin, and drain output without blocking. No payload logging or telemetry.

These are conservative **host** limits for this pin, not extra wire fields:

| Operation | Input | Stdout ceiling | Deadline |
| --- | --- | --- | --- |
| `--version` | EOF | 128 bytes | 5 seconds |
| `plan` | ≤256 KiB, 1–512 regions | 256 KiB | 5 seconds |

Bound reads before allocation, discard stderr or consume it separately with a
cap, and apply the deadline to writing, reading **and** exit. Stop and reap the
child on timeout, cancellation or overflow. Never merge stderr into JSON.

## 3. Accept all or nothing

Require exit 0, EOF and one complete UTF-8 JSON object. Reject duplicate or
unexpected fields, trailing data, type coercions (including `true` for `1`),
unknown policy or version, wrong page, or `review_required` other than boolean
`true`. Compare step count and order and every echoed ID, kind and coordinate
against the snapshot. Validate action, ordered engines and missing IDs against
the [routing table](../tools/inkroute/SPEC.md#implemented-inkroute-plan). If a
comparison is missing either engine, require `manual` with **no** engines and
all missing IDs. Keep `skip` and `segment` visible. Recheck host-local identity
and consent immediately before presentation.

Exit 2 rejects the request; exit 1 indicates transport failure. For these or
any abnormal exit, stale state or failed check, discard the **entire** response.
Do not reuse an earlier plan. Preserve manual work, show a local non-sensitive
status and allow an explicit retry after correction. A valid `manual` step is
not an invocation failure. Even a valid plan is a preview, never an instruction
to execute OCR, accept a reading, persist changes or contact a service.

## 4. Acceptance before adoption

From the Inkroute root with Nix, jq, Bash and Python 3:

```sh
# PR mode: lock the local flake's Nix store snapshot.
bash consumer/check.sh
# Candidate mode: fetch exactly this public revision; substitute the final SHA.
bash consumer/check.sh d610225c9bc4e3331a640b30fef0f83a0e5e7e26
```

The check creates a separate temporary flake, verifies its lock, builds its
package, probes its default app and runs [synthetic tests](test_consumer.py)
against the package's absolute path. The temporary lock is discarded; a real
consumer must retain its lock. CI uses snapshot mode for PRs and the pushed
commit on `main`. Require the final candidate run on each claimed target.

[host.py](host.py) is a test fixture for prevalidated synthetic requests, not
an SDK. It exercises process limits, typed response matching and fallback.
A real consumer must additionally test its own consent, cancellation, source
replacement, stale UI generation, refusal, retry and persistence boundaries
in a separate adoption PR. No worker or private collection is needed.

## Experimental page draft

For **synthetic fixtures only**, [`draft_page`](draft.py) accepts an upright,
grayscale print page without boxes, labels or a requested engine.
This Python host is an independent reference. The opt-in [standalone draft
CLI](DRAFT.md) implements the page pipeline in Rust for a single PNG on
stdin, without importing these modules. The CLI also offers opt-in
[Rust paragraph grouping](DRAFT.md#paragraph-candidates) over the resulting lines.
Neither interface is a stable release.
Try the separate synthetic checks with
`bash evaluation/document.sh` from the Inkroute root. The [test driver](../evaluation/draft.py)
uses the Rust `evaluate` example for layout (no worker argument), the matching
packaged planner and recognizer, and a fixed installation configuration. Keep
these absolute executable paths protected and stable. No runtime discovery.

```python
from consumer.draft import DraftPermit, draft_page

inputs = dict(page=1, width=width, height=height, pixels=grayscale_bytes,
              layout=layout_binary, planner=planner_binary,
              recognizer=recognition_binary, vision=installed_vision_or_none)
# Only after authorization for full-page analysis AND derived print crops:
grant = DraftPermit(**inputs)
on_cancel_or_invalidate(grant.revoke)
draft = draft_page(**inputs, enabled=True, permit=grant)
```

For the [slant-routing experiment](DRAFT.md#optional-slant-routing-experiment),
add `classify_script=True` and optionally `revcity=absolute_launcher` plus
`revcity_pin=expected_digest` to `inputs` **before** granting permission.
The grant binds those settings. The matching Rust layout helper must support
private `--script-slant-v2` batches (at most 32 lines and 4,194,304 pixels).
The host checks the proposed routes against the page pixels again before
deriving the child permit. Authorize every configured route, not just print crops.
This mode performed worse on the synthetic development pages and is off by default.

Alternatively, set `compare_lines=True` with **both** worker paths and the
pin in `inputs` before granting permission. Do not combine with script routing.
[Comparison](DRAFT.md#compare-two-independent-readings) preserves two unranked
attempts per line and leaves the line's own text null. The grant binds the
mode, so a single-engine grant cannot be reused to request comparisons.

The trusted layout process sees the page; the worker sees only individual
padded crops. A selection grant or the reviewed `PagePermit` below cannot
start this operation. A `DraftPermit` matches one page number, dimensions,
pixel digest and executable paths. Its derived line permit shares revocation.
It does **not** establish user identity, consent, source revision or executable
integrity. Invalidate on edits, navigation or withdrawal even for identical
pixels. Recheck source, grant and review generation before presentation.
Refusal, invalid replies from layout or planning, and observed revocation
discard the draft (`None`). No acceptance, saving or automatic retry.

- Input: tightly packed 8-bit grayscale `bytes`, at most 4,194,304 pixels,
  each side 1–10,000. `print-grid-v6` looks for one continuous ruled grid,
  otherwise one column or two separated by a full-height blank gutter. Use
  the matching `evaluate` build: private `--prepare-print-v1`,
  `--prepare-script-v1` and `--prepare-compare-v1` modes replace the old
  layout-only `--draft-print-v6`. These are not planner flags. The Rust
  [preparation pass](../tools/inkroute/src/draft.rs) returns one ordered set of
  proposed regions or a blocking reason, never permission to run workers.
  The host independently checks coverage, canonical bounds, mode and limits.
  This assumes upright left-to-right print.
- On [grid pages](DRAFT.md#input-and-output), read above, row-major inside,
  then below the grid. `grid` retains the rule intervals even for empty cells.
  Lines carry one-based `cell: [row,column]` or null outside cells, independent
  of page `column`. `unresolved_grid` means no proposals or OCR.
- Line detection ignores isolated pixels below gray 208 if no other such pixel
  is within two pixels on both axes. A lone dark pixel with only radius-two
  support may also be ignored beside a qualifying faint line. Check uncovered
  areas for detached punctuation.
  Gutter selection, page hashes and padded OCR crops use the original pixels.
- Without a grid: top to bottom in column `1`, then column `2` if present.
  `gutter` is null or `[left_end, right_start]`, a half-open x interval in
  page pixels. Each line has a one-based `column`. A split with ambiguous
  support returns `unresolved_columns` and no OCR. With no qualifying gap the
  detector assumes one column; check for merged lines across a narrow or
  interrupted gutter. The [layout rules](../tools/inkroute/SPEC.md#experimental-segmentation-rust-library-only)
  describe the thresholds and limits.
- Output: `review_required`, page geometry and digest, `layout_status`,
  `detected`, `uncovered` and ordered `lines`. `faint` is an ordered subset of
  `detected`, not additional work. Each line's `detection` is `primary` or
  `faint`, a proposal source rather than confidence. Use its verbatim `text`
  or show its unresolved `status` in place. `pixel_bounds` are half-open
  `[left, top, width, height]` in original pixels. Lines retain planner steps,
  policy, attempts and, for OCR, padding and crop digest. Vision is the only
  configured print route; missing configuration leaves manual lines.
- `reason` is null for ordinary drafts, **not** a completeness claim. Blank,
  unsplit or over-limit scans return geometry but no lines or OCR (`no_lines`,
  `unsplit`, `layout_limit`, `attempt_limit` above 32 attempts (16 paired lines), or `crop_limit`
  for oversized padded crops). Never replace a failed scan with full-page OCR.
  See the [whole-page scoring example](../evaluation/README.md#unassisted-synthetic-print).

## Experimental reviewed-page host

[`consumer.document.run_page`](document.py) is a reusable test/reference helper,
not a production service, SDK or public CLI. It takes one upright synthetic
page: a positive physical page number, positive width and height, tightly
packed grayscale bytes, and ordered reviewer-labeled `{id, kind, bbox}` regions
with `origin` set to `detected` or `manual`. It never labels or segments the page.
The caller supplies trusted absolute paths for the planner, recognizer and
allowed workers by engine name. Paths never come from page or region data.
Use a trusted host Python (3.11+ on Linux or macOS) outside the measured
runtime. Run the portable checks without a model:

```sh
nix develop --offline --no-update-lock-file .#revcity --command \
  python3.11 -B -m unittest consumer.test_permit consumer.test_document consumer.test_runtime
```

- Off by default. `run_page` requires both `enabled=True` and a matching,
  unrevoked [`PagePermit`](permit.py), claimed once before even probing the
  planner. The permit binds the page number, dimensions, pixel digest, ordered
  regions (including origins), normalized absolute worker path strings,
  planner and recognizer paths, and the supplied RevCity pin, if any. Neither
  the permit nor caller identity goes on the wire; the host also strips
  `origin` from the planner request. Disabled or invalid input, a missing,
  mismatched, revoked or already claimed permit, or a stale or rejected plan
  returns `None`. Limits are 512 regions, 32 worker attempts and 4,194,304
  pixels per page or padded crop. A proposed OCR crop that collapses after
  inward rounding or exceeds the padded limit refuses the page before the
  planner is called.
- Only validated `recognize` and `compare` steps run OCR, sequentially. Each
  uses inward-rounded, half-open pixel bounds and adds a 12-pixel white border
  after cropping. Both comparison attempts get the same padded bytes. Missing
  engine paths leave a step manual with no attempts. CLI invocation failures
  record `failed`; invalid CLI replies record `malformed`. These outcomes
  include no partial text and do not prevent other attempts while the review
  and integrity checks still pass. No retries, fallback, ranking or selection
  are performed.
- If preflight finds any planned RevCity attempt (all engines required by its
  route are configured), the caller must supply the keyword-only `revcity_pin`.
  It must be a built-in `str` of exactly 64 ASCII hexadecimal digits; the host
  normalizes it to lowercase. A missing or invalid pin refuses the page before
  any planner or worker invocation. Disabled, Vision-only and manual routes
  do not need a pin. The library neither reads an environment variable nor
  derives a pin from the current runtime. Supply a separately trusted pin and
  the canonical absolute `<runtime>/inkroute-revcity` path, with no symlink
  aliases. See [recording a pin](../adapters/revcity/README.md#record-and-verify-a-runtime-pin).
- The host keeps a page baseline for active launcher digests and rehashes
  around attempts, checking for changes across both engines. Each hash reads
  at most 64 MiB of launcher content. An initially missing, unreadable,
  oversized or unmarked (no execute bits) Vision launcher records
  `unavailable` without invocation. For
  planned RevCity work, failure to obtain its launcher digest refuses the page.
  An observed launcher change, stale review or failed runtime verification
  stops all further attempts and returns `None`, withholding the whole report
  even if earlier attempts ran.
- RevCity only: if the padded crop's longer side is more than 16 times its
  shorter side, the host records `unavailable` without rescaling. Otherwise
  a single process-local slot admits at most one RevCity attempt at a time
  across concurrent `run_page` calls. An over-aspect crop or busy slot skips
  both runtime verification and recognition; there is no queue or retry.
  The slot is held through pre-verification, recognition and post-verification
  and released even on exceptions. Neither check applies to Apple Vision or
  changes attempt order. The gate does not coordinate separate processes or
  other callers of the CLI.
- Each dispatched RevCity attempt requires successful full runtime verification
  immediately before and after recognition, even if the attempt returns no
  text, unless revocation cancels the page. The verifier runs the trusted
  checkout's `adapters/revcity/runtime_pin.py` with the host Python, not the
  runtime's interpreter. Each pass can take up to 30 seconds, so a dispatched
  attempt can spend up to 60 seconds verifying in addition to recognition and
  repeated launcher hashing. These are per-call limits, not a page deadline;
  runtime verification is not cached across attempts.
- The review-only report records the physical page and dimensions, SHA-256 of
  the raw pixels, ordered steps with region origins, and crop bounds, padding
  and SHA-256 of the exact padded bytes for execution steps. Ordered attempts
  include engine, status, verbatim text or `null`, and `worker_sha256` (`null`
  if no launcher digest was obtained). That digest identifies only the local
  launcher/executable. `runtime_sha256` is the verified lowercase runtime pin
  for a dispatched RevCity attempt and `null` for Vision or a non-dispatched
  attempt, including busy or over-aspect RevCity. This is attempt-time
  provenance, not a claim about the installation after later Vision calls or
  when the report is presented. No pinned paths are included,
  and the helper does not persist results or fetch anything.

### Grant and revoke on the host

A permit is a host-local signal, not evidence of human consent. The caller
checks consent and review state before granting and dispatching, and owns
revocation on withdrawal, cancel, edits or navigation. For example, with a
host-owned thread executor:

```python
from consumer.document import run_page
from consumer.permit import PagePermit

# After explicit consent and review of this synthetic page:
reviewed = dict(page=page, width=width, height=height, pixels=pixels,
                regions=regions, workers=workers, planner=planner,
                recognizer=recognizer, revcity_pin=revcity_pin)
permit = PagePermit(**reviewed)
# Host hook: register before dispatch; may fire while the job is queued or active.
on_cancel_or_invalidate(permit.revoke)  # Thread-safe, irreversible, idempotent.
future = executor.submit(run_page, **reviewed, enabled=True, permit=permit)
```

`run_page` rechecks the permit, reviewed regions and worker mapping during
execution and before return. Revocation gates new launches and stdin writes,
cancels active planning, verification or recognition, skips any remaining
work (including RevCity post-verification), and discards the whole report
when observed. There is no retry; a new run needs a fresh grant. Revocation
serializes with process creation and each nonblocking input write, so a stalled
spawn can delay `revoke()`. Run these operations off the UI thread. Cancellation
is cooperative, not atomic with publication or a way to recall bytes already
delivered. Even a completed future can be stale. Recheck consent, permit and
current source/review state before showing results and again before any
separately approved persistence.

The host must have PID greater than 1. It spawns the recognizer directly with
`--parent-pid` and
[`--cancel-on-disconnect`](../tools/inkroute/RECOGNITION.md). On revocation or
host deadline, it closes its sole stdout reader and stdin and gives the CLI
up to two seconds for worker-group and scratch cleanup before killing its own
CLI group if still running. Do not duplicate or pass on the stdout reader.
An older binary that rejects the flags fails the attempt without fallback.
The planner is unchanged. A hard kill can bypass cleanup; this is neither a
sandbox nor a guarantee that descendants stop. The caller owns containment.
Runtime verification is not an atomic filesystem snapshot: it does not cover
the whole Nix closure or OS or detect changes reverted between checks. Keep the
checkout, runtime, pin, path ancestors and host tooling trusted and stable.

Synthetic only; no new approval for real, private or research material. See
[the smoke test](../evaluation/README.md#inspect-the-review-report) for the
JSON report and platform-specific worker paths.
