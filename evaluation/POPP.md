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

## Attribution

Thomas Constum, Nicolas Kempf, Thierry Paquet, Pierrick Tranouez, Clément
Chatelain, Sandra Brée and François Merveille, [POPP Datasets](https://doi.org/10.5281/zenodo.6581158)
(2022), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Changes for this evaluation: training subset, grayscale conversion, extraction
of pixel geometry and aggregate scoring. See also their DAS 2022 paper,
[Recognition and Information Extraction in Historical Handwritten Tables:
Toward Understanding Early 20th Century Paris Census](https://doi.org/10.1007/978-3-031-06555-2_10).
