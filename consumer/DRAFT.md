# Standalone synthetic page draft

`.#draft` is an experimental, opt-in package/app, separate from the default
planner and `.#recognition`. It runs one local, review-only draft per process.
Use invented fixtures only: no private, research or production pages. No cloud,
credentials, consumer checkout changes or worker installation at runtime.
Vision is not bundled; native Apple Vision requires macOS 14+ and Apple developer
tools to build. The manual path needs no worker. This is not an SDK or service.

## Run from the Inkroute root

In a shell with Nix, build and make a private directory for the reports:

```sh
draft=$(nix build --no-update-lock-file --no-link --print-out-paths .#draft)
out=$(mktemp -d /tmp/inkroute-draft.XXXXXXXX)
```

Manual (no OCR):

```sh
"$draft/bin/inkroute" draft --allow-synthetic-draft --page 1 \
  < evaluation/register.png > "$out/manual.json"
```

Direct Vision run (macOS, outside the Nix shell):

```sh
xcrun swiftc -O adapters/vision/VisionWorker.swift adapters/vision/main.swift \
  -o "$out/inkroute-vision" &&
"$draft/bin/inkroute" draft --allow-synthetic-draft --page 1 \
  --vision-worker "$out/inkroute-vision" \
  < evaluation/register.png > "$out/vision.json"
```

The [invented register](../evaluation/README.md) is a **mixed stress example**,
not validation or handwriting support. Layout assumes upright, left-to-right
print in one column, two with a blank gutter, or a single continuous ruled grid.
It does not classify script; check for missed, merged or misread lines.
For example, a local run returned three readings, added punctuation to the
script name and missed the faint filing note. These reports are for review,
not a claim that every field was detected. The shell redirects stdout to
files for inspection; remove your temporary directory when finished.

## Optional slant-routing experiment

**Leave `--classify-script` off for the current development fixtures.** It made
[complete-page transcription worse](../evaluation/PAGES.md#slant-routing-experiment).
It tests a routing hypothesis, not handwriting recognition accuracy. The
ordinary path still treats every proposed line as print.

Add `--classify-script` to inspect the routing decisions without installing
any workers. To actually run both routes, use a separately trusted Vision
worker and a [provisioned RevCity installation and independently recorded pin](../adapters/revcity/README.md#record-and-verify-a-runtime-pin)
on Apple Silicon macOS. The package includes verifier reference files, **not**
a RevCity environment or model. Authorize both routes before starting.

```sh
"$draft/bin/inkroute" draft --allow-synthetic-draft --page 1 --classify-script \
  --vision-worker "$out/inkroute-vision" \
  --revcity-worker "${runtime:?}/inkroute-revcity" --revcity-pin "${INKROUTE_REVCITY_PIN:?}" \
  < evaluation/register.png > "$out/routed.json"
```

Use the physical absolute runtime path. Both RevCity arguments must be supplied
together. A missing configuration leaves that route manual; an active but
unverifiable installation can invalidate the **whole** draft. RevCity retains
pre/post integrity checks, the 16:1 padded aspect limit and single-slot gate.
A pre-dispatch refusal can report `unavailable` with no runtime digest.
There is no retry, alternative engine, ranking or implicit acceptance.

This mode uses `baseline: "script-slant-v2"` and adds `classification` to each
line: `kind`, a `reason` code, and `slant` (estimated x displacement per 100
rows down the image, or null). It looks for repeated upright or inclined ink
strokes inside the detected box. `print` requests Vision, `cursive_line`
requests RevCity, and `unknown` stays manual (`mixed` / `segment` in the v1
planner, **not** a request to compare workers). This is not a confidence score.
Italic print can appear cursive and upright handwriting can appear printed.

## Compare two independent readings

Use `--compare-lines` **instead of** `--classify-script` to request two
readings of every proposal, regardless of likely script. Both worker paths
and the independently recorded RevCity pin are mandatory. Use only a trusted
[RevCity installation](../adapters/revcity/README.md#record-and-verify-a-runtime-pin)
on Apple Silicon macOS and synthetic images authorized for **both** workers.

```sh
"$draft/bin/inkroute" draft --allow-synthetic-draft --page 1 --compare-lines \
  --vision-worker "$out/inkroute-vision" \
  --revcity-worker "${runtime:?}/inkroute-revcity" --revcity-pin "${INKROUTE_REVCITY_PIN:?}" \
  < evaluation/register.png > "$out/comparison.json"
```

`baseline: "compare-lines-v2"` uses the same layout and original padded
line pixels, with planner kind `unknown_line` and action `compare`. Each line
has `status: "comparison"` and **null `text`**. Display both `attempts` with
their own engine, status, text and provenance. The fixed order (Vision then
RevCity) is not a preference. Even identical readings or one failed attempt
never select a winner. A second attempt is planned before either result is
known; it is not a retry. Integrity failure or observed cancellation withholds
the entire report. The same RevCity gate and 180-second page budget apply.

Two attempts per line allow **16 proposals**. More yield `attempt_limit`,
geometry and no OCR, not a partial comparison. This is a diagnostic mode:
[the five synthetic pages](../evaluation/PAGES.md#paired-line-comparison)
took much longer without adding exact readings. Vision remains the default
route when configured.

## Input and output

- Supply `--allow-synthetic-draft` each time and a decimal `--page` from 1 to
  4,294,967,295. Send one PNG on stdin and close it: at most 8 MiB, 1–10,000
  pixels per side, at most 4,194,304 pixels total. Only non-interlaced 8-bit
  grayscale or RGB, with `IHDR`, up to 4,096 `IDAT` chunks, and `IEND`;
  no alpha, metadata chunks or trailing bytes. RGB is converted to grayscale.
- Stdout is the report, **not a log**: one LF-terminated UTF-8 JSON object,
  capped at 16 MiB, with integer `draft_version: 1`. It contains verbatim OCR
  text; keep it out of logs and telemetry. Keep stderr separate. Accept only
  exit 0, EOF and one complete report; discard partial output or files left
  by any failure or cancellation. Review locally; do not auto-accept or publish.
- Expect `review_required: true`, `baseline` (default `"print-grid-v6"`), `page`,
  `width`, `height`, and `page_sha256` of decoded grayscale pixels, not the PNG.
  Layout reports `layout_status`, `detected`, `faint` (a subset, not confidence),
  `uncovered`, `grid` and `gutter` (null or half-open x interval). Rectangles use
  `[left, top, width, height]` in page pixels. The layout pass ignores
  isolated specks and can suppress a single dark mark beside an otherwise
  supported faint line. Check uncovered areas for missed punctuation or
  marginal marks. OCR still receives unfiltered crop pixels.
- `grid` is null or holds `horizontal` (y) and `vertical` (x) arrays of
  half-open rule intervals. Each pair of consecutive rules bounds an interior
  from the first rule's end to the next rule's start. For example, x rules
  `[[8,10],[90,92],[180,182]]` give columns `[10,90)` and `[92,180)`.
  Keep all interiors for review: no proposal does **not** prove a cell is blank.
- On grid pages, read lines above the grid, then row by row, left to right,
  then below. `cell` is a one-based `[row,column]` for each line in a cell or
  null elsewhere (including headings). Multiple lines can share a cell.
  Page `column` remains 1. No interpretation of what each column means.
  Broken rules, skew, marginal notes or multiple tables can cause refusal,
  missed grids or incorrect assignments. Check the image and uncovered areas.
- Otherwise `lines` are ordered top to bottom within each column, left column first.
  They include line ID, column, detection, pixel bounds, planner step/policy,
  status and text (or null). OCR provenance includes padding, padded crop
  SHA-256, and attempt engine/status/text and worker executable SHA-256 (null
  if unavailable; Vision `runtime_sha256` is null). Digests are not trust proofs.
- A non-null `reason` (e.g. `unresolved_grid`, `unresolved_columns` or `attempt_limit`
  above 32 attempts) can be a valid report with no lines or OCR. Null is not
  a completeness claim. Outside comparison mode, an unconfigured route stays
  `manual`. A missing configured Vision worker yields `unavailable`; an
  invalid active RevCity installation can invalidate the report. There is no automatic fallback or retry.

## Trust and supervision

`--vision-worker` takes only a normalized absolute path to an executable the
operator controls and trusts. Protect the binary and path ancestors from
replacement; never take this path from a document or untrusted configuration.
Layout sees the decoded page; each selected worker receives padded line crops. This is not
a sandbox. The launcher does not fetch anything when processing the page.

Use dedicated pipes with a single reader and writer. Drain output while
waiting for exit. Usage and image errors exit 2; processing failures and
observed cancellation exit 1. The opt-in flag is a caller signal, not proof
of human consent or a test that the page is synthetic.

The 180-second monotonic budget starts after argument validation and covers
stdin through stdout. `SIGINT`, `SIGTERM`, expiry or a change in the initial
direct parent requests cooperative cancellation. This is not a hard deadline
for platform I/O or helper cleanup; hard kills can leave descendants or scratch,
and bytes already written cannot be recalled. A supervisor owns containment,
reaping, and rechecking consent and source freshness before showing any report.
See [host grant and supervision](README.md#grant-and-revoke-on-the-host) and
[private OCR readiness](PRIVATE-OCR-READINESS.md); this draft does not approve
consumer deployment or private OCR.
