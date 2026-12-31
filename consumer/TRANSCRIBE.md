# Local page transcription (experimental)

Use the [macOS setup and synthetic example](../README.md) first. The `.#draft`
package supplies `inkroute transcribe`, not the default planner. Configure an
absolute `INKROUTE_VISION` path to the operator-built Vision worker. For a
separately [provisioned and verified RevCity installation](../adapters/revcity/README.md),
set **both** `INKROUTE_REVCITY` (absolute launcher) and `INKROUTE_REVCITY_PIN`
(independently recorded runtime digest). Use the current worker with evidence
support. Do not generate a replacement pin when verification fails. Treat the
shell, environment and worker installation as trusted. Neither worker comes
from the document or a search of the working directory.

```sh
inkroute transcribe document.png
```

This invocation explicitly authorizes **one whole-page local run** using
those installations and writing a new adjacent `document.inkroute/` directory.
Only invoke it on material you may process and store this way. Use a private,
trusted, non-synced parent directory outside the checkout. No automatic network
route, paid model, engine fallback, retry, corrections or approval. This is
not [supported private deployment qualification](PRIVATE-OCR-READINESS.md).
It does not expand the existing synthetic or public-layout grants.

Input is one upright, regular, non-symlink PNG: 8-bit grayscale or RGB,
noninterlaced, no metadata or alpha; at most 8 MiB, 4,194,304 pixels and
10,000 on either axis. No PDF, JPEG or automatic rotation. Use an authorized
rasterizer before this command; coordinates refer to the supplied PNG.

## Reading the bundle

- **`review.html`** embeds the entire PNG, even suspected obscurations. No
  scripts, remote assets or storage. Open locally; use the status links and
  numbered badges to move between evidence and source. Hide overlays to check
  for missing regions. All readings, including agreements, require review.
- **`transcription.txt`** uses broad page bands, not a concatenation of field
  readings. A detected gutter or small grid can change the cuts and order.
  Empty or failed bands and suspected masks get `[omitted: …]` markers. A
  marker does not prove there was text; a successful band can still miss text.
  OCR can itself contain bracketed strings; consult JSON for actual statuses.
- **`extraction.json`** records the source and prepared grayscale digests,
  detected layout, ordered items, links and attempt evidence. All boxes are
  half-open `[x,y,width,height]` in original pixels. Item IDs and source IDs
  are one-based. `context_ids` and top-level link endpoints refer to items.
  A `band` source is its reading ordinal; a `row` indexes `grid.writing`;
  `node` and `body` index `regions`; `label`, `value` and `mask` index
  `forms.fields`, whose panel indexes `regions`. `text` indexes `print.lines`
  for lines/cells and `regions` otherwise. `cell_index` alone is zero-based
  into `print.cells`. Print context uses `line-N` IDs, not item IDs.
  `diagram` preserves the original shape IDs and unresolved sources. Links are
  visible path hypotheses, never relationships. Label-only does not mean blank;
  no detected mark, unread, withheld, failed and unexamined are different.

The `local-page-v3` router tests dense ruling before generic forms. Ten or more candidate
rows use up to 24 full-width bands: up to three header slices, up to 20
row groups split at mid-width rule positions, and a footer. This leaves at
least eight slots in the first batch for separate writing windows. Later
batches continue through the remaining windows in order. A row's `context_ids`
point to overlapping bands, **not** verified readings of that row or its cells.
Skew can still cut through text.

Otherwise the router considers mixed forms, filled and repeated outlined shapes,
connectors, and native print lines/cells. For broad colored rims it can localize
repeated areas of enclosed paper (`style: framed_interior`). These boxes exclude
the rim. They can be read, but the tracer withholds connections across adjacent
levels involving these interiors because the border location is uncertain. Comparisons use the same padded
pixels for both engines on eligible uncertain lines and paired entries when
RevCity is installed. Otherwise Vision is the configured reader. The independent
band text always uses Vision. Raw greedy text is retained; line, word and
symbol alternatives are not calibrated probabilities or replacements. A
failed comparison keeps both attempts. No cross-engine ranking.

Suspected masks are whitened on the recognition copy, not the review image.
Detectors can miss masks and identifiers; English sensitivity hints are
post-recognition only. **None of these files are redacted.**

`transcribe` preflights up to three batches of 32 attempts (96 total) under one
page grant. The independent text bands go first. Each comparison takes two
slots in the same batch, so a batch can end one slot early. The maximum is
still 16 paired comparisons per page. `budget.batch_attempts` shows the plan,
not successful reads. The planner and older `draft` limits have not changed.

`limit` means no attempt was made. `limit_reason` distinguishes `attempts`
(no batch space), `comparisons` (paired-reading cap), and `crop_pixels`
(more than 4,194,304 pixels including padding). An empty worker reading or a
failed attempt is a different outcome. No batch resets the clock or trust checks.
Grant failure, revocation, deadline (180 seconds, cooperative), or invalid
runtime verification withhold the bundle. Files are staged privately and
published together without replacing a previous destination. This is not
crash recovery or a guarantee against hostile local processes.

## Development checks

Use the README setup, then in the repository root:

```sh
export INKROUTE_DRAFT_BIN="$work/package/bin/inkroute"
nix develop --no-update-lock-file .#document --command python3 -B -m unittest evaluation.test_transcribe
export WORK="$work"
nix develop --no-update-lock-file .#document --command python3 -B - <<'PY'
from evaluation.mixed_fixtures import fixtures
from evaluation.page_fixtures import pages
from pathlib import Path
import os
for name, image, *_ in [*fixtures(), *pages(native=True)]:
    image.save(Path(os.environ['WORK']) / (name + '.png'))
PY
for page in "$work"/*.png; do
  test -d "${page%.png}.inkroute" || inkroute transcribe "$page"
done
```

The unittest uses a synthetic worker; the loop uses installed readers. For
separate comparisons copy `cursive_letter.png` and `workshop_mixed.png` to a
fresh directory before enabling RevCity. See [E30](../docs/research/experiment-log.md#e30--local-page-bundles) for the
initial policy and [E31](../docs/research/experiment-log.md#e31--dense-transcription-bands-and-broad-colored-frames)
for the band and frame changes.

For future authorized regressions, freeze references outside recognition,
score plain text edits, missing bands, localized lines/cells, exact labels and
answers, node readings, directed paths, wrong associations and unsupported
insertions separately. Count timeouts and limits, including pages with zero
readings. Compare the same pixels and workers against the Vision-only baseline.
Reserve unseen matched pages for counterbalanced manual versus assisted review;
include finding omissions in elapsed time and independently check residual
errors. Development-page scores cannot establish a time saving.
