# Historical census layout pilot

`popp-generic-train-layout-v1` evaluates **row localization, not OCR** on
complete single-page scans of the 1926 Paris census. This is development
data, not a held-out evaluation or evidence of US census accuracy. No model
is trained. The public corpus is optional and stays outside the checkout.

## Run from the repository root

```sh
# One explicit network step (requires curl); downloads about 26 MB.
nix develop --no-update-lock-file .#document --command python3 -B -m evaluation.popp --fetch

# No dataset fetch or OCR. Once Nix inputs are cached, use --offline as below.
draft=$(nix build --offline --no-update-lock-file --no-link --print-out-paths .#draft)
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.popp --draft "$draft/bin/inkroute"
```

The [loader](popp_data.py) pins four byte ranges of `popp.zip` from Zenodo
record [6581158](https://doi.org/10.5281/zenodo.6581158). It stores them in
`${XDG_CACHE_HOME:-$HOME/.cache}/inkroute/popp-6581158-v1`. Use a trusted
local cache outside the checkout. `--fetch` verifies an existing cache rather
than overwriting it. To reset, remove only that version directory. Missing
ranges, wrong lengths and SHA-256 mismatches fail the run. These hashes
identify the bytes observed over HTTPS, not an independent signature or a
verification of the entire 1.54 GB ZIP. Range support is required.

The cache includes the ZIP directory, Generic XML block (including unused
annotations) and two spans of training TIFFs. The loader rebuilds offsets
in a temporary sparse file beside the cache (logical size 1.54 GB; use a
filesystem supporting sparse files). It opens only the selected TIFFs and
their ALTO files, never extracts paths or executes bundled code. No line
crops, `labels.json`, validation/test images or model weights are needed.
CI tests use generated data and do not fetch POPP.

## Protocol and first result

- Select the first ten Generic training page TIFFs in archive order, using
  directory entries for split membership. Require 30 training snippet names
  per page and no validation/test membership. Facing pages may share a writer.
- Decode full RGB TIFFs at original dimensions, convert to grayscale with
  Pillow and send only metadata-free PNG pixels to the packaged Rust command
  `draft --allow-public-layout --page 1`. No identifiers, annotations, workers
  or answers enter page analysis. The flag accepts only `--page N` alongside
  it; ordinary drafts still require `--allow-synthetic-draft`.
- Validate the complete v1 report and pixel hash. Score `detected` boxes even
  if a budget blocks line emission. Keep refusals in the denominator. Report
  IDs, hashes, statuses and counts, never transcriptions. Compare page hashes
  across builds; the launcher hash identifies the evaluated binary.
- Use ALTO `TextLine` boxes in published order. In this edition both declared
  dimensions are one less than the TIFF dimensions. Retain the original
  pixel coordinates, with no resizing or added padding. One page,
  `AD075DP_D2M8_223_0089_right_page`, has 30 snippet entries but only 29
  ALTO rows. Report one unboxed slot rather than inventing geometry.
- Adjacent reference boxes overlap. The [scorer](popp_scores.py) uses maximum
  cardinality one-to-one matching at intersection over union (IoU) ≥ 0.5,
  then maximizes total IoU. Equal gains retain the first path encountered.
  Count order inversions only among matched pairs. Unmatched proposals
  may include headers or valid unannotated material. Individual cells are not
  whole rows; this is not a cell-accuracy metric.

On Apple Silicon `print-grid-v6` returned `layout_limit` on **10/10 pages**:
zero proposals, **0/299 annotated rows matched** and zero comparable order
pairs. More than 99.6% of each grayscale page was below the grid detector's
fixed 208 threshold, including much of the paper. This motivates a separate
background-normalization experiment; it does not prove that changing a
threshold alone recovers the layout. Keep this baseline and all limits intact.

## Dense-grid pilot (E24)

Separate local experiment, **not** a new draft mode. With the same verified
external cache as above, run from the checkout:

```sh
nix develop --offline --no-update-lock-file --command cargo build --locked \
  --manifest-path tools/inkroute/Cargo.toml --features draft-png --example dense_grid
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.dense_grid --detector tools/inkroute/target/debug/examples/dense_grid
```

`popp-generic-train-dense-grid-v1` sends only metadata-free grayscale pixels
as PNG to a trusted [Rust example](../tools/inkroute/examples/dense_grid.rs).
The [runner](dense_grid.py) samples the launcher digest, checks both geometries
and scores independently with the unchanged matcher. No reference, page key,
expected count or text goes to detection. Only aggregate and per-page counts,
provenance and digests leave the runner. No downloads, workers or paid calls.

- In each direction sample at most 256 positions in the central 90% of the
  span. Two of three nearby samples must be more than 14 levels darker than
  both neighbors four pixels across the rule. No pixels are altered.
- Sweep integer end drift through ±5% (at most 64 pixels); maximize the sum
  of squared votes above a 10% floor. Keep peaks with 18% horizontal or 38%
  vertical support, suppressing neighbors within five pixels. Abstain above
  129 peaks per axis. Require at least three separators spanning half the width.
- Try horizontal pitches 12–160 pixels from every observed peak. Greedily
  follow the nearest next peak within one sixth of the pitch. Keep the longest
  run with at least six rules; never synthesize a missing boundary. A gap can
  still produce a wrong multiple of the true pitch. One grid per page at most.
- Horizontal positions are source y at the left edge, plus `drift` across the
  width. Vertical positions are source x at the top plus half the full-height
  `lean` (truncated toward zero). They are estimates, not validated cell edges.
  For successive y positions a,b with gap g, score two independent windows:
  `rows` = [a,b); `writing` = [b−floor(3g/4),b+floor(g/2)). Extend y bounds
  by signed drift, clip to the page and use the outer mid-height separators as
  fixed x bounds. These overlapping envelopes are not isolated OCR crops.

| Development variant | Proposed | Matched / 299 | Unmatched proposals | Order inversions / pairs |
|---|---:|---:|---:|---:|
| Original packaged control | 0 | 0 | 0 | not evaluable |
| Initial inter-rule trial | 207 | 0 | 207 | not evaluable |
| Revised inter-rule | 307 | 1 | 306 | not evaluable |
| Revised writing-line | 307 | 299 | 8 | 0 / 4,321 |

The first trial used a single contrast sample, 20% support both ways and
consecutive gaps within 20% of the first gap (minimum 12). **Post hoc:**
after seeing false separators and inspecting a public ALTO overlay, we changed
voting and spacing and added the writing-line interpretation. Writing in this
sample sits on rules, not halfway between them. Both revised variants are
reported; no automatic selector. One unboxed slot remains. This is training
set development, not evidence of transfer, exact crops, cells or OCR quality.
Blank graph paper also produces a convincing grid without a single record.

## Attribution

Thomas Constum, Nicolas Kempf, Thierry Paquet, Pierrick Tranouez, Clément
Chatelain, Sandra Brée and François Merveille, [POPP Datasets](https://doi.org/10.5281/zenodo.6581158)
(2022), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Changes for this evaluation: training subset, grayscale conversion, extraction
of pixel geometry and aggregate scoring. See also their DAS 2022 paper,
[Recognition and Information Extraction in Historical Handwritten Tables:
Toward Understanding Early 20th Century Paris Census](https://doi.org/10.1007/978-3-031-06555-2_10).
