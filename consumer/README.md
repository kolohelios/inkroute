# Planner consumer contract

The contract below covers an optional, read-only **planning preview** through
only the pinned `inkroute` executable. No OCR, image handling, model
installation, database writes or Rust library compatibility is implied. The
[experimental reference host](#experimental-reviewed-page-host) is separate.
Use synthetic fixtures for integration tests. This document does not authorize
processing private material or adopting Inkroute in another project.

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

## Experimental reviewed-page host

[`consumer.document.run_page`](document.py) is a reusable test/reference helper,
not a production service, SDK or public CLI. It takes one upright synthetic
page: a positive physical page number, positive width and height, tightly
packed grayscale bytes, and ordered reviewer-labeled `{id, kind, bbox}` regions
with `origin` set to `detected` or `manual`. It never labels or segments the page.
The caller supplies trusted absolute paths for the planner, recognizer and
allowed workers by engine name. Paths never come from page or region data.

- Off by default. Only `enabled=True` allows execution. The host snapshots
  the inputs and uses `host.preview` to validate the plan, stripping `origin`
  from its request. Disabled or invalid input or a stale or rejected plan
  returns `None`. The host rechecks the reviewed regions (including origins)
  and worker path mapping after planning, before each attempt and before
  returning. An observed change, including removal of a worker pin, stops
  further attempts and returns `None`, even if a worker already ran. Limits
  are 512 regions, 32 worker attempts and 4,194,304 pixels per page or padded
  crop. A proposed OCR crop that collapses after inward rounding or exceeds
  the padded limit refuses the page before the planner is called.
- Only validated `recognize` and `compare` steps run OCR, sequentially. Each
  uses inward-rounded, half-open pixel bounds and adds a 12-pixel white border
  after cropping. Both comparison attempts get the same padded bytes. Missing
  engine pins leave a step manual with no attempts. An unreadable launcher
  or one over 64 MiB records `unavailable` without invocation. CLI invocation
  failures record `failed`; invalid CLI replies record `malformed`. Failures
  include no partial text and do not prevent other attempts while the review
  still matches. No retries, fallback, ranking or selection are performed.
- RevCity only: if the padded crop's longer side is more than 16 times its
  shorter side, the host records `unavailable` without launching recognition
  or rescaling. Otherwise a single process-local slot admits at most one
  RevCity recognition attempt at a time across concurrent `run_page` calls.
  A busy slot gives `unavailable` immediately, with no queue or retry. The
  slot is released when the attempt ends, including on exceptions. Neither
  check applies to Apple Vision or changes the plan or comparison order.
  The gate does not coordinate separate processes or other callers of the CLI.
- The review-only report records the physical page and dimensions, SHA-256 of
  the raw pixels, ordered steps with region origins, and crop bounds, padding
  and SHA-256 of the exact padded bytes for execution steps. Ordered attempts
  include engine, status, verbatim text or `null`, and `worker_sha256` (`null`
  if no launcher digest was obtained). Launcher hashing is capped at 64 MiB
  and done once per engine per page. The digest identifies only the local
  launcher/executable, not its interpreter, model or dependencies.
  No pinned paths are included, and the helper does not persist results or
  fetch anything.

The recognizer is spawned directly by `host.invoke` via `subprocess.Popen`,
without a shell or wrapper. Each recognition call passes `--parent-pid` with
this Python process's PID so the CLI can detect host death and trigger
cancellation. Opt in only with a matching recognizer binary that supports
this flag and remains a direct child. An older binary that rejects the flag
fails the attempt; the host does not retry without it. The planner is unchanged.

Process output and deadlines are bounded, but parent-death cancellation is
not a sandbox, a guarantee of descendant cleanup, or live consent or UI
cancellation. The snapshot checks are not atomic with dispatch or return and
cannot detect changes that are reverted between checks. The caller must keep
trusted executables stable and manage process containment and source or UI state.
Keep this helper on synthetic material. See the
[smoke test](../evaluation/README.md#inspect-the-review-report) for inspecting
the JSON report and the platform-specific worker paths.
