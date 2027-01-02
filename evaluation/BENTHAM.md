# Bentham handwriting: localization versus reading

An optional local evaluation, not a fixture, training input, cloud run or CI
job. Do not replace the validation artifact with a private page. The checkout
contains no historical pixels or transcripts. Results: [E35](../docs/research/experiment-log.md#e35--writing-on-tinted-paper).

## Source and scope

Joan Andreu Sánchez, Alejandro H. Toselli, Verónica Romero and Enrique Vidal,
[ICDAR 2015 HTRtS](https://doi.org/10.1109/ICDAR.2015.7333944),
[competition release](https://doi.org/10.5281/zenodo.248733) and Sánchez,
[Bentham R0](https://doi.org/10.5281/zenodo.44519). Ground truth by
[tranScriptorium](https://doi.org/10.1109/DAS.2014.23), UCL Bentham Project.
The [unofficial dronefreak mirror](https://huggingface.co/datasets/dronefreak/Bentham-HTR/tree/db4395ccc889bf6abbe53c8ad732004977ba82a1)
provides scaled page previews and corresponding line polygons under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). We decode the
`default` validation previews, discard metadata and encode RGB PNG. Do not
use `overlay`, the original photo dimensions, or the separate line split.
The reference is the published annotation, not a claim that all marginal
writing or deleted text should appear in it. Avoid treating distance from it
as an adjudicated count of hallucinations.

- First three rows by file order: development. Compare the merged #88 package
  with the new package using identical images, initial workers and runtime pins.
- Rows four through six: a follow-up selected before looking at those pages.
  Keep both groups separate. Neither is a new collection or an independent
  writer split. Do not select pages based on legibility or router success.
- Only the PNG is available to recognition. Match after execution without
  passing reference boxes, line counts, spellings or filenames into the engine.
  Count every extra proposal, omission, unsuccessful attempt and failed page.
- Page score: concatenate the independent Vision band readings in emitted order,
  with one space between bands and empty strings for missing readings. Do not
  include omission markers or concatenate successful detail crops. Normalize
  with NFKC, case folding and whitespace collapse. Report character edit
  distance and word edit distance (Unicode alphanumeric runs, no underscores)
  against `text`, divided by the corresponding number of reference units.
- Line coverage: use `text` and `writing` items, not whole nodes, fields or bands.
  Convert each reference polygon to its inclusive pixel envelope. Maximize
  one-to-one matches at IoU ≥ 0.5, then total IoU, using the [existing scorer](popp_scores.py).
  Score the original Vision attempt on matched lines separately, never as a
  replacement for the page score. A matched envelope may contain another line.

## Reproduce locally

Use a fresh private directory outside the checkout and an evaluator environment
with Python 3.11, Pillow 11.3.0 and PyArrow 22.0.0. Review source terms first.
Run from the repository root. `RUN` should be fresh for each package; reuse
the same verified Parquet file. Acquisition is separate from recognition.

```sh
umask 077
export RUN=$(mktemp -d /private/tmp/ink-bentham.XXXXXXXX)
export DATA="$RUN/validation.parquet"
url=https://huggingface.co/datasets/dronefreak/Bentham-HTR/resolve/db4395ccc889bf6abbe53c8ad732004977ba82a1/default/validation-00000.parquet
curl -fsSL --max-filesize 28811056 --proto '=https' --proto-redir '=https' "$url" -o "$DATA"
python3 -B - <<'PY'
import hashlib, io, os
from pathlib import Path
import pyarrow.parquet as pq
from PIL import Image
path = Path(os.environ['DATA'])
if path.stat().st_size != 28811056 or hashlib.sha256(path.read_bytes()).hexdigest() != 'fdd9b59f1b18be1af39f48884aa7266818ae9c3ca31c9817e73dde821ed69360':
    raise ValueError('wrong validation artifact')
rows = next(pq.ParquetFile(path).iter_batches(6, columns=['image']))
for i, row in enumerate(rows.to_pylist()):
    image = Image.open(io.BytesIO(row['image']['bytes']))
    assert image.width * image.height <= 4194304
    Image.frombytes('RGB', image.size, image.convert('RGB').tobytes()).save(
        Path(os.environ['RUN']) / f'{i}.png')
PY
```

With [the packaged command](../consumer/TRANSCRIBE.md) and all three trusted
local readers configured, explicitly authorize the six public inputs:

```sh
for i in 0 1 2 3 4 5; do inkroute transcribe "$RUN/$i.png"; done
```

Check the exit status and retain failed cases; do not silently skip a page.
This scoring example expects six completed bundles:

```sh
python3 -B - <<'PY'
import json, os, re
from pathlib import Path
import pyarrow.parquet as pq
from evaluation.metrics import edits, normalize
from evaluation.popp_scores import score_rows

def box(line):
    x, y = zip(*line['coords'])
    return min(x), min(y), max(x)-min(x)+1, max(y)-min(y)+1

def words(text):
    return re.findall(r'[^\W_]+', text)

rows = next(pq.ParquetFile(os.environ['DATA']).iter_batches(6, columns=['text', 'lines']))
for i, row in enumerate(rows.to_pylist()):
    bundle = Path(os.environ['RUN']) / f'{i}.inkroute'
    items = json.loads((bundle / 'extraction.json').read_bytes())['items']
    boxes = [a['bounds'] for a in items if a['role'] in ('text', 'writing')]
    actual = normalize(' '.join((a['attempts'][0]['text'] or '') if a['attempts'] else ''
                                for a in items if a['role'] == 'band'))
    expected = normalize(row['text'])
    print(i, score_rows(list(map(box, row['lines'])), boxes),
          edits(expected, actual), len(expected),
          edits(words(expected), words(actual)), len(words(expected)))
PY
```

## Separate assisted diagnostic

Only after the initial whole-page run, use the first four `lines` polygons in
stored order from each of the first three pages, without filtering failures or
short entries. Convert the RGB preview to Pillow `L`, fill the polygon on a
zero mask, whiten everything outside it, crop to the mask envelope and add 12
white pixels on every side. Supply identical pixels to Vision and RevCity via
`inkroute-recognize` and to the pinned TrOCR worker as an INK1 frame. Verify
RevCity before and after every run; keep the normal guard, sandbox and timeouts.
Score each raw reading against its own line text with the same normalization,
counting empty readings as full deletions. These manually specified boundaries
are a diagnostic advantage. The production command does not receive them and
never dispatches TrOCR merely because a region is empty.

## Historical English reader (E36)

Use the [APS installation and decoding recipe](../adapters/trocr/APS.md).
Keep the three comparisons separate:

1. **Reader only, familiar pages.** Reconstruct the E35 frames: on rows 1–3
   use every `writing` item, on 4–6 every `text` item. Crop Pillow `L` at
   `[x,y,x+w,y+h]`, pad 12 pixels white and require the SHA-256 of the raw
   bytes to match the primary `frame_sha256`. The four assisted crops per
   development page above remain a separate diagnostic. The original local
   probe used the pinned PyTorch model directly (not page routing), in groups
   of four, starting with four negatives, then each page's assisted crops if
   applicable followed by automatic crops in item order. For the controls
   use white 400×88 grayscale images: unchanged, a gray 80 horizontal rule
   `(12,44)–(388,44)` width 2, a gray 30 X across `(188,22)–(212,66)` width
   4, and an empty gray 80 rectangle `(30,20)–(360,66)` width 2. These have
   no expected words. Match automatic frames to reference polygons as above.
   Keep unmatched proposals, abstentions, failures and outputs on marks.
2. **Packaged routing, familiar pages.** Run the six complete images with
   Vision and APS only. Compare source hashes, primary Vision attempts and
   independent drafts with E35, not the optional RevCity attempts. Count all
   proposals and all actual APS attempts. Match `text` and `writing` items
   before filtering to those with `recovery.attempts[].engine` equal to
   `aps_trocr_18c_obb`. Score that subset against Vision on exactly those
   frames, not against Vision on the entire page. An empty reading costs
   all reference edits. Report literal line equality separately from equality
   after normalization. Batching and floating-point differences can change
   decoding; compare actual outputs, not a lookup from step 1.
3. **Packaged routing, next three pages.** Extend the preview export through
   row 9 in file order and run the identical package without retuning. Keep
   pages with no route or no matched reading in localization denominators.
   This is a further sample of the same collection, not independent writers
   or evidence of general accuracy. For all runs keep text and polygons out
   of the recognition process; load them separately for evaluation only.

The model card reports Revolutionary City fine-tuning, not Bentham. This
is not an audit of pretraining or proof of disjointness. Do not treat APS
and RevCity as independent votes. No benchmark files belong in the checkout.

## Manuscripts mistaken for forms (E37)

Rows 4–9 are now development pages. Reserve rows 10–12 in file order for
one follow-up with the same implementation, without looking at their line
annotations to choose thresholds or pages. These are neighboring samples
from one collection, not an independent writer split. Compare the #90 and
revised packages, with Vision and the pinned APS reader only. For each run
use a fresh `RUN`, the same `DATA` and the export above with batch size 12
and zero-based indices 3 through 11. The first six baseline bundles can be
reused from E36. Check source hashes, original items excluding recovery,
forms and `transcription.txt` for equality. Recovery slots are shared, so a
new primary window can change **which** items get additional evidence.

After recognition, change the scoring loop above to the same slice and
indices. Match **all** `text` and `writing` items before counting comparisons.
Do not credit a field label, a broad band or an unmatched attempt as an
extra recognized line. For example, with the helpers above:

```python
from evaluation.popp_scores import _assignment, _edges

def manuscript_scores(items, lines):
    candidates = [i for i in items if i['role'] in ('text', 'writing')]
    bounds = [i['bounds'] for i in candidates]
    pairs = _assignment([dict(_edges(box(line), bounds)) for line in lines])
    refs = {n: lines[k]['text'] for k, n in pairs.items()}
    print('localized, references, unmatched proposals:',
          len(pairs), len(lines), len(bounds) - len(pairs))
    for n, item in enumerate(candidates):
        if item['role'] != 'writing':
            continue
        extra = item.get('recovery', {}).get('attempts', [])
        aps = next((a for a in extra if a['engine'] == 'aps_trocr_18c_obb'), None)
        print('new window, primary status, matched, APS attempted:',
              item['id'], item['status'], n in refs, aps is not None)
        if n not in refs or aps is None:
            continue
        expected = words(normalize(refs[n]))
        vision = item['attempts'][0]
        assert vision['frame_sha256'] == aps['frame_sha256']
        print('Vision edits, APS edits, words, literal APS match:',
              *(edits(expected, words(normalize(a['text'] or ''))) for a in (vision, aps)),
              len(expected), aps['text'] == refs[n])
```

Sum edit counts and denominators within each group; do not average page
rates or drop failures. Count original matched reference indices missing
from the new assignment separately. A new window may match a line already
covered by an earlier, partial `text` box. The comparison subset is not a
whole-page error rate or a measurement of reviewer time.

**Post-hoc extension:** Row 11 initially had no field or node proposals and
matched zero lines. The fragment-only fallback was developed afterward.
To reproduce the initial follow-up on rows 10–12, use the #90 result for row
11 (no eligible fields, no change before the extension). The other eight
mixed-form runs used the field route, unchanged by the extension. Report
the revised row 11 separately. Use rows 13–15 in order (indices 12–14) as
the second follow-up, comparing #90 with the final package. Neither set of
three should be selected or filtered by which layouts triggered.

## Historical comparison priority (E38)

The initial `historical-lines-v2` pilot (not shipped) used two tiers:
retain visual and small-reader recovery first; give eligible `writing`
windows priority over `text` in the APS queue and retain item order inside
each tier. The initial follow-up failed to show a localization gain.
**Post-hoc**, use `historical-lines-v3`: process the same eligible queue in
item order, advancing the first larger eligible `writing` window that fully
contains a `text` crop to that crop's turn. Defer the crop until the end
only when the covering window was admitted, including when several crops
share it. No partial-overlap promotion. For both versions: no new eligibility,
comparison slots, spelling checks or retries. The independent draft and all
original primary attempts must match. Test whether more dispatched frames
match whole lines, not whether the reader returns more strings.

- Development: rows 4–12, the nine E37 pages where earlier `text` dispatches
  competed with skipped `writing` windows. Reuse E37 final baseline bundles
  (including the fragment extension on row 11), not a mix of first and
  revised results. Rows 13–15 did not have this competition.
- Follow-up: next three previews, rows 16–18 in file order, including pages
  with no dispatch or no benefit. No tuning after inspection. This remains
  one collection, not independent writers. Run both packages with the same
  installation on these pages.
- Second follow-up after the containment revision: next three previews,
  rows 19–21, again in file order, no filtering. Do not count a rerun of
  rows 16–18 after the revision as fresh evidence.
- **Post-hoc extension:** The second follow-up did not change any APS
  assignment. Use one last fixed group (rows 22–24, same file order) and
  report it separately, including pages with no comparisons or changes.
- Use #91 and the revised `.#draft` with Vision and APS only. Use the preview
  export above, `iter_batches(24, columns=['image'])` and the corresponding
  zero-based indices. Keep `BEFORE` and `AFTER` separate. Run each whole
  page sequentially; preserve failures. Never feed reference geometry or
  text to either package. Only after execution, from the checkout:

```sh
python3 -B - <<'PY'
from collections import Counter, defaultdict
import json, os
from pathlib import Path
import pyarrow.parquet as pq
from evaluation.bentham_priority import compare

rows = next(pq.ParquetFile(os.environ['DATA']).iter_batches(24, columns=['lines']))
for indices in (range(3, 12), range(15, 18), range(18, 21), range(21, 24)):
    totals = defaultdict(Counter)
    incomplete = []
    for i in indices:
        roots = [Path(os.environ[k]) / f'{i}.inkroute' for k in ('BEFORE', 'AFTER')]
        if any(not (r / 'extraction.json').is_file() for r in roots):
            incomplete.append(i)
            continue
        drafts = [(r / 'transcription.txt').read_bytes() for r in roots]
        if drafts[0] != drafts[1]:
            raise ValueError('independent draft changed')
        reports = [json.loads((r / 'extraction.json').read_bytes()) for r in roots]
        scores = compare(*reports, rows.column('lines')[i].as_py(), reprovisioned=i < 12)
        for key, result in scores.items():
            totals[key].update(result)
    print('unpaired indices (totals incomplete if nonempty):', incomplete)
    for key, result in totals.items():
        print(indices, key, dict(result))
PY
```

For archived v2 reports only, pass `pilot=True` and omit the second
follow-up and extension. Keep failed runs and report missing pairs separately. The development
comparison permits different installation digests only because the same
locked model and wheels were separately provisioned for the old runs;
check the pins and provenance before using `reprovisioned=True`. The
follow-up requires one unchanged runtime. Neither permits changed primary
evidence or a different comparison cap.

[The scorer](bentham_priority.py) matches all `text` and `writing` proposals
once before selecting APS attempts. Count matched and unmatched dispatches,
retained readings that changed, and the newly dispatched and displaced sets
separately. On matched attempts, report literal equality, normalized word
edits for both readers on the same pixels, and per-line word multiset counts:
`additional` is reference occurrences beyond Vision supplied by APS;
`missing` is reference occurrences seen in Vision but absent from APS;
`extra` is occurrences beyond both reference and Vision multiplicities.
These counts ignore order and do not prove hallucinations or corrections.
A failed reading contributes deletions. No credit or edit score for unmatched
crops; a fragment can still be valuable. Comparing different subsets' raw
edit counts alone is misleading. Do not select a winning reader, splice a
transcript or infer time saved.

## Opposing page margins (E39)

The three E38 pages with no APS comparisons (rows 19, 20 and 22, one-based)
are development cases, not a random sample. Inspect the form gates, dark
horizontal runs and paper estimates separately from recognition. Compare
#92 and the revised `.#draft` on these three, then rows 25–27 in file order
without filtering the follow-up by layout or changing thresholds. Use the
same pinned APS installation and Vision executable in both runs. No other
readers. As above, use `iter_batches(27, columns=['image'])` and zero-based
indices `18, 19, 21, 24, 25, 26`. Use fresh output locations, run one page
at a time, and do not pass annotations to recognition.

After execution, apply the E37 scorer separately to both runs, keeping the
full `text` + `writing` assignment before filtering to new windows. Report
`score_rows` inversions against stored line order too: a wide crop can cross
a vertical divider or include a marginal note. Check the source digest,
`forms`, independent draft and original item prefix excluding `recovery` for
changes. Count changed recovery records on that prefix separately. For each
new `writing` item verify its source rectangle lies inside
`paper_lines.interior.bounds`, and distinguish Vision-only, paired, skipped
and failed readings. Use the actual APS and Vision attempts on the same
frame for comparison. Count unpaired windows and unmatched dispatches, not
just readable outputs. Record elapsed time and any missing bundles. The E38
priority scorer requires identical primary geometry and therefore does not
apply to added windows.

## Recovery allocation (E40)

Question: do enhanced Vision retries on apparent labels cutting across two
readable lines displace useful comparisons? Compare `local-recovery-v3` (#93)
with `local-recovery-v4`, **not** two APS policies. Both use the same
`historical-lines-v3`. Keep all primary attempts. Test the E39 development
pages (19, 20, 22) and separately the next three unfiltered rows (28–30).
Use the E39 method with `iter_batches(30, columns=['image'])` and indices
`18, 19, 21, 27, 28, 29`. Use Vision and APS only; no other models. After
recognition, read the separate `lines` column for the same indices.

```python
from evaluation.bentham_priority import compare_recovery

# before and after are the parsed extraction.json objects for this page.
assert before['budget'] == after['budget']
assert before.get('forms') == after.get('forms')
for run in (before, after):
    assert sum(run['budget']['batch_attempts']) + run['recovery']['attempts'] <= 96
scores = compare_recovery(before, after, lines)
for name, counts in scores.items():
    print(name, dict(counts))
```

Check identical independent drafts separately. Use the E38 matched-line
metrics for `gained`, `displaced` and retained APS attempts. The `visual`
group counts actual enhanced attempts by item, not scheduled deferrals:
a deferred crop can still run. Inspect the source for each lost visual
reading next to the two `straddled_line_ids`. Do not assign a reference
line to a crop that cuts across two. To check for potential loss, compare
sets of distinct normalized words from **all** candidate attempts on the
page, including bands, with the union of reference words. `vocabulary`
counts words unique to each version, split by reference membership. This
ignores location and multiplicity; a repeated word can still be lost at a
particular position. A word absent from the annotations is not necessarily
invented. Report changes in both directions and any unpaired runs.

## Faint stroke fallback (E41)

Use E39's sequential paired method with #94 and `local-page-v10`, Vision and
one pinned APS installation. Rows 28–30 are development; only row 28 was
used for the contrast sweep. Rows 31–33 are the next unfiltered follow-up.
Read `image` with `iter_batches(33, columns=['image'])` and zero-based
indices `27..32` inclusive. Keep the original PNG preparation; no contrast
adjustment to reader frames. Use separate `lines` reads for scoring. Check
original primary items, drafts and form hypotheses as in E39. Report changes
in augmented evidence separately: added primary attempts consume the same
page budget as recovery.

For the preliminary geometry diagnostic on row 28 only, use Pillow `L` on
the preview. Compare cutoffs 55, 45, 35, 30 and 25 below median in the
ordinary manuscript projection (change the ink threshold, not the rule
threshold; disable the fallback for each point). Keep all other tests fixed.
Never use the best reference score as an automatic per-page selector.
The packaged fallback uses 35, the existing rule contrast, and additionally
checks the number and variation of broad widths. A post-hoc control added
a further check for identical starting profiles. For that control, use
Pillow 11.3.0 default font at size 22 on 700×1540 RGB paper (gray 226).
For `i, y in enumerate(range(70, 1510, 40))`, draw three 6×6 gray 65 marks
starting at x = 80, 95 and 110 at y. At `(130, y - 10)`, draw the first
`24 + (i % 5) * 5` characters of `Date of registration at the nearest local
office` in gray 181. Compare packaged proposals with a stub, not real OCR.

For each report, match **all** `writing` and `text` rectangles before
subsetting, as in E37. Count added windows by item IDs after the original
prefix. Sum normalized word edits and raw exact lines on matched additions,
including empty readings as deletions. Distinguish matched from nonempty.
Use `_visual` and `_dispatch(report, 'historical-lines-v3')` from
`evaluation.bentham_priority` to compare attempt ID sets separately. Count
lost candidates, not just lost attempts. Compare retained attempt objects.
Use E40's distinct page vocabulary measure including every candidate,
not `compare_recovery` itself (which requires identical primary geometry).
A new word can duplicate an earlier reading at a different position.

A separate, post-hoc reader diagnostic can test whether scheduling matters:
take the first twelve supplemental writing windows in report order that
would qualify for APS but have `attempt_budget` skips. Reconstruct the
original padded grayscale frames as in E36, require each primary digest,
and run a single offline APS batch on those frames only. Score against the
same full-page assignment. Never count those readings as part of the
packaged run, an unchanged budget, or an improvement to the plain draft.

## Paired handwriting preparation (E42)

Does changing the pixels improve **the same APS reader**? This is an
external public-preview experiment, not another `transcribe` route. Do not
use private inputs. Use the E35 preview source and versions, the E36 pinned
[APS installation](../adapters/trocr/APS.md) and the #95 draft package.
Keep line locations, readers and decoding fixed. Use the page's original
metadata-free RGB pixels converted to Pillow `L`. Verify the page digest
and load the matching extraction. Do not use reference crops, transcripts
or identification hints for selection or inference.

1. Development: E41 reports for rows 28–30 with Vision and APS configured.
   Take the first 12, 6 and 6 qualifying automatic `writing` windows,
   respectively. Do not select by match, confidence or prior APS assignment.
   Compare `original`, `stretch`, `local`, `straight` in that order on each
   crop, even if two preparations happen to produce identical pixels.
2. Controls: four blank/mark-only inputs in the E36 order, each run four
   ways. Use a 376×64 white canvas before padding. Draw the horizontal
   rule from (0,32) to (375,32), X at (176,10)–(200,54) and box at
   (18,8)–(348,54), with the widths and gray levels from E36. No text
   is expected. Do not use these direct dispatches as automatic eligibility.
3. Follow-up: take rows 34–36 in file order, the next three unexamined
   previews. Run `transcribe` with Vision only to generate geometry and
   primary readings. Use up to 12 qualifying windows per page. Compare
   original to the development treatment with fewest pooled word edits.
   Include pages yielding zero windows. Do not adjust thresholds.
4. Post-hoc check: after seeing the concentration of gains on the faint
   development page, compare original and stretch on **all remaining**
   qualifying windows of row 28. Not a fresh sample or a second reader.

[Preparation](line_preparation.py) accepts small preview lines (at most
2,048×256). `stretch` subtracts grayscale from the crop's 90th percentile,
clipped at zero. `local` uses a 15×15 grayscale closing as the estimated
paper instead. Both map zero depth to white, the greater of 64 or the 98th
percentile depth to black, and intermediate values linearly using integer
division. `straight` starts with `local` and searches integer endpoint drifts
up to one third of the height and 5% of the width. Maximize the sum of
squared row sums of `max(0, 223 − gray)`, requiring 10% improvement; prefer
smaller magnitude then negative drift. Translate whole columns on an expanded
white canvas. No clipping, thresholding to binary ink or interpolation.
Padding is always 12 pixels on each side, applied **after** preparation.

```python
from itertools import islice
from evaluation.line_preparation import METHODS, prepare, windows

# Per page: report = parsed extraction.json, image = original RGB preview.
# start = 0 except 12 for the post-hoc check; stop = None for that check.
selected = list(islice(windows(image.convert('L'), report), start, stop))
methods = METHODS if development else ('original', 'stretch')
for item_id, crop in selected:
    for name in methods:
        frame, drift = prepare(crop, name)
        # Retain (page, item_id, name, drift, SHA256(frame.tobytes()))
        # outside the worker. Send only width, height and grayscale bytes.
```

`windows` requires a single successful Vision attempt with ≥4 letters,
APS-compatible aspect, no protected context or overlapping mask and the
original padded frame digest. It deliberately does not require a free
recovery slot. Across pages in each group, pack consecutive frames in
source-major order into batches of 12 (last may be shorter). Use the APS1
protocol, ≤4,194,304 pixels per batch, original scratch isolation, offline
sandbox, pinned worker and 55-second timeout. No retries. Require the exact
response count. Keep null failures, blank strings and unmatched frames.
Do not infer correspondence from OCR words. The worker's positional protocol
cannot detect a same-length permutation. Keep study groups separate.

Only after the readings are fixed, load `lines` for the corresponding row.
Use the [paired scorer](preparation_scores.py) per page and treatment:

```python
from evaluation.preparation_scores import paired

# readings[method] is a list of (item_id, text_or_None) in input order.
counts = paired(report, lines, [k for k, _ in selected],
                readings['original'], readings[name])
```

Match all line proposals before subsetting as in E37. Sum counters across
pages per treatment. Use E35 word normalization. Minimize word edits, then
maximize exact token matches; resolve remaining ties from the beginning by
diagonal, deletion, insertion. Count reference positions matched only after
as gains and only before as losses. This distinguishes repeated words but
is still one possible alignment, not independent confirmation of location.
A gain can coincide with an insertion elsewhere. As a post-hoc check, align
Vision independently on the same item and take the **union of reference
positions** matched by Vision or APS. `newly_available` and
`no_longer_available` count changes in this union. They describe which
words could be found with perfect hindsight, not a selectable combined
reading. Do not join these words, rank candidates or feed them to a reader.
Check literal whole lines,
failures, changed readings and unmatched counts separately. The selection
caps are study limits, not proposed automatic budgets. Run model-free checks
with `python3 -B -m unittest evaluation.test_line_preparation evaluation.test_preparation_scores`
in the document environment.

## Sharing the recovery budget (E43)

Compare packaged #96 (`local-recovery-v4`) to `local-recovery-v5`, with
identical original frames and the same pinned APS installation and Vision
executable. No other readers. Use the E39 page method on rows 28 and 33
(two familiar zero-dispatch cases) and 30 (competing text, control), then
37–39 without preselecting layouts. Read `image` separately at zero-based
indices `27, 32, 29, 36, 37, 38`, then the `lines` column only for scoring.
Before recognition, fix the share at **up to half** of available recovery
capacity for qualifying manuscripts, not half of all page attempts. Do not
transfer spare slots between pages. Keep missing reports separate.

Check form hypotheses and independent drafts for equality. Run the E40
comparison with `shared=True` to require the v4/v5 pair, unchanged primary
evidence and budgets. This also gives displaced and gained visual attempts
by status and changes in distinct page vocabulary. Verify retained readings
and `after_line_comparisons` review notes against the report. For new APS
comparisons, apply E42's positional metric against the still-available
Vision original, not against any displaced label:

```python
from evaluation.bentham_priority import compare_recovery, _dispatch
from evaluation.preparation_scores import paired

scores = compare_recovery(before, after, lines, shared=True)
old, new = (_dispatch(r, 'historical-lines-v3') for r in (before, after))
keys = sorted(new.keys() - old.keys())
items = {i['id']: i for i in after['items']}
positions = paired(after, lines, keys,
                   [(k, items[k]['attempts'][0]['text']) for k in keys],
                   [(k, new[k]['text'] if new[k]['status'] == 'candidate' else None)
                    for k in keys])
```

As a post-hoc loss check, use each displaced candidate's enhanced source
bounds (not its parent label). Intersect its normalized token multiset with
the combined reference words of all line envelopes with positive-area overlap.
Subtract the combined token multiset of retained or new candidate readings
whose crops intersect those bounds, also checking without bands or nodes.
This is only a check for potentially missing words. Adjacent-line overlap
and repeated words can give accidental matches, and a displaced fragment
can be useful even if it contains no complete annotated word.

## Complementary readers (E44)

Use the six E43 revised reports (rows 28, 33, 30, 37–39, in that order).
For the subsequent check take rows 40–42 in order, generate new #97 reports
with Vision and APS OBB only. No search for favorable pages or extra attempts
on pages without APS. Before consulting reference lines, verify the original
PNG digest and use `evaluation.reader_comparison.frames(gray, report)` on
these unmasked, metadata-free public previews. This is offline evaluation,
not a new grant or worker. Score **all** dispatched IDs in batch order, not
just successful or localized comparisons. For each ID keep the exact padded
L frame (verify against both attempts) and separately construct a contextual
variant spanning one extra crop height above and below at the same x bounds,
white off-page, 12 px padding after composition. Never send the reference,
previous OCR, coordinates, report, page number or source path to a reader.
Use the four E36 negative controls before development; for context center
the same unpadded 376×64 control on a white 376×192 canvas, then pad.

Direct local diagnostics only; no downloads in recognition, no checkpoint
code, pickles or repository fixtures. Check pinned Hub file sizes and blob
IDs against the revision manifests, plus SHA-256 for weights. For the two
TrOCR comparisons use the [APS dependency lock](../adapters/trocr/aps-macos-arm64.txt)
in disposable Apple Silicon installations, separate offline CPU processes,
network and fork denied, scratch-only writes. Verify files before and after.
Use APS RGB bilinear 384² normalization, groups of four, four beams, length
penalty 2, early stopping, no repeated trigrams, cache on, start/EOS 2, pad
1, max length 128. Missing EOS is failure. Decode before first generated EOS
without special tokens. Do not treat these as packaged reader results.

- [APS sibling](https://huggingface.co/american-philosophical-society/trocr-18th-c-english/tree/84d433a8a2031fc7239137587a15525674e61101):
  `model.safetensors` SHA-256 `508ed734f657197fe5690fcc83d7aaf688e02ca997e18b65de3b660b241a122e`,
  tokenizer JSON as OBB. MIT metadata only; the training set, relationship
  to OBB and possible Bentham overlap are undocumented.
- [Microsoft TrOCR Large](https://huggingface.co/microsoft/trocr-large-handwritten/tree/527662d68af54ee865dcd503a72182afe47f96c4):
  IAM per card. Use only the pinned [conversion bot PR](https://huggingface.co/microsoft/trocr-large-handwritten/discussions/9)
  `model.safetensors` SHA-256 `549e2109d111e3d330cd4004c82d724a055cabc6e0980e8a11ee7638a85e8310`,
  BPE vocab/merges and byte-level decoder. Not a publisher release or verified
  equivalent to the pickle. The [source project](https://github.com/microsoft/unilm/tree/master/trocr)
  references MIT; the checkpoint card has no explicit license. Do not infer
  redistribution rights. See E44 for the unused ViT pooler exception.
- Local Qwen3-VL-2B-Instruct Q4_K_M: use `evaluation.vlm_local` artifact pins,
  CLI options except `-n 96`, sandbox profile, one PNG per process, 90 s,
  16 KiB output, strip outer whitespace and parse exactly one JSON string
  field `text` (empty permitted). Grammar and prompt:

  ```text
  root ::= "{" "\"text\":" "\"" ([^"\\\x00-\x1f] | "\\" ["\\/t])* "\"" "}"
  Transcribe the single line of this image exactly. Preserve spelling, case and punctuation. Never complete missing words. Return {"text":""} if no text is legible.
  ```

  Pilot `limit=2` per development page. For context replace `the single line`
  with `only the line in the middle third, ignoring text above and below`.
  After inspection extend only isolated Qwen, reuse the pilot answers, no
  retries. The extension was exploratory, not a fixed three-way validation.

After generation load reference `lines`. Call `compare(report, lines,
readings, limit=...)` in the same module with ordered `(item_id, text)`
pairs (`None` for failure). Aggregate counts, not page percentages. Use the
E42 alignment independently per reader, after full localization. Count new
positions absent in **both** Vision and OBB, and OBB positions neither Vision
nor the third reader would retain if OBB were replaced. `extra` counts token
multiplicity beyond the per-token maximum of reference and both baselines
within the matched line, ignoring order. Extras are not verified inventions.

Exploratory categories: digit-bearing tokens automatically; annotate normalized
word indices only after matching. For reproducibility these are the optional
`names` (person), `places` and `dates` positions, one-based row / item ID,
zero-based positions with inclusive ranges. No other such labels in the
matched subset. Count occurrences, not unique identities or exact entities.

```text
names  37/15:2–3  38/11:0–5  38/12:0–1,3–4  38/14:2–3  38/17:4–5
       38/18:6–7  38/39:2–3  38/20:6–7  39/15:1–2,4–5  39/18:0–1
       39/21:7–8  39/24:5–6  39/27:7–8  39/49:3–4
places 39/26:1,3–4
dates  28/48:3
```

## Cloud handwriting and independent drafts (E45)

Separate, explicitly authorized public-only experiment under #19. No live
client, credentials, downloaded data, transcripts or inference in tests.
Reproduce the **offline scoring checks** from the root:

```sh
nix develop .#document --command python3 -B -m unittest \
  evaluation.test_reader_comparison evaluation.test_page_comparison
```

- Use the E44 reports and input digests, rows 28, 33, 30, 37–42 in that
  order. All are familiar. Load **only** the image column before generation.
  For each page take `reader_comparison.frames(gray, report, limit=2)` in
  original APS dispatch order. Each reader sees the same padded grayscale
  line and, separately, its three-height context. Send the metadata-free RGB
  preview independently even when no APS slots were available (row 42).
  Do not upload references, identifiers, other readings or the offline review.
  Four E36 controls first, isolated only. Explicit authorization and new
  provider/price checks required for any replication; no product route.
- OpenRouter Chat Completions. Fixed routes below, no fallback, require
  parameters, zero request/image surcharge caps. Price ceilings in USD per
  million prompt / completion tokens, not total price guarantees. Check
  `evaluation.cloud_routes.check` with these study-specific tuples; do not
  alter the synthetic plan. 35B Alibaba was unavailable (status −2), so
  select CoreWeave before inference; this is not a same-provider rerun of
  older experiments. Google and OpenAI candidates did not match the same
  price schema or parameter checks. Only DeepInfra required ZDR here.

  | Model | Endpoint | Rate ceilings |
  |---|---|---:|
  | `qwen/qwen3-vl-235b-a22b-instruct` | `deepinfra/fp8` | 0.20 / 0.88 |
  | `qwen/qwen4-35b-a3b` | `coreweave/bf16` | 0.06 / 0.36 |
  | `qwen/qwen4-max` | `alibaba/us-east-1` | 1.50 / 4.50 |

- One user message: inline PNG first, then plain instructions. Temperature
  zero, reasoning disabled for Qwen4, JSON object, 192 output tokens for
  crops or 2,048 for pages. Initial white/rule controls used E44 isolated
  prompt. Max rejected both; the rule response required the literal word
  JSON. No retries. For X, box and all historical calls on **all** routes:

  ```text
  Transcribe the single line of this image exactly. Preserve spelling, case and punctuation. Never complete missing words. Return only JSON with one string field "text", empty if no text is legible.
  ```

  Context: same substitution as E44. Independent page:

  ```text
  Transcribe all visible text on this page in reading order. Preserve spelling, case, punctuation and line breaks. Never complete missing words. Return only JSON with one string field "text", empty if no text is legible.
  ```

- Stop completion, one choice, no refusal and exactly one string `text`
  field required. No salvaging partial or malformed outputs. Keep empty
  strings and failures distinct. Match all proposals before selecting the
  two items. Use E44 `compare(..., limit=2)` for each crop arm. Separately
  call `page_comparison.paired_lines` on ordered (ID, string) lists for
  reference, isolated and context; use `None` for unmatched reference or
  failed attempt. Whole page: `page_comparison.page(report, row['text'],
  reading)` against emitted independent Vision bands only. Use `None` for
  failed output, count all expected words as deletions. Add returned counts
  across pages. No line matching or oracle rearrangement for page outputs.
  Post-hoc digit check uses normalized word positions containing at least
  one digit, not verified dates, amounts or names. Preserve all received
  text when scoring, even plausible marginalia absent from the reference.
- Reserve before sending (8,192 input tokens for crops / 16,384 for pages,
  1.25× input rate and full output allowance); count in-flight reservations
  toward the $1.50 study limit and $10 cumulative plan. These are planning
  allowances, not tokenizer bounds. Initial sequential controls, then up to
  three inference calls in flight with separate metadata reconciliation,
  at most 24 unsettled calls. No repeated inference. Median elapsed times
  exclude metadata lookups and are not sequential throughput. Preserve
  missing charges at full reservation. See E45 for control exceptions.
