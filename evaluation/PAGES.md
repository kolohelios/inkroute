# Whole-page development benchmark

Does an unassisted draft preserve enough of a document to review? Run the
[packaged draft](../consumer/DRAFT.md) once on each of five invented pages,
without supplying labels, regions, order, transcription or template ID.
This measures the current print baseline, not a handwriting classifier.

```sh
# Portable: layout and manual routing only, no OCR engine or system fonts.
bash evaluation/pages.sh
# macOS 14+ with the native SDK, Arial and Apple Chancery installed:
bash evaluation/pages.sh --vision
```

Run from the Inkroute root with Nix. The script builds `.#draft` or uses a
trusted `INKROUTE_DRAFT_BIN` override. The native run compiles the local
Vision adapter once. Neither mode accepts external documents or requires a
model download, credentials or network inference. CI runs portable mode and
scorer tests, not the native font benchmark. The regular register smoke test
still checks native Vision independently.

## What enters the draft

[Rendering](page_fixtures.py) produces a 960×1120 grayscale image and a
separate ordered list of reference regions. Each box encloses the pixels
changed by an individual text layer, accounting for contrast and skew.
The [runner](page_runner.py) receives only the image and trusted executables.
It sends a metadata-free PNG through stdin from an empty working directory
with a cleared environment and the same page number for every invocation.
References are used only by the [scorer](page_scores.py). No rescue boxes,
manual reordering, alternative selection or retries.

The native pages use installed print and script fonts. The portable set uses
Pillow's default face throughout; compare results only for matching modes and
pixel hashes. Script typography does not simulate the variation of real hands.
These fixed development examples are neither a held-out set nor evidence of
historical accuracy. Keep future test documents, templates and hands separate.

## PNG decoder regression checks

The draft package decodes the restricted PNG profile in Rust. The
[packaged tests](test_png_cli.py) compare admission and grayscale hashes with
an [evaluation-only Python/Pillow reference](png_reference.py), including
all five filters, RGB rounding, split streams and malformed input. During
migration the two packages returned identical parsed reports for 24 calls
per mode (portable and Vision): the five font pages in grayscale and RGB,
seven deskewed rotations, four pen variants with script classification and
three pages with paragraph grouping. These are checks of the same synthetic
inputs, not additional accuracy samples.

## Field pair development suite

```sh
bash evaluation/pages.sh --field-pairs
bash evaluation/pages.sh --field-pairs --vision  # macOS
```

[`synthetic-field-pairs-v1`](field_pairs.py) runs the [opt-in command](../consumer/DRAFT.md#field-pair-candidates)
on the five original pages plus a second certificate, a note with one isolated
indent and two indented couplets. The original benchmark is unchanged. Only
PNG pixels and trusted invocation options enter the CLI. The ordered target
links stay with the scorer. Each end must match a distinct reference line
through the existing one-to-one alignment and IoU ≥ 0.5 gate. A correct
label → value link earns credit once. Extra, reversed and unattributed links
count as false positives; missing links count as false negatives even on
refused pages. `text_exact_pairs` additionally requires both normalized
readings to match and is omitted in layout-only mode.

On Apple Silicon both portable and Vision runs localized 54/54 lines and
proposed seven links. Five were correct (two birth certificate, three lantern
certificate); none were missed. **Both false links were in the poem.** The
other four original pages and isolated-indent note produced no links. Vision
read both lines exactly after normalization on all five correct links. These
are two development forms, not held-out evidence of field semantics,
historical handwriting accuracy or reduced review time.

## Side-by-side development suite

```sh
bash evaluation/pages.sh --side-fields
bash evaluation/pages.sh --side-fields --vision  # macOS
```

[`synthetic-side-fields-v1`](side_fields.py) tests the [across-gutter option](../consumer/DRAFT.md#side-by-side-field-candidates)
on eight complete pages. It uses the [same directed-link scoring](field_pairs.py)
as the stacked suite. References follow the detector's column order, not row
order. Only the scorer sees the links. In the four-row form with one value
removed, the other three links remain in the denominator even if the detector
withholds the entire set.

The portable and completed Apple Silicon Vision runs each localized 56/56
lines and proposed ten links:

| Page type | Correct | False | Missed |
| --- | ---: | ---: | ---: |
| Two complete forms | 7 | 0 | 0 |
| Form with a missing value | 0 | 0 | 3 |
| Aligned prose and short fragments | 0 | 0 | 0 |
| Ruled census and stacked certificate | 0 | 0 | 0 |
| Parallel verse with longer lines on the right | 0 | 3 | 0 |

Vision matched both normalized strings on all seven correct links. A separate
Vision run did not complete within the page budget; these counts describe
completed runs, not availability. The verse deliberately mimics form geometry.
The links are review suggestions, not evidence that the left column contains
labels. This suite does not test
spanning headings, historical handwriting or time saved in review.

### One missing value

```sh
bash evaluation/pages.sh --side-fields --allow-missing-value
bash evaluation/pages.sh --side-fields --allow-missing-value --vision  # macOS
```

`synthetic-side-fields-v2` keeps the same eight pages, directed targets and
link scoring. It requests [one unpaired label](../consumer/DRAFT.md#one-unpaired-label).
The marker is scored separately against the localized second label of the
incomplete form (`unpaired_tp`, `unpaired_fp`, `unpaired_fn`). Losing that
label entirely is a miss even if all remaining links are correct.

On matching portable and Apple Silicon Vision inputs, correct links went
from 7 to 10, misses from 3 to 0 and false links stayed at 3. Only the form
with one missing value gained links: `1 → 5`, `3 → 6`, `4 → 7`. The marker
correctly identified `line-2`. Both normalized readings matched on all ten
correct Vision links. The original parallel verse still produced false links.

**Separate negative control:** `gap_control` reports a ninth page outside
`pages`, `totals` and their elapsed time. Two independent stanzas imitate a
form with an interior gap. The portable detector proposed three false links
and one false marker where v1 abstained. Do not infer that an unpaired label
proves a value is missing. This is a development comparison, not a measure
of general form accuracy.

## Paragraph development suite

```sh
bash evaluation/pages.sh --paragraphs
bash evaluation/pages.sh --paragraphs --vision  # macOS
```

`synthetic-paragraphs-v1` uses [three separate print pages](paragraph_fixtures.py):
a spaced letter, aligned columns and first-line indentation with uniform
leading. Only the image enters the [packaged draft](../consumer/DRAFT.md#paragraph-candidates).
The [scorer](paragraph_scores.py) attributes lines by the same one-to-one
localization as the ordinary suite. `exact_groups` requires identical ordered
membership; page-level inversions measure order between groups separately.
`join_tp`, `join_fp` and `join_fn` count directed adjacent line pairs within
groups. Unmatched joins cost false positives; refusals retain all reference
groups and joins. Vision-only `text_exact_groups` also requires a non-null
normalized text match. Page edits still use the original line stream.

On Apple Silicon, portable and native runs each localized 28/28 lines with
zero inversions in 117 pairs, grouped 12/12 blocks exactly (5, 4, 3), and
recovered 16/16 joins with no extras. Vision matched 12/12 normalized group
texts and had 0/951 character and 0/182 word edits. With the same pixels and
worker, removing the two new fields reproduced each ordinary line report.
These are synthetic development results, not a measure of historical accuracy
or time saved in review. Do not pool them with the five-page suite.

## Tilted print development suite

```sh
bash evaluation/pages.sh --skew           # portable layout only; also runs in CI
bash evaluation/pages.sh --skew --vision  # native macOS Vision
```

`synthetic-skew-v1` renders one seven-line invented note at −6°, −4°, −2°,
0°, +2°, +4° and +6° (positive counterclockwise). It uses Pillow bilinear
rotation on each text layer. The portable font and native Arial differ;
compare only within a mode and check source hashes. For each page, run the
packaged command once normally and once with [automatic deskew](../consumer/DRAFT.md#automatic-deskew-for-tilted-print).
The two calls differ only by `--deskew`. No angle, geometry or expected text
enters recognition. A failed invocation stops the run. Valid refusals count.

`page_sha256` identifies the shared input. `ordinary` and `deskew` have
separate `raster_sha256`, `elapsed_ms` and `counts`. The scorer applies the
reported shift to each reference ink mask independently before measuring its
box in the analysis frame. This avoids treating the empty corners of a tilted
rectangle as ink. The same attribution and edit rules apply to each stream.
Uncorrected axis-aligned reference boxes can overlap; the geometry counts
measure separately reviewable rectangles, not character recognition. Source
envelopes and corrected worker frames are checked separately from scoring.

The runner checks the Rust transform against the [frozen Python implementation](deskew_reference.py),
which is not part of the draft package. During migration, the old and new
packages returned identical parsed reports for 26 calls per mode: ordinary
and deskew on all seven rotations, plus deskew with paragraph grouping on
five print, four pen and three paragraph pages. The native comparison used
one Vision binary throughout. These are regression checks, not new samples.

### First native observation

On Apple Silicon, all six tilted pages received nonzero corrections of the
expected sign, and the 0° control stayed unchanged. The baseline yielded one
merged proposal on each ±4° and ±6° page. The paired run gave:

| Metric | Ordinary | Deskew |
| --- | ---: | ---: |
| Individually localized lines | 19/49 | 49/49 |
| Merged proposals | 5 | 0 |
| Exact attributed names / dates | 3/7 each | 7/7 each |
| Normalized page character edits | 0/1,680 | 0/1,680 |

Vision could already read the flattened text. Here the gain was separate
source attribution, **not** fewer transcription edits. Portable localization
also went from 19/49 to 49/49. These are repeated rotations of one clean
layout, not independent notes, a supported angle range or historical evidence.

## Pen-stroke development suite

`--pen` selects `synthetic-pen-v1` **instead of** the five font pages. It asks
how the same invented five-line letter reads with and without extra slant and
with and without connecting strokes between adjacent lowercase letters.
These are four treatments of **one** script sample, not four writers, a
held-out set, or a test of handwriting versus print classification.

![Synthetic pen letter, no extra shear on the left and slanted on the right; separate above and joined below](pen-preview.png)

[Original paths](pen_strokes.py) define the glyphs. The [renderer](pen_fixtures.py)
uses Pillow without loading a font. It draws at 4× resolution, checks the
strokes for clipping, and downsamples to 960×800 grayscale. The two columns
above differ by a horizontal shear of 0.30 about each letter's baseline;
“upright” means no added shear, not perfectly vertical stems. The bottom row
adds a stroke across each lowercase join. Text, spacing, pressure, baseline
drift and per-letter scale are otherwise fixed. The preview is illustrative;
only full generated pages go to the packaged command. References use tight
final ink bounds and stay with the scorer. Never supply the variant ID to OCR.

```sh
bash evaluation/pages.sh --pen           # portable layout only, also in CI
bash evaluation/pages.sh --pen --vision  # native Vision on the same rendering
# With the bench function below and separately trusted workers:
bench --pen --compare-lines --revcity-worker "${runtime:?}/inkroute-revcity" \
  --revcity-pin "${INKROUTE_REVCITY_PIN:?}" > "$out/pen-scores.json"
```

### First paired observation

Apple Silicon, same four page pixel hashes in portable, Vision-only and
paired runs. Compare reported hashes before comparing results across Pillow
versions or machines. All 20 line instances were localized with no inversions.
Each worker returned text for every proposal. Vision-only and paired Vision
scores matched. Character edits below include line separators.

| Variant | Vision edits / 71 | RevCity edits / 71 |
| --- | ---: | ---: |
| Upright, separate | 13 | 20 |
| Slanted, separate | 11 | 15 |
| Upright, joined | 13 | 22 |
| Slanted, joined | 11 | 15 |
| **Total / 284** | **48** | **72** |

Vision read the date exactly in all four variants and the signature in three.
RevCity supplied no exact lines. Thirteen lines were exact in neither stream.
Word edits were 23/64 for Vision and 41/64 for RevCity. Slant reduced edits
for **both** workers here. This small repeated example cannot establish an
engine-selection rule, historical accuracy or human correction time. Do not
pool these counts with the five-page font suite.

### Continuous word strokes

![Synthetic letter with cursive words drawn as single strokes](cursive.png)

Run `bash evaluation/demo.sh` on macOS to see the old and new readings
in sequence. The [new drawing](cursive.py) uses the same five lines of
text as `pen_slanted_joined`, but each alphabetic word follows a single
path through the capital and lowercase letters. Dots and the crossbar are
separate marks. The [pixel tests](test_cursive.py) check for one dominant
8-connected body per word below gray 128 on the final raster, not just
connected control points. This example is separate from `synthetic-pen-v1`;
the four original variants and their scores are unchanged.

Inkroute's print layout localized all five lines on each page. In a sequential
Apple Silicon run with the same Vision worker, normalized character edits
were 11/71 on the earlier drawing and 1/71 on this one (a missing
period after “low”). Stroke shapes, weight, spacing and placement also
changed. This shows sensitivity to how the fixture is drawn, **not** an
engine improvement, a controlled estimate of the effect of joins or a
second independent writer.

## Reading `synthetic-pages-v2` JSON

- `pages` and `totals` report counts without images or transcriptions. Divide
  total edits by total reference units for micro-averaged error rates. Do not
  average page percentages. Portable mode omits OCR scores entirely.
- `char` and `word` compare all reference text in reading order against all
  returned nonblank text in **emitted** order. Apply NFKC, case folding and
  whitespace collapse, joining lines with a single space. Extra text counts;
  an empty draft costs the full reference. A merge may preserve every word
  yet lose structure. The scorer refuses comparisons above 100,000 normalized
  characters per side or four million character pairs; it never truncates.
- `geometry` counts reference regions and proposals. Positive-area contact
  determines misses, splits, merges and spurious boxes. Attribution requires
  a one-to-one intersection covering at least half the **union** of the boxes.
  Smaller one-to-one intersections count as `weak_overlap`. Inversions use only
  pairs of attributed regions on the same page. Zero pairs means no evidence.
- `fields` credits a name or date only for an exact normalized reading on its
  own attributed region. The denominator includes every target, even omissions.
  `cell_localization_proxy` counts individually localized census values, not
  recovered row/column identities. The v2 report adds `cell_structure`:
  `correct` requires an attributed line with the reference `[row,column]`;
  `exact_text` also requires exact normalized text (native mode only).
  `spurious` counts emitted cell tags without correct attribution, including
  swaps. The denominator is all target values, even if a limit withheld the
  lines. This measures delivered assignments, not just grid detection.
- `styles` scores each reference slot separately by rendered style, treating
  unattributed text as missing. These diagnostics do not sum to the page edit
  score. `unresolved_text` counts regions without attributable geometry;
  `missing_text` also includes attributable regions without a reading.
- Keep valid refusals such as `attempt_limit` in the denominator. Inspect
  `reasons`, `statuses` and `attempt_failures`. A broken invocation, invalid
  provenance or malformed report stops the run rather than dropping a page.
- `elapsed_ms` is observed subprocess wall time including layout, startup,
  transport and any OCR, not just model inference. Rendering, compilation and
  scoring are excluded. `review_seconds` is null: no human time was measured.

## First native observation

Apple Silicon macOS 27.0, Pillow 13.0.0, `print-columns-v3`, packaged command
from `19c1035c`. One run, not a CI threshold. Times vary with the machine.

| Synthetic page | Localized / reference | Character edits | Word edits | ms |
| --- | ---: | ---: | ---: | ---: |
| Birth certificate, print labels and script values | 6/6 | 0/103 | 0/17 | 1,255 |
| Ruled census, three script name/date rows | 1/9 | 0/127 | 0/22 | 1,149 |
| Script letter | 7/7 | 1/167 | 1/31 | 1,440 |
| Mixed parish register | 7/7 | 0/116 | 0/17 | 1,341 |
| Degraded print, 1.4° skew, uneven contrast and specks | 3/6 | 168/168 | 27/27 | 117 |
| **Total** | **24/35** | **169/681** | **28/114** | **5,302** |

The census produced four merged boxes (the headers and three rows). Its
flattened text was exact, but **0/6** values could be linked to individual
cells. Across all pages, **4/8** names and **4/8** dates were individually
correct. There were no inversions among 60 comparable pairs. The degraded
page yielded 78 proposals, 73 spurious, so the 32-attempt guard blocked OCR.
Reducing false proposals and preserving table cells are distinct from fixing
recognizer errors. Do not raise the guard or omit the page to improve scores.

## Isolated-speck filter comparison

A paired native run of `print-columns-v3` and `print-columns-v4` used matching
page pixel and Vision worker hashes. On the degraded page, proposals fell from
78 to 6, spurious boxes from 73 to 1, and five of six reference regions were
localized. The same 32-attempt limit allowed OCR to run. Five attempts returned
text and one returned `no_text`; the date remained missing. Character edits
fell from 168/168 to 18/168 and word edits from 27/27 to 3/27. The other four
pages retained identical counts, including the census merges. Overall edits were
19/681 characters and 4/114 words. These are development results, not evidence
of general noise tolerance or improved handwriting recognition.

## Ruled-grid comparison

With identical page pixel and Vision worker hashes, `print-grid-v5` localized
9/9 census regions versus 1/9 for `print-columns-v4`. Four merges became zero.
All six values were localized (previously none), assigned to their correct
cells and read exactly. Flattened text stayed at 0/127 character edits. The
other four pages retained their previous scores. Across the five pages, exact
attributed names rose from 5/8 to 8/8 and dates from 4/8 to 7/8. The degraded
page still missed a date. Overall edits stayed at 19/681 characters and 4/114
words. This single development grid tests neither general table recovery nor
historical handwriting.

## Faint-line recovery beside a dark mark

On the degraded notice, `print-grid-v5` proposed a 1×1 dark mark instead
of the faint date. A second, lighter speck two rows away kept that mark
through the isolated-pixel filter. The primary band then blocked faint-line
recovery across the page. `print-grid-v6` suppresses this kind of mark on
the layout copy only when there is independent evidence of a faint line.

Paired native Vision runs matched the worker and page pixel hashes. The
notice went from 5/6 to 6/6 localized and from 18/168 to 0/168 character
edits. The other four font pages were unchanged. The five-page total went
from 19/681 to 1/681 character edits and 4/114 to 1/114 word edits. All 35
regions were localized; all eight names and eight dates were exact. The
separate pen suite retained 48/284 character edits. This is a development
regression check, not a general accuracy estimate. The older deliberately
paler document smoke example still misses a line.

The optional modes share this layout change (`script-slant-v2` and
`compare-lines-v2`). Routing and scoring rules are unchanged. The historical
observations below used the prior layout.

## Slant-routing experiment

The runner checks `script-slant-v2` against the [frozen Python classifier](script_reference.py),
not the packaged Rust implementation. During migration the two packages
produced identical parsed reports on 19 portable and 19 native inputs (five
font pages, seven rotations without deskew, four pen variants and three
paragraph pages with grouping). Each mode produced 107 proposals. The native
run configured only Vision: 65 print, 33 cursive and nine unknown labels;
non-print lines stayed manual. The five native font pages alone cost 313/681
normalized character edits in both versions. This tests parity, **not** better
routing or the performance of a two-worker installation.

`script-slant-v1` was a negative result against the `print-grid-v5` Vision
baseline. Keep the default Vision route. Reuse one packaged binary and one native
Vision worker from the [draft instructions](../consumer/DRAFT.md) for both
runs. The optional second route requires an independently pinned RevCity
installation. No model or new downloads are required by ordinary CI.

```sh
bench() {
  nix develop --no-update-lock-file .#document --command python3 -B -m evaluation.pages \
    "$draft/bin/inkroute" --vision "$out/inkroute-vision" "$@"
}
bench > "$out/baseline.json"
bench --classify-script --revcity-worker "${runtime:?}/inkroute-revcity" \
  --revcity-pin "${INKROUTE_REVCITY_PIN:?}" > "$out/routed-scores.json"
```

A paired Apple Silicon run matched all five page hashes, launcher and Vision
worker hashes, and all geometry counts. The `routing` matrix attributes one
classification per localized reference, not per attempt. Of 18 print targets,
17 were called print and one date was missed. Of 17 script targets, 13 were
called cursive and four were unknown. `attempts_by_engine` includes every
reported attempt, even on unmatched proposals. One extra proposal was manual.

| Native development run | Character edits | Word edits | Exact names | Exact dates | Observed time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Vision for every proposal | 19/681 | 4/114 | 8/8 | 7/8 | 9.4 s |
| Routed: 17 Vision, 13 RevCity, 5 manual | 183/681 | 50/114 | 1/8 | 2/8 | 113.8 s |
| Routed without RevCity configured: 17 Vision, 18 manual | 331/681 | 58/114 | 1/8 | 2/8 | 4.6 s |

All six census values kept the correct row and column but exact readings fell
from six to zero. Manual omissions count against the page, not as worker
errors. Times include startup and per-dispatch checks, not human review.
Matching a rendered style does not establish which recognizer will make fewer
errors. These are two synthetic fonts, not historical hands. The runtime pin
in the benchmark header is the requested pin; dispatched RevCity attempts
must also carry that digest. An invalid report aborts the evaluation.

## Paired line comparison

With the `bench` function and trusted workers above, run:

```sh
bench > "$out/vision-scores.json"
bench --compare-lines --revcity-worker "${runtime:?}/inkroute-revcity" \
  --revcity-pin "${INKROUTE_REVCITY_PIN:?}" > "$out/paired-scores.json"
```

`mode: "comparison"` reports `apple_vision` and `revcity` independently in
`counts` and `totals`. The scorer projects each engine's attempts in the same
page order through the unchanged page scorer. No merged or best-case score.
The benchmark verifies each attempt's worker digest against the run's digest.
`pairs` has two denominators:

- **Every emitted proposal**, even spurious ones: normalized nonblank
  `agreement`, `disagreement`, `single_text` or `neither`. The separate
  `revcity_not_dispatched` counter overlaps these outcomes: it counts
  `unavailable` without a runtime digest, e.g. a padded aspect refusal.
- **Every reference target**: `both_exact`, `vision_only_exact`,
  `revcity_only_exact` or `neither_exact`. Require a one-to-one localized
  match. Omissions and blocked pages count as neither exact. These are counts
  of delivered readings, not head-to-head wins. Check each engine's statuses.

In a paired Apple Silicon run, all five page hashes, the launcher and Vision
worker matched the Vision-only control. The Vision counts were identical.

| Engine | Character edits | Word edits | Exact names | Exact dates |
| --- | ---: | ---: | ---: | ---: |
| Vision | 19/681 | 4/114 | 8/8 | 7/8 |
| RevCity | 401/681 | 102/114 | 0/8 | 0/8 |

The engines disagreed on all 34 proposals with text; neither returned text
for the extra proposal. No RevCity attempt was blocked. Of 35 reference
targets, 33 were exact only in Vision, none only in RevCity or in both, and
two in neither. Observed total subprocess time was 331 s paired versus 6.8 s
Vision-only, including repeated runtime checks. This does not measure human
review effort or establish which engine helps on historical handwriting.
