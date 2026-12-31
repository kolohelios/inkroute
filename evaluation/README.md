# Document evaluation

For the results across protocols, see the [experiment log](../docs/research/experiment-log.md)
and [engine comparison](../docs/research/engine-comparison.md).

For [mixed-page drafts](MIXED.md), inspect independent plain text, diagram
and form candidates, local engine disagreements and review overlays.

For [synthetic structure overlays](STRUCTURE.md), compare full color with
its grayscale control and inspect shape, ruling, texture and text proposals.

For the [Bentham historical handwriting comparison](BENTHAM.md), keep
whole-page results separate from assisted crops and measure missed lines,
incorrect words and added review work. Public previews stay outside the tree.

For the optional [POPP historical census layout pilot](POPP.md), use the
separate public layout mode. It runs without OCR, never downloads data
implicitly and does not put historical pages in the checkout.

For the [local VLM experiment](VLM.md), use `bash evaluation/vlm.sh` to
prepare and validate synthetic inputs without model inference. Model-backed
runs require a separately provisioned local runtime. Neither this command
nor the experimental draft CLI accepts a remote provider.

## Synthetic document smoke test

For a scored baseline across certificates, census rows, letters, registers and
noisy print, see the [whole-page benchmark](PAGES.md). It runs the packaged
`inkroute draft` command without fixture annotations.

For the separate, opt-in [RevCity VM feasibility checks](vm/README.md),
no document, model or guest installation is needed.

![Synthetic register with a heading, date, script name and faint filing note](register.png)

Run `bash evaluation/document.sh` from the repository root. The required CI
matrix runs this test without Kinledger, model downloads, cloud OCR or API keys.
No RevCity runtime or pin is needed for this invocation. The PNG is fixed;
there is no input-document option. The `document` Nix shell
provides Pillow to decode the fixture and independently verify crop hashes.
Pillow is not part of the CLI package.

## Terminal walkthrough

Run `bash evaluation/demo.sh` from the repository root on macOS 14+ with
Nix flakes, the native Swift toolchain and SDK, Arial and Apple Chancery.
The script builds `.#draft` and compiles a temporary Vision worker. Nix may
fetch build dependencies; recognition runs locally. The script accepts no
document paths and writes no report file. **It prints synthetic OCR text to
the terminal**, unlike the count-only page benchmark. Use `--layout-only`
on Linux or macOS to see manual lines with portable fonts and no worker.

Each of five drafts gets one full PNG: the synthetic birth certificate,
ruled census, font letter and the same pen letter twice. Compare the
[original glyph joins and continuous word strokes](PAGES.md#continuous-word-strokes).
The same print policy and paragraph, stacked and side-by-side suggestions
apply to every page. The terminal view keeps line IDs in report order, marks
cell positions, groups multiline paragraphs with spacing and lists proposed
links separately. A line with a reading can still be wrong. A refusal or a
failed worker is shown as such, not retried. An invalid report or invocation
stops the walkthrough with a nonzero exit; earlier pages may already be visible.

Only after each draft returns does the harness compare it with the synthetic
reference. `Reference (line-N)` shows the expected text for a localized
mismatch after Unicode normalization (NFKC), case folding and whitespace
collapse, not a correction applied to the draft. Unattributable reference
lines are shown separately. The [whole-page scores](PAGES.md) count normalized
character edits in emitted order, including extra text. They do not measure
review time, validate proposed links or establish historical handwriting accuracy.

## Unassisted synthetic print

The script first runs [four page drafts](draft.py) using rearranged print from
this fixture. Two include a faint filing note after or between primary lines.
The third lightens the note to a minimum gray of 230, beyond both detectors. Only pixels, dimensions, page number, trusted paths and a synthetic
grant enter [`draft_page`](../consumer/README.md#experimental-page-draft).
The fixture builder keeps the reference boxes and text for scoring. There is
no manual recovery in this pass.

Both platforms check exact detected crops, padding, order, verbatim replies,
provenance and attempt counts with a fake worker. Its tokens test transport,
not accuracy. With no worker configured, every detected line stays manual.
For the first three pages, compare with the original detector and require
identical primary boxes.
The draft must recover the first two notes within three pixels of each ink
edge and leave the third uncovered. Incorrect geometry, extra or reordered
detections fail the fixture check before scoring. On macOS, Vision reads the
actual draft crops. Compare normalized edits per reference line summed over
the **whole** page, reusing the same primary readings for both scores. Each
omitted `Filed 1863` costs 10 character and two word deletions. Uncovered
rectangles include background; the detector does not know a note is missing.
These are regression fixtures, not independent held-out pages. Diagnostics go
to stderr, leaving the assisted register JSON output unchanged.

The fourth page places aligned and staggered lines across a clear gutter on
an odd-width page. The original `Mixed` detector merges the top pair and
inverts the lower pair. Require four separate primary boxes in left-column
then right-column order, exact gutter edges and matching crop hashes against
the placement references. Score Vision only on the new draft here: the old
merged crop did not undergo OCR, so there is no measured OCR comparison.

## Assisted register

1. The packaged planner must request segmentation for the whole mixed page.
2. The Rust layout API must locate the title, date and script name in order.
   The faint filing note is deliberately below the detector's ink threshold.
   The test checks that its area remains uncovered. A simulated reviewer adds
   that one manual box and supplies labels. This is **not** automatic recovery.
3. Pass the reviewed regions and raw page pixels to the experimental
   [`run_page` reference host](../consumer/README.md#experimental-reviewed-page-host).
   The driver simulates consent by creating a host-local, one-shot `PagePermit`
   for the exact reviewed fixture. This is a host signal, not human consent or
   approval for real material. The host replans using the **detected** rectangles
   for the first three lines and the manual box for the fourth. It crops before adding white padding, never
   sending the full page or adjoining pixels to a worker. The layout driver
   does no OCR; the host uses the
   [opt-in `.#recognition` package](../tools/inkroute/RECOGNITION.md) with pinned
   local workers. The smoke test checks the returned page, region origins,
   crop bounds and hashes, worker launcher hashes, ordered attempts and each
   attempt's runtime provenance. It does not run OCR again to score the text.
4. Linux exercises the no-engine path: every line remains manual. Hosted macOS
   runs real Vision on the three printed fields. Allow at most one normalized
   character edit per field and require all digits to match. With no RevCity,
   the script comparison stays manual rather than silently using Vision alone.
5. To exercise both real workers on Apple Silicon, run
   `bash evaluation/document.sh "$runtime"` with the trusted external runtime
   and `INKROUTE_REVCITY_PIN` exported from its
   [separately recorded pin](../adapters/revcity/README.md#record-and-verify-a-runtime-pin).
   The shell wrapper uses the physical runtime root and keeps its startup pin
   check. The Python CLI reads the explicit pin only when RevCity is configured,
   passes it to `run_page`, and does not resolve a supplied RevCity launcher
   alias. The host rechecks the runtime before and after each dispatched
   RevCity attempt (up to 30 seconds per verification, plus repeated launcher
   hashing and OCR), not just at startup. This adds wall-clock time and is a
   measured check, not full replacement protection or live user consent.
   Both workers must return text for the identical script crop, and at least
   one must be within two edits of the fixture name. Both candidates remain
   visible; the test does not select a transcription.

For revocation cases use the [portable host tests](../consumer/README.md#experimental-reviewed-page-host),
not this smoke run. The host caller owns revocation before dispatch or during
active work. Observed revocation withholds the whole report; OCR revocation
or a host deadline uses [stdout disconnect](../tools/inkroute/RECOGNITION.md)
with a sole host reader for cooperative cancellation, not atomic publication.
It cannot recall bytes already delivered or guarantee termination after a hard
kill. A caller must still recheck consent and review state before display or
separately approved persistence.

## Inspect the review report

```sh
set -o pipefail
INKROUTE_DOCUMENT_JSON=1 bash evaluation/document.sh | jq .
# For both local workers on Apple Silicon:
INKROUTE_DOCUMENT_JSON=1 bash evaluation/document.sh "$runtime" | jq .
```

With this setting the Python driver emits one JSON report on stdout, and only
if `run_page` returns a report and all smoke assertions pass. Refusal or failed
validation produces no JSON report; check the exit status. Human diagnostics
go to stderr; the driver writes no report file. On Linux, inspect the four
manual steps and empty `attempts` arrays. On macOS, inspect `pixel_bounds`,
`padding`, `crop_sha256` and the attempts on executed steps. With both workers,
the script-name step lists Vision then RevCity for the same crop.
`worker_sha256` identifies only the local launcher or executable, not its
interpreter or model. The driver independently checks `runtime_sha256` against
the lowercase supplied pin for RevCity and requires JSON `null` for Vision.
The host can also return non-dispatched attempts with a `null` runtime digest,
but this smoke test requires text for all configured attempts.

`register.png` is an invented 1000 × 500 grayscale page rendered for Inkroute
with Pillow, Georgia, Georgia Bold and Snell Roundhand. It contains no original
records or font files. This is a regression fixture, not held-out evidence of
historical handwriting accuracy or a production OCR workflow.

# Synthetic line evaluation v1

This harness checks how to measure layout and OCR. It is **not** evidence for
turning on automatic routing. No scans, user files, fonts or weights are
included. The test driver is a Cargo example, not a new `inkroute` command.

## Run

From the repository root, run the standard-library scoring tests on either
platform (also run on both hosted runners):

```sh
python3 -B evaluation/test_metrics.py
```

For real attempts, provision the [external RevCity runtime](../adapters/revcity/README.md)
on Apple Silicon. Use a trusted checkout and runtime path, and follow the
[pin instructions](../adapters/revcity/README.md#record-and-verify-a-runtime-pin)
to inspect the trusted initial installation, verify it and export
`INKROUTE_REVCITY_PIN` from the separate trusted record. The line evaluation
below checks the pin once before the run, not at each worker launch; the
reviewed-page smoke test above additionally verifies around each RevCity
invocation. A pin check failure stops the run without fallback or automatic
re-pinning. The Mac also needs the Swift SDK, the fonts specified in `run.py`
and the Nix shell dependencies.
Pass the external runtime directory, not a model file. Run each split separately:

```sh
bash evaluation/check.sh "$runtime" development > /tmp/inkroute-dev.json
bash evaluation/check.sh "$runtime" held_out > /tmp/inkroute-held.json
```

`--review-times /path/to/times.json` after the split optionally supplies actual
human review seconds by field ID, for example `{"v2/name": 7.5}`. Use only the
selected split's IDs. Unmeasured fields and an incomplete total are `null`.
Worker latency is never substituted for human time.

## Protocol

- `GROUPS` in `run.py` is the fixture manifest: invented names and dates,
  stock macOS fonts, grayscale levels and reference labels. Each synthetic
  volume has one print font and one script font representing a simulated hand.
  `v1` is development; `v2` and `v3` are held out. A hand or volume crossing the
  split fails validation. Font-rendered script is **not handwriting**. Never
  tune on the published held-out results; reserve new groups for future changes.
- Pillow renders two disjoint 800 × 100 slots per 800 × 250 page, with blank
  gutters. The report records each crop's SHA-256 since font rendering may
  differ by OS. Both workers get exactly the same reference bytes, once each,
  via the Rust `Crop::recognize` boundary. Worker status, text, elapsed time
  and macOS `/usr/bin/time -l` maximum RSS in bytes are recorded per attempt.
  RSS is a high-water mark for a fresh driver invocation, not summed memory.
- `Crop::segment` scans the whole synthetic page. A positive-area intersection
  with a reference slot counts as a hit. Zero hits is a miss; multiple boxes
  in a slot are a split; a box touching multiple slots is a merge; a box with
  no slot is spurious. Reading-order inversions are counted among one-to-one
  pairs only. This tests detection, not box tightness or table accuracy.
- `reviewed` uses the fixture labels, not new human annotations. `automatic`
  is a deliberately weak frozen baseline: print if at least 4% of crop pixels
  are below 128, cursive otherwise. Both call the actual `inkroute plan` with
  both engines declared available. `planned` names the selected engines;
  `outcomes` replays their observed attempts including failures, without
  fallback, re-execution or choosing the better transcript after scoring.
- `layout_gated` replays the automatic route only for one-to-one matches.
  Unmatched slots receive empty text. This isolates lost coverage; it does
  **not** claim OCR was run on detector-sized boxes. Route timings sum the
  selected worker calls only, not rendering, segmentation or reviewer time.
- Character and word error rates divide summed line-wise Levenshtein edits by
  summed reference units. A missing line costs every reference character and
  word. Raw characters are Unicode code points; words split on whitespace.
  Normalization applies NFKC, case folding and whitespace collapse. Names and
  dates are whole-field exact matches. No substitutions for dates or accents.

## First held-out run (macOS 27.0, arm64)

Four slots, two simulated hands, 45 normalized characters, 10 words. Both
workers returned text for every reference crop. No review times were collected.
These small counts describe one smoke test, not a ranking on historical material.

| Strategy | Character edits | Word edits | Exact names | Exact dates | Worker time | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Vision | 0/45 | 0/10 | 2/2 | 2/2 | 820 ms | 39.8 MiB |
| RevCity | 22/45 | 8/10 | 0/2 | 0/2 | 14713 ms | 739.9 MiB |
| Reviewed labels | 4/45 | 3/10 | 1/2 | 1/2 | 7773 ms | 736.6 MiB |
| Automatic labels | 22/45 | 8/10 | 0/2 | 0/2 | 14713 ms | 739.9 MiB |
| Layout-gated automatic | 22/45 | 8/10 | 0/2 | 0/2 | 11111 ms | 739.9 MiB |

The heuristic labeled both printed fields as cursive. Segmentation missed the
faint date `21 May 1816` (gray 150); Vision read it on the reference crop.
The missing date costs all 11 characters, coincidentally the same edit count
as RevCity's `e3`. The separate omission count matters. There were no splits,
merges or spurious boxes and just **one** comparable reading-order pair, with
no inversion. Do not infer reliable reading order from that single pair.

## Complete-page acceptance target

The [roadmap](../ROADMAP.md) targets a local-first workflow from an authorized
whole page to a reviewable structured draft: a handwritten historical census
with rows and columns, a typed certificate with named fields, and a handwritten
letter with ordered text blocks. This is a future evaluation, not a capability
demonstrated by the smoke tests above.

- **Unassisted first pass:** Start with the page alone, with no supplied labels,
  crops, reading order, or engine decisions. Freeze the draft before review.
  Against independent references, score structure, reading order, and text or
  field accuracy over the whole page. Count omitted regions and explicit
  abstentions separately; neither earns transcription credit.
- **Assisted recovery:** Report a separate result after reviewer intervention.
  Count added or repaired regions, reordered content, candidate selections, and
  text corrections. Measure actual review time and edits to reach an accepted
  draft, and compare with manual transcription to the same review standard.
- **Alternatives and provenance:** Report how often alternatives are offered,
  contain the reference, and are selected by reviewers; do not credit a correct
  unselected alternative as first-pass text. Trace draft entries and alternatives
  to source regions, local engine attempts, and reviewer changes.
- **Held-out evaluation:** Group related pages by document, volume, hand, or
  template so no group spans development and held-out splits. Report
  results by page type with denominators, failure modes, and limits on
  generalization. Use synthetic fixtures now. Later, evaluate approved,
  licensed public historical pages separately outside the repository.
