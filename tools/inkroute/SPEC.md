# Inkroute: section-level recognition

## Decision

The [page-to-draft roadmap](../../ROADMAP.md) places layout, classification,
routing, recognition and reconstruction inside Inkroute. The deterministic
planner remains independently callable without giving it a document. The caller
owns originals, consent, persistence and acceptance. Inkroute has no genealogy
schema, person IDs, document paths or database access. A plan is not permission
to read a page. No operation in this specification requires a network service.

Why route by section? In a small exploratory test on five lines of one historical
hand, Apple Vision needed 62 normalized character edits over 172 characters;
RevCity needed 27. On a printed census heading the result reversed: 0 versus 41
edits over 45 characters. On the 11 crops where Vision returned one matching box,
Vision needed 79 edits over 259 characters, RevCity 83. Neither a universal engine
nor a confidence threshold follows from these checks. The 13 checked lines were
selected examples with a single reader, not a representative validation set.

## Implemented: `inkroute plan`

One UTF-8 JSON object on standard input, terminated by EOF, at most 256 KiB. No filenames,
text, image bytes, remote endpoints or commands. Unknown fields and duplicate keys
are errors. Every `available` entry and every region `kind` must be a JSON
string, not an object such as `{"print":null}`. See [a complete request](examples/sections.json).

| Input | Contract |
| --- | --- |
| `version` | Integer `1`. Incompatible changes require a new version. |
| `page` | One-based physical page, positive 32-bit integer. Not a printed folio. |
| `available` | Unique subset of `apple_vision`, `revcity`. Empty is valid. Caller declares permitted local engines. |
| `regions` | 1–512 objects in caller review order. Overlap is valid. No implied reading order across columns. |
| `regions[].id` | Unique per request, 1–64 ASCII letters, digits, `_` or `-`. Use opaque IDs, not names. |
| `regions[].bbox` | `[left, top, width, height]` in integer steps of 1/10000 of the upright page, measured from the top left. Positive extent entirely within the page. |
| `regions[].kind` | Caller-supplied category from the table below. `cursive_line` and `unknown_line` mean a single localized line, not a whole manuscript. |

The planner echoes `version` and `page` and returns `policy: "local-lines-v1"`,
`review_required: true` and an ordered `steps` array. Each step preserves its
`region`, an `action`, ordered `engines` and `missing` IDs. The policy identifies
the rule set independently of wire version. Identical requests produce identical
plans. A caller should match every step against the original request.

| Kind | Action | Required engines or next step |
| --- | --- | --- |
| `print` | `recognize` | `apple_vision` |
| `cursive_line` | `recognize` | `revcity` |
| `unknown_line` | `compare` | `apple_vision`, then `revcity` as separate candidates |
| `mixed`, `table` | `segment` | Ask for finer regions. Do not send the whole page to a line model. |
| `non_text` | `skip` | Keep the region visible to the reviewer. This is not proof of blankness. |

If any required engine is unavailable, return `manual`, empty `engines`, and
all missing IDs. No substitution, partial comparison, silent upgrade or remote
fallback. Otherwise `missing` is empty. `segment` and `skip` never list engines.
Changing a label explicitly produces a new plan, not an edit to a prior reading.

Exit 0 returns a complete plan, exit 2 rejects the entire request or invocation,
exit 1 indicates a transport failure. Errors are fixed codes on standard error without
input excerpts. Never use a partial response from standard output. `--help` and `--version`
require no input. No per-document logs, network calls or telemetry.

## Experimental segmentation (Rust library only)

`Crop::segment(page_dimensions, bbox, layout, manual)` proposes geometry for
review after a `segment` step. It never calls a worker, guesses a text kind,
changes the plan or treats coverage as approval. The host supplies a tightly
packed, unscaled grayscale crop of the inward-rounded planner rectangle on the
upright page. The host must verify the source and position; dimensions alone
cannot prove provenance. The crop limit is 4,194,304 pixels.

All manual boxes, proposed lines, cells and gaps are `[left, top, width, height]`
in **original pixels**, with right and bottom excluded. Invalid scope, a size
mismatch, or any empty, overflowing or out-of-scope manual box rejects the
request. At most 512 manual boxes are accepted.

- `Mixed` assumes one horizontal-text column. Pixels below 128 count as ink.
  Consecutive rows containing ink form one tight box, ordered top to bottom.
- `RuledTable` needs full-span dark outer borders and at least one full-span
  internal divider. Group adjacent rule pixels, then scan each cell separately
  in row-major order, top to bottom inside each cell. Keep empty cells and
  associate every proposed line with its zero-based cell index.
- `manual()` preserves caller order, duplicates and overlaps. IDs and labels
  remain with the caller. A positive-area intersection suppresses the entire
  automatic line, not just the overlapping part. `suppressed` counts those
  lines. No combined reading order is inferred for manual and automatic boxes.
- `uncovered()` yields disjoint rectangles outside the union of manual boxes
  and line proposals, including rules, margins and possible missed content.
  It does not classify pixels as blank. A cell by itself supplies no coverage.
- `UnresolvedGrid` means no usable grid. `Unsplit` means the line detector
  proposed the entire parent. `LimitReached` means more than 512 cells or more
  than 512 manual boxes plus detected bands (including suppressed ones). All
  three discard automatic results, retain manual boxes and expose the gaps.
  `Scanned` can still have zero proposals or missed text.

This is a synthetic baseline, not a general page detector. Faint strokes,
noise, adjacent columns, touching lines, broken rules and merged cells can
cause omissions, splits or merges. Inspect the original, correct the boxes and
supply explicit labels when using the reviewed-region workflow.

`Crop::segment_print()` is a separate, automatic draft path for a whole
upright, single-column synthetic print page. It keeps the `Mixed` proposals
and scans only full-width row gaps on a successful scan. Pixels below 208
form candidate bands separated from primary lines by at least one paper row.
A stroke pixel needs a vertical neighbor. At least three rows must each have
three supported runs spaced by at least two columns. Supported ink must occupy
at most 75% of a wider-than-tall box. These heuristics can miss short or pale
text and mistake patterns for print. They are not calibrated confidence.

The method returns the merged top-down review plus the additional boxes as
an ordered subset. It never proposes the whole page. Over 512 combined bands
discards all proposals with `LimitReached`; the [draft host](../../consumer/README.md#experimental-page-draft)
separately refuses OCR above 32 lines. A second detection pass is not an OCR
retry. It does not change the reviewed register or ruled-table detector.

`Crop::segment_print_page()` (`print-grid-v6`) first looks for one ruled
rectangle. Horizontal runs below gray 208 must span at least half the page
width, with aligned ends (one pixel tolerance). Group adjacent strokes;
require at least three rules in each direction, continuous sides and vertical
dividers. `PrintPage.grid` stores their half-open y and x intervals. At most
16 columns, 512 cells and 512 line proposals. The draft helper refuses more
than 4,096 uncovered rectangles. These limits discard the entire proposal set.

Read full-width text above, then cell interiors row-major, then text below.
`Review.cells` includes interiors with no proposals; `Line.cell` is their
zero-based index or `None` outside. A final primary band above the grid can
split into headings if every column has ink and gaps are at least 24 clear
pixels. Inside a cell, join a contained primary fragment one blank row below
a primary line if at most a sixth as tall and a quarter as wide. This can
recover a detached stroke or incorrectly attach a small annotation.

Conflicting sides, side notes and partial dividers (ink across at least 75%
of an interior span) can trigger `UnresolvedGrid` with no proposals. This is
not general table recognition: broken or extra rules can hide a grid entirely,
merge cells or make dense text look like dividers. Check the original page.

Without grid evidence, look for a full-height run of whitespace
(all pixels ≥208) between ink spans. A gutter must be at least 24 pixels and
one twelfth of page width, with ink spanning at least one sixth of the width
on each side. No qualifying gutter uses the single-column path. Multiple
candidates return `UnresolvedColumns`. For one candidate, analyze each side
independently. Require two primary bands per column and positive
overlap of the columns' first-to-last primary y extents. Otherwise return
`UnresolvedColumns` without proposals. The 512-band cap applies across both
columns; `LimitReached` also discards all proposals.

After grid or gutter selection on the original, run `segment_print` on a
layout-only copy of each area (including each cell separately). A pixel
below 208 becomes paper in this copy if no other pixel below 208 is within its
area-clipped 5×5 neighborhood. This first filter uses original neighbors.

In the filtered copy, a single dark pixel can still split the gap in which
we search for faint lines. Inspect each contiguous group of rows with ink
below 208. Clear its only pixel below 128 **only** if:

- It has no ink among its eight immediate neighbors and clearing it would
  not split the group into two fragments.
- The group passes the existing faint-line test. The pixel is at least three
  columns from the nearest edge pixel of the supported faint box, horizontally
  outside it and within its row span or one row above or below.

Then run the normal primary and faint passes. These scans are linear in pixel
count and the copy is at most one page. Detached punctuation may be missed
and clustered noise may still produce boxes.
This does not alter OCR input pixels, `Mixed`, `RuledTable`, or direct calls to
`segment_print`. Existing layout and attempt limits apply after filtering.

`PrintPage` returns a merged review, its faint subset, and an optional
half-open `[left_end, right_start]` gutter in page x coordinates. Read down
the left column, then down the right. All rectangles, including uncovered
areas, remain in page coordinates. This is a proposal: aligned word spaces
can look like a gutter; a spanning title or stray ink can hide one. It cannot
infer table semantics or right-to-left reading order.

## Experimental adapter v1 (Rust library only, Linux and macOS)

The planner never invokes this API. See the [experimental recognition CLI
contract](RECOGNITION.md) for opt-in builds and invocation. After permission
and cropping, a host can call `Crop::recognize` with a worker path, a timeout
and a cancellation flag. `pixel_bounds` implements the inward rounding below;
`None` means reject the region, never use the whole page. The host retains the
page, original bounds and transform. The default package installs no worker.

The host must pin a trusted, readable, regular executable at an absolute path
protected against modification and replacement. Use native ELF on Linux,
64-bit Mach-O (including universal binaries) on macOS, or an executable script
with an absolute shebang interpreter path. An explicit launcher shebang,
including a shell, is permitted. The header check rejects unmarked text as a
compatibility preflight; it neither authenticates the worker nor protects
against path replacement.

- Invoke with the sole argument `--inkroute-worker-v1`, cleared inherited
  environment, working directory `/`, private stdin/stdout pipes and discarded
  stderr. On macOS only, the transport sets `INKROUTE_SCRATCH` to a fresh,
  canonical, empty mode-0700 directory per call, and `INKROUTE_HOST_PID` to
  the decimal PID of the calling process (the launcher's direct parent). The
  canonical temp parent must be owned by root or the effective user and not
  group/other-writable unless sticky. No caller-supplied scratch entry is adopted;
  failure to create one
  yields unavailable. The transport itself does not change cwd, `HOME` or
  `TMPDIR` to scratch.
- Stdin: ASCII `INK1`, width and height (two unsigned big-endian 32-bit
  integers), then exactly width × height bytes and EOF. Pixels are upright
  8-bit grayscale (0 black), rows top to bottom, no stride padding. Both
  dimensions must be positive and the crop at most 4,194,304 pixels.
- Exit 0: stdout is exactly one UTF-8 JSON object, e.g.
  `{"version":1,"text":"Example"}`. No extra or duplicate fields. Empty
  string means no text. Preserve whitespace and Unicode without normalization.
  Reject malformed replies and discard partial results. Exit 3 means unavailable,
  4 means truncated and other nonzero exits or signals mean `failed`, including
  exit 5 from the RevCity guard for RSS rejection.
- The host rejects stdout beyond 65,536 bytes as truncated. Nonblocking I/O
  checks cancellation and the deadline even if either pipe stalls. On return
  the adapter kills the worker process group and reaps its leader before
  attempting scratch removal. On macOS, a successful result also requires
  successful cleanup: failure to confirm group disappearance or remove scratch
  yields `failed` instead of a candidate. A brief confirmation window allows
  helpers to exit; the deadline and cancellation are checked again afterward.
  Killing the CLI or other calling host (e.g. with `SIGKILL`) skips Rust
  cleanup and can leave a worker or scratch behind. RevCity has limited
  worker-side recovery when its inner reaper survives (see below). After a
  group kill, a surviving host reaps its direct child, not orphaned grandchildren. The
  system must reap those; a lingering zombie can obstruct group confirmation.

This is a transport for trusted workers, **not a sandbox**. It does not restrict
filesystem or network access, enforce worker memory, total scratch usage or
concurrency limits, or contain helpers that leave the process group. Real
material would require separate reviewed host controls, including hard-kill-safe
supervision and scratch recovery. Spans, scores and provenance are not part of
this first text-only exchange. Tests use synthetic pixels only; there is no
research approval.

## Apple Vision worker

On macOS 14+ with the Apple developer tools, run from the repository root.
The Swift wrapper selects the host SDK even inside the Nix shell:

```sh
bash adapters/vision/check.sh
```

The check compiles two temporary executables with the host SDK. A native test
renders a French label above the crop midpoint, verifies upper-left pixel
mapping and exercises the response limit with synthetic observations. The Rust
host then sends those pixels and a blank crop through the actual worker. No
particular spelling or confidence score is required. To build only the worker:

```sh
out=$(mktemp -d)
bash adapters/vision/swiftc.sh -O adapters/vision/{VisionWorker,main}.swift -o "$out/inkroute-vision"
```

For synthetic testing only. The host must pin a trusted executable in a private
location before calling `Crop::recognize`. The worker requests accurate, CPU-only
Vision recognition with automatic language detection, no language correction and
upright orientation. It joins each observation's first candidate in Vision order
with a newline. This is not inferred reading order. Crop-local boxes stay internal
until a future protocol can carry spans. Zero observations means no text. More
than 32 observations or an encoded reply over 64 KiB returns exit 4, never a
partial transcription. This local cap cannot detect omissions by Vision itself.
No supported CPU or an older OS returns exit 3. No other engine is attempted.

## RevCity worker

The [offline RevCity worker](../../adapters/revcity/README.md) accepts a single
already localized line. The host is responsible for that selection: adapter v1
carries no region kind. The worker rejects aspect ratios above 64:1, checks
separately provisioned weights and package versions, and runs Kraken on CPU.
RevCity coverage is limited to the verified native arm64 macOS configuration:
provision the CPython 3.11 venv in `nix develop .#revcity`, with its interpreter
symlink resolving into the Nix store and a user-maintained GC root. The private
runtime holds only dedicated worker files and the venv, never the wheelhouse.
From a trusted checkout, rebuild the native `inkroute-guard-v2`, freshly
provision it with the matching launcher, Seatbelt profile and worker, then
record a new trusted pin (see the [build and pin procedure](../../adapters/revcity/README.md#provision-outside-the-checkout)).
For model-backed checks, `runtime_pin.py` pins the installed guard binary as a
regular executable, not by source comparison. The synthetic reviewed-page
host requires a separate expected runtime pin for planned RevCity work. It
verifies the installation before and after each dispatched RevCity attempt,
records the pin in `runtime_sha256`, and rejects the page on verification
failure. These checks are not atomic and are not part of raw adapter v1.

The launcher verifies the profile hash and `exec`s the guard with the source
checkpoint and fixed `/usr/bin/sandbox-exec` invocation, with no unrestricted
fallback. The outer guard requires `INKROUTE_HOST_PID` to identify its actual
direct parent (PID greater than 1). It forks one inner reaper from the same
program before any checkpoint open, lock or staging, closes its stdio and
normally forwards the inner's exact normal exit status, including 5. Both
native processes and the sandboxed child remain in Rust's process group.
The inner requires canonical mode-0700 private scratch matching cwd. It alone
opens the regular source checkpoint without following a final symlink and holds
a nonblocking exclusive lock until exit, allowing one cooperating attempt per
source inode. Lock contention or an invalid host PID yields unavailable.
The inner stages one new mode-0400 `revcity_july_2025.mlmodel` at the scratch
root, accepting 1–16,156,526 bytes; the sandboxed worker inherits stdio and
environment and checks the exact size and digest before importing Kraken. The launcher
uses scratch for cwd, `HOME` and `TMPDIR`; imports and inference work with
read-only access. Seatbelt denies all writes including scratch, executable
mappings from scratch, network and fork, and limits reads to scratch, the
runtime, interpreter and selected system/library paths.

The inner enforces its own monotonic 90-second wall deadline including staging,
separate from the host timeout and cancellation. It checks its direct child's
RSS against 1280 MiB about every 20 ms and checks Darwin `wait4` peak RSS after
exit. Guard RSS rejection is exit 5 (`failed`); sampling and post-exit accounting
are not a hard memory boundary or a process-tree budget. Inherited launcher limits
are per-process: 85 CPU seconds, zero core dumps, 128 descriptors and 32 MiB per
file. There is no total scratch or host-wide resource quota. The reviewed-page
host separately allows one RevCity attempt per host process and caps padded
aspect ratio at 16:1; the guard lock does not cover different checkpoint inodes.

The outer monitors the original host (including zombie state) and exits
promptly on host loss. The inner checks both the host and its original outer
parent throughout staging and inference, detecting zombies or reparenting.
On loss of either, it kills only its own unreaped sandbox child if needed,
reaps it, unlinks the stage and attempts scratch removal only after checking
the directory's identity and only if empty. An inconclusive parent lookup at
cleanup also triggers that removal attempt and forces failure. Otherwise the
host owns directory removal. Rust still kills the group on timeout or cancellation; the system
reaps orphaned descendants. Recovery covers host or outer death with a
surviving inner, not loss of the inner as well, group or system loss, or failed
cleanup. Scratch may remain; there is no sweep. See the
[RevCity recovery notes](../../adapters/revcity/README.md#runtime-boundary).
`test_guard.py` and `test_confinement.py` are required macOS CI checks with
synthetic stand-ins. The guard suite checks wall and RSS refusals and cleanup
after host-only death or separate kills of both host and outer guard with the
inner left alive. The dual-engine smoke test uses identical synthetic pixels.
A nonempty candidate is not an accuracy result or research approval.

## Experimental reviewed-page supervision (synthetic only)

The [reference host](../../consumer/README.md#grant-and-revoke-on-the-host)
requires explicit enablement and a host-local, one-shot permit for the exact
reviewed page snapshot (pixels and geometry, ordered regions and origins,
executable paths and any supplied runtime pin). The caller checks human
consent and owns grant and revocation, before dispatch and during active work.
The permit is a host signal, not proof of consent or a wire field. Revocation
blocks new dispatch and, when observed, cancels active work and discards the
whole page report. The caller rechecks consent and current source/review state
before presentation and again before separately approved persistence.

For OCR, the reference host uses `--parent-pid` and
[`--cancel-on-disconnect`](RECOGNITION.md). On revocation or a host invocation
deadline, it closes its sole stdout reader and stdin to let the CLI cancel and
clean up before escalation. Extra readers defeat this signal. Cancellation is
cooperative, not atomic with report publication; it cannot recall delivered
bytes or guarantee termination or cleanup after a hard kill. This changes
neither planner v1 nor worker v1 and grants no approval for real material.

## Proposed execution boundary (not part of v1 planning)

1. The host verifies the exact original and physical page and obtains permission.
   It renders the upright original once. A reviewer may draw a box even if no
   detector found text. A later detector must surface uncovered areas and caps.
2. Resolve a plan against host-pinned executables, never a command specified by
   a document. Crop before scaling. Map a half-open interval `[a,b)` to
   `[ceil(a × pixels / 10000), floor(b × pixels / 10000))`. Reject a crop smaller than
   one pixel rather than borrowing adjacent text. Preserve the requested rectangle
   separately from pixel rounding, padding, scale, rotation and detected boxes.
3. Pass one bounded crop through private standard input to a local adapter. No filesystem path,
   credentials or collection access. Bound input, output, memory, time and
   concurrency; terminate descendants on timeout. Return explicit outcomes for
   no text, unavailable, timeout, malformed output, truncation and failure.
   A missing region is never replaced by a full-page run.
4. Record an immutable candidate per attempt: host-local original digest, page,
   region ID and bounds, crop digest and transform, engine and model revisions,
   weight digest, policy, raw text, mapped spans, native scores and warnings.
   Do not normalize the candidate or compare raw confidence across engines.
5. Display the original with alternatives and omissions. Keep disagreement and
   agreement visible; agreement alone is not independent evidence. A reviewer
   can accept neither, correct wording, or request another local reading. The
   host rechecks the original before a separate, explicit save. Preserve earlier
   readings and edits. No implicit training on corrections.

## Component status and follow-ups

1. **Adapter contract and fake worker.** The experimental transport above
   exercises synthetic crops. Add host resource controls before real workloads.
2. **Apple Vision.** The optional worker above is checked on hosted macOS.
   The portable core builds without Apple frameworks.
3. **Historical lines.** The optional RevCity worker above has an Apple Silicon
   runtime lock. Additional targets require their own verified wheels and tests.
4. **Layout and routing evaluation.** The [synthetic line harness](../../evaluation/README.md)
   holds out simulated hands and volumes, compares identical reference crops
   and charges missing lines as deletions. Its automatic labeling rule is a
   benchmark only. No synthetic result enables automatic routing. Further work
   needs new held-out groups, detector-sized crops, tables and measured review
   time. Keep fixtures synthetic and document their provenance.
5. **Consumer integration.** Follow the [planner consumer contract](../../consumer/README.md).
   Pin a released flake in a separate Kinledger PR.
   Inkroute owns the recognition pipeline and worker controls. Kinledger owns
   original access, source and permission checks, review and save. The deployment
   must provision trusted runtime pins and contain the host.
   Probe versions and opt in per installation. A failed plan leaves the existing
   manual reader usable. Use synthetic end-to-end tests including stale originals,
   refusal and retry. No new database write or external processing permission.

Every increment goes through review and GitHub Actions. The portable suite must
not depend on hardware-specific OCR output. Darwin checks should test contracts
and synthetic geometry rather than assume byte-identical OCR across OS releases.
