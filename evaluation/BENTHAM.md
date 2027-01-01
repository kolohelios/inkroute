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
