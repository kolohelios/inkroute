# Standalone synthetic page draft

**Separate public benchmark mode:** `inkroute draft --allow-public-layout --page N`
accepts the same bounded PNG and emits the same worker-free v1 report.
It accepts no other flags, not even the synthetic grant. It permits layout
assessment on authorized public benchmark pages only, with no OCR, routing
experiments or annotations. See the [POPP pilot](../evaluation/POPP.md).
The synthetic instructions below do not authorize private document processing.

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

Direct Vision run (macOS, with or without the Nix shell):

```sh
bash adapters/vision/swiftc.sh -O adapters/vision/VisionWorker.swift adapters/vision/main.swift \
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

## Paragraph candidates

Add `--paragraphs` to any draft invocation. The packaged CLI sends ordered line
geometry, the grid's top edge if present, and resolved line text to the
[local Rust grouping pass](../tools/inkroute/src/paragraphs.rs). No new layout
or recognition attempts run. Only the v1 report gains `paragraphs_version: 1`
and `paragraphs` (inside `draft` for `--deskew`). No emitted lines means `[]`.

- Each `id` (`paragraph-1`, …) links to contiguous `line_ids`. Together they
  cover every emitted line once in draft order, never crossing columns, cells
  or an empty grid. `pixel_bounds` encloses those lines tightly in the same
  coordinate space; `column` and `cell` match their lines. For deskew, use the
  member lines to find individual source envelopes, not the paragraph box.
- `start_reason` records `page_start`, `column_change`, `cell_change`,
  `grid_break`, `y_overlap`, `size_jump`, `horizontal_separation`, `vertical_gap`,
  `first_line_indent`, `left_shift` or `short_lead`. Geometry alone determines
  the breaks. Unusual spacing, headings, hanging indents and missed lines can
  produce incorrect groups. Review boundaries against the image.
- `text` joins verbatim line strings with one ASCII space only if every member
  has status `text` and nonblank content. Otherwise it is null, including in
  comparison mode. No hyphen repair, gap filling, ranking or approval. The
  original line records and attempts remain authoritative for review.

## Field pair candidates

Add `--field-pairs` to suggest a label above an indented value, as on a
certificate. This adds `field_pairs_version: 1` and `field_pairs` to the v1
report (inside `draft` with `--deskew`). The ordinary report is unchanged
without the flag. This example links two lines; read their text, alternatives,
failures and provenance from the original `lines` array.

```json
{"id":"field-1","label_line_id":"line-2","value_line_id":"line-3","column":1,"pixel_bounds":[89,276,439,134],"reason":"repeated_indent"}
```

The [Rust pass](../tools/inkroute/src/report/fields.rs) looks for at least
two consecutive stacks in the same column. Each has a short lead line and a
lower, indented line with overlapping horizontal span. Similar left edges,
line heights and spacing must repeat, with larger gaps between stacks. The
pass skips isolated or competing links and detected grid pages. An empty
array means no proposals, including when the layout withheld all lines.

- Each link uses two adjacent lines in reading order, with no reuse. The box
  tightly encloses both in analysis pixels; use the individual source envelopes
  for deskew. Paragraph grouping is independent.
- Geometry alone drives these suggestions, even for manual or comparison
  lines. No additional OCR, selected alternative, field type or normalized
  value is implied. A link says nothing about the accuracy of either reading.
- This pass skips side-by-side, multi-line and isolated fields. Indented
  verse can look exactly like a form. Review against the image; see the
  [development examples and false links](../evaluation/PAGES.md#field-pair-development-suite).

## Side-by-side field candidates

Add `--side-fields` when labels may be in a left column and their values in
a right column. It adds `side_fields_version: 1` and `side_fields` to the v1
report (inside `draft` for deskew). It can run alongside `--field-pairs` and
`--paragraphs`. Each is an independent suggestion, not a chosen interpretation.

For example, on a three-row form, the first proposal links the first line of
each column. The original `lines` array still reads down the left column,
then down the right. Review text, alternatives and failures on those lines.

```json
{"id":"side-1","label_line_id":"line-1","value_line_id":"line-4","pixel_bounds":[15,20,255,10],"reason":"aligned_columns"}
```

The [Rust pass](../tools/inkroute/src/report/side.rs) requires a detected
full-height gutter, at least three lines on each side and equal counts.
It checks aligned left margins, compact labels, mostly longer values and
space between rows. Each pair must overlap vertically by at least half the
shorter line's height. `pixel_bounds` tightly encloses both boxes and the
gap in analysis coordinates. For deskew, consult each line's source envelope.

With `--side-fields` alone, links cover all emitted lines or none. A missing row on one side can therefore
hide otherwise valid links. Grids, blocked drafts and pages without an accepted
gutter return `[]`; a spanning heading can prevent gutter detection. No extra
crops, OCR, text selection or change in reading order occurs. Two unrelated
lists may look like a form. Check the [synthetic benchmark](../evaluation/PAGES.md#side-by-side-development-suite)
for examples and failure cases.

### One unpaired label

Use `--side-fields --allow-missing-value` to request `side_fields_version: 2`.
The draft version does not change. This mode adds `unpaired_label_line_id`
inside the same report as `side_fields`. It is null on complete forms and
when the pass abstains. A non-null ID points to an existing left-column line
with **no detected counterpart**. It does not establish that a value was
blank on the page. Check the original image for missed or faint writing.

The left column must contain exactly one extra line, between matched rows,
with no vertical overlap with any right-column line. At least three pairs
must remain. The unpaired label still has to fit the column's margin, size
and row spacing. If any required match fails, all links are withheld. An
OCR failure on a detected line is not a missing line. Equal counts use the
same rules as v1.

For example, with labels `line-1` through `line-4` and the second value
undetected, links can be `1 → 5`, `3 → 6`, `4 → 7` with
`unpaired_label_line_id: "line-2"`. No substitute text, crop or new line
is generated. Link IDs still run from `side-1` in row order.

## Automatic deskew for tilted print

For a nearly upright synthetic print page, add `--deskew` to either ordinary
example above. This is a separate CLI mode, with optional Vision, **not**
compatible with script routing, comparison or RevCity arguments. No angle,
boxes or labels are accepted. Authorize the source and analysis of its
corrected copy before launch. The one-shot Rust `DraftGrant` binds the decoded
source before analysis; it does not independently authenticate that source.
The command runs one layout pass and never retries a second OCR orientation.
[Rust deskew](../tools/inkroute/src/deskew.rs) estimates and applies the shear
and maps detected boxes back to source coordinates in-process. No worker
receives the full page for deskew.

**Expect a version 2 envelope even when the image is unchanged.**

- `draft_version: 2`, `baseline: "deskew-v1"`, `review_required: true`,
  `page`, `width`, `height` and `page_sha256` refer to the original decoded
  grayscale page. `transform` gives `slope_per_mille` (signed integer y
  displacement per 1,000 x pixels, positive downwards) and `reason`.
- `draft` is the ordinary v1 report in **analysis coordinates**. Its height
  and grayscale digest describe the corrected raster. All `pixel_bounds`,
  planner boxes, cells, gutters, gaps and crop hashes in it use that frame.
  The OCR worker sees the padded corrected crop, not a rectangular source crop.
- `source_detected[i]` is the tight axis-aligned source envelope of pixels
  contributing to `draft.detected[i]`, even if a limit withheld all lines.
  Envelopes can overlap and include neighboring text. Do not use them for
  extraction or to calculate uncovered pixels. For an exact highlight or to
  map `draft.uncovered`, invert the shift separately for each pixel column.

For zero-based column `x`, let `q(x) = floor((slope_per_mille * x + 500) / 1000)`.
Set `end = q(width - 1)`. A source pixel `(x,y)` moves to
`(x, y + max(0,end) - q(x))`. Subtract this offset to map back; ignore positions
outside source rows `[0,height)`. Output height is `height + abs(end)`; added
paper is white. This vertical shear preserves all source samples but is not
a rotation: glyphs and vertical rules may still lean.

The estimator samples at most 128 columns and 32,768 dark-run ends below
gray 208. It scores alignment at integer slopes −120 through +120 and requires
multiple separated peaks and a distinct improvement over zero for correction.
`corrected` means a shift was applied, not that it was correct. `no_skew`,
`insufficient_evidence` or `size_limit` give slope zero and the unmodified
page. The expanded raster must fit the usual dimension and pixel limits.
This is not 90° orientation detection, perspective correction or dewarping.
Sparse writing, multiple slopes and ruled tables can mislead the estimator.
See the [paired skew benchmark](../evaluation/PAGES.md#tilted-print-development-suite).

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

The [Rust classifier](../tools/inkroute/src/script.rs) measures stroke paths
at two scales. Rust first classifies unpadded lines during page preparation.
Before dispatch the Rust grant recomputes each classification from the same
unpadded pixels. A failed check or any mismatch in kind, reason or slant
discards the draft rather than producing an `unknown` reading.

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

## RevCity alternatives on detected lines

Add `--revcity-evidence` to either synthetic command above with a configured
RevCity worker and independently verified pin. The runtime must include the
[evidence protocol](../tools/inkroute/RECOGNITION.md#single-line-revcity-evidence-local-recognition).
Do not repin an existing installation merely to clear a mismatch. The flag is
invalid for print-only, deskew and public layout. It never changes routing.

The v1 report adds `revcity_evidence_version: 1` even on blocked pages. Only
RevCity attempts gain `alternatives`: either null or a [bounded CTC summary](../evaluation/ALTERNATIVES.md#how-to-read-the-report)
with `calibrated: false`. Use the enclosing line's ID, pixel bounds, padding and
crop digest, and the attempt's worker and runtime digests. Character intervals
are **model steps**, not page coordinates. Word offsets are half-open UTF-8
byte ranges in that attempt's verbatim `text`. Do not replace it with a higher
ranked reading or join word candidates into a new line. Comparison still has
no winner. Without the flag neither new key appears.

One supervised evidence call replaces the scheduled RevCity call on the same
padded pixels. No fallback, retries or extra crops. Null can mean greedy-only
output (including unsupported codecs or too many steps), no text, refusal or
failure; check `status`. Invalid binary replies do not provide usable text.
The same page deadline and report cap apply; integrity failure, revocation or
an oversized report withholds the page, not just the alternatives.

## Input and output

- Supply `--allow-synthetic-draft` each time and a decimal `--page` from 1 to
  4,294,967,295. Send one PNG on stdin and close it: at most 8 MiB, 1–10,000
  pixels per side, at most 4,194,304 pixels total. Only non-interlaced 8-bit
  grayscale or RGB, with `IHDR`, up to 4,096 `IDAT` chunks, and `IEND`;
  no alpha, metadata chunks or trailing bytes. The [Rust decoder](../tools/inkroute/src/png.rs)
  checks every chunk CRC, one complete zlib stream and the exact filtered
  scanline size. It reverses all five PNG filters and converts RGB to 8-bit
  grayscale before hashing. The draft runtime no longer requires Pillow.
- Stdout is the report, **not a log**: one LF-terminated UTF-8 JSON object,
  capped at 16 MiB, with integer `draft_version: 1` (or the version 2
  [deskew envelope](#automatic-deskew-for-tilted-print)). It contains verbatim OCR
  text; keep it out of logs and telemetry. Keep stderr separate. Accept only
  exit 0, EOF and one complete report; discard partial output or files left
  by any failure or cancellation. Review locally; do not auto-accept or publish.
- In the v1 report expect `review_required: true`, `baseline` (default
  `"print-grid-v6"`), `page`,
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
The [native Rust CLI](../tools/inkroute/src/draft_cli.rs) handles the PNG,
layout and report in one process. Each selected worker receives padded line
crops via the package's private recognizer. Only RevCity verification needs
host Python; Vision and manual drafts run without starting Python. The package
fixes the recognizer, verifier and interpreter paths at build time. This is
not a sandbox. The launcher does not fetch anything when processing the page.

Use dedicated pipes with a single reader and writer. Drain output while
waiting for exit. Usage and image errors exit 2; processing failures and
observed cancellation exit 1. The opt-in flag is a caller signal, not proof
of human consent or a test that the page is synthetic. Unlike the Python
reference, the native command withholds the entire page if the recognizer
process itself dies by signal. Ordinary reported worker failures remain visible
in their original positions.

The 180-second monotonic budget starts after argument validation and covers
stdin through stdout. `SIGINT`, `SIGTERM`, expiry or a change in the initial
direct parent requests cooperative cancellation. In-process PNG decoding and
analysis can finish before the next checkpoint. This is not a hard deadline
for platform I/O or helper cleanup; hard kills can leave descendants or scratch,
and bytes already written cannot be recalled. A supervisor owns containment,
reaping, and rechecking consent and source freshness before showing any report.
See [host grant and supervision](README.md#grant-and-revoke-on-the-host) and
[private OCR readiness](PRIVATE-OCR-READINESS.md); this draft does not approve
consumer deployment or private OCR.
