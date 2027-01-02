# Local page transcription (experimental)

Use the [macOS setup and synthetic example](../README.md) first. The `.#draft`
package supplies `inkroute transcribe`, not the default planner. Configure an
absolute `INKROUTE_VISION` path to the operator-built Vision worker. For a
separately [provisioned and verified RevCity installation](../adapters/revcity/README.md),
set **both** `INKROUTE_REVCITY` (absolute launcher) and `INKROUTE_REVCITY_PIN`
(independently recorded runtime digest). Use the current worker with evidence
support. Do not generate a replacement pin when verification fails. Treat the
shell, environment and worker installation as trusted. An optional pinned
[TrOCR installation](../adapters/trocr/README.md) enables automatic handwriting
second opinions. No worker comes from the document or a directory search.

```sh
inkroute transcribe document.png
```

This invocation explicitly authorizes **one whole-page local run** using
those installations and writing a new adjacent `document.inkroute/` directory.
Only invoke it on material you may process and store this way. Use a private,
trusted, non-synced parent directory outside the checkout. No automatic network
route, paid model, failed-worker retry, corrections or approval. This is
not [supported private deployment qualification](PRIVATE-OCR-READINESS.md).
It does not expand the existing synthetic or public-layout grants.

A [separate cloud comparison](CLOUD.md) requires an explicit per-invocation
flag, independently verified page and broker digests, and a trusted external
broker. Neither an environment variable nor local recognition failure can
enable it. It never supplies text to the local readers or plain draft.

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

The `local-page-v10` router tests dense ruling before generic forms. Ten or more candidate
rows use up to 24 full-width bands: up to three header slices, up to 20
row groups split at mid-width rule positions, and a footer. This leaves at
least eight slots in the first batch for separate writing windows. Later
batches continue through the remaining windows in order. A row's `context_ids`
point to overlapping bands, **not** verified readings of that row or its cells.
Skew can still cut through text.

On a mixed page, tinted paper can look like one large diagram shape. If a
single proposed node spans at least 80% of both axes, with no detected form
fields or truncated structure, `paper-projection-v1` looks for repeated bands
of broken dark strokes inside it. The original node, body and broad bands
remain. Extra `writing` items are possible lines, not a second transcription.
Their one-based `source` indexes `paper_lines.lines`; `context_ids` links to
the original node. Their script estimates use the same classifier as print
layout. At most the first three eligible cursive windows add RevCity pairs
when installed, since each worker startup consumes the shared deadline. The
usual attempt, comparison and crop limits still apply. Short inscriptions,
columns, skew, tall ascenders and overlapping strokes can defeat this method.
A second mixed-page case is a manuscript mistaken for a form. In
`manuscript-column-v1`, at least four fields must be label-only and any
others must be inline with a value no wider than 5% of the page. A grid,
multiple nodes, obscured fields or truncated structure disqualify the page.
Alternatively, `manuscript-fragments-v1` checks mixed pages with no fields,
node, grid or print gutter, where every localized target is a `text` fragment
narrower than one third of the page and there are at least four of them.
Both routes check for repeated concentrations of broken ink across the
whole sheet, requiring a substantial column of broad lines and rejecting
repeated long solid rules or thin, isolated sequences of regular dashes.
They skip windows overlapping an existing `text` box at IoU ≥ 0.7 and
**keep** the field hypotheses and bands.

Scan edges and header or footer rules can also trigger this rejection.
If repeated rule hits occur only in the outer eighths of the inset sheet,
with hits at **both** ends, `opposing-margins-v1` checks the clear interior
instead. One intervening rule blocks the exception. All stroke peaks and
supplementary windows must stay between the innermost hits; the column and
spacing checks still apply. `paper_lines.interior.bounds` records that search
area in source pixels when used. This does not classify or remove a border,
split marginal notes from prose, or change the independent transcription.

If the ordinary manuscript scan finds fewer than six peaks, it can look
once more for lighter strokes. `paper_lines.contrast: "faint-strokes-v1"`
identifies windows from this pass. It counts pixels more than 35 gray levels
below the inset sheet's median instead of 55, without going lighter than
the rule detector. It requires at least twelve broad windows. It rejects
repetitive widths (at least three quarters within 1% of page width of any
one broad window's length). To catch printed prompts with varying endings,
it also rejects a column if half or more of its broad windows start with an
identical ink profile: the minimum grayscale value in each pixel column
across a fifth of the page width. These tests can miss justified prose
and cannot exclude every printed form. It never overrides a rule veto or
replaces an existing column. Only detection uses the lighter threshold;
readers still receive the original padded grayscale crops. Extra windows
can leave fewer slots for visual retries and handwriting comparisons.

These `writing` items also index `paper_lines.lines`, but `node_item_id` is
null. Their `context_ids` link to overlapping labels, values and bands, not
verified associations. The windows run after existing primary targets,
without adding RevCity pairs. The same opt-in handwriting recovery policies
and shared budgets apply. A supplementary crop can still duplicate nearby
text, miss a short heading or include a stroke from another line. Irregular or faint
rules and repeated printed text can also resemble a manuscript. See the
[historical evaluation](../evaluation/BENTHAM.md).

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

## When recognition returns no text

Open **Automatic recovery triage** in `review.html` to jump to new candidates,
still-empty crops, failures and skips. Compare each proposal with the original
pixels shown above it and the surrounding page. A cropped stroke, page rule or
neighboring word can look like part of an answer. The proposal is never inserted
into `transcription.txt`, even when the original band has an omission marker.

After the primary plan, `local-recovery-v5` normally tries visual recovery first.
Only items with at least one attempt and **all** attempts `unread` qualify for it. Failed, truncated,
unexamined and partially successful comparisons do not. Items overlapping a
detected mask or carrying a sensitivity hint are skipped. Normally localized
items go before broad bands. Each can use one Vision slot, up to 24 across the page,
from the unused tail of the same 96 slots. Unused gaps between batches are not
reclaimed. No new preparation starts after 110 seconds of grant execution.
The original deadline, revocation and launcher checks still apply.

**Apparent labels between two lines.** When APS is authorized
and both recovery and comparison capacity remain after the primary plan,
check whether an unread form label cuts through two already readable `writing`
windows. Keep the original order if any band has only `unread` attempts, so
no band can jump ahead of a localized retry. Otherwise try the straddling
label's enhanced Vision crop **last**, after the other visual retries
and handwriting comparisons. Keep this late queue in item order. No slot is
guaranteed: a deferred label can still get an attempt, or be skipped for the
usual reasons. No primary crop is dropped. Without APS the order is unchanged.

Both windows must independently qualify for APS and be unprotected. Each
must overlap at least 80% of the label width and at least 20% of its own
height. The upper window starts above the label and ends at or above its
midpoint; the lower starts at or below that midpoint and extends below the
label. `recovery.straddled_line_ids` and the review link to these two primary
readings. This does not guarantee either received a specialist comparison,
that they contain the label's words, or that the retry would be redundant.
A misplaced label, marginal note or meaningful fragment can lose a reading.

**Sharing slots on crowded manuscripts.** An apparent form can leave no
room for a specialist even when many writing lines are readable. With APS
authorized, Inkroute can hold back some ordinary label retries for line
comparisons. All of these conditions must hold:

- At least eight unprotected `writing` windows qualify for APS. No `text`
  item meets its line, reading and aspect criteria.
- The first visual queue contains only labels and writing windows. At least
  one unprotected label remains, and the unprotected unread writing windows
  alone would not fill the available recovery slots.
- The number of unprotected visual requests plus the proposed comparison
  share exceeds the recovery limit. The proposed share is at most half the
  recovery slots (rounded down), the number of qualifying windows, the
  remaining comparison capacity and 12, whichever is smallest.

Try unread writing windows first. Reduce the share if needed to leave
space for them. Run ordinary label retries in item order until only the
share remains. Then run the usual small-model and APS queues. A held label
gets `recovery.after_line_comparisons: true` and a review note. Recheck
remaining slots and time for held labels before the final straddling-label
queue. Protected items and crops rejected before dispatch cost nothing;
failed and empty attempts still count. A label may have unique text even
when both queues describe the same page.

`recovery.historical.line_share` is the number of slots protected from
ordinary label retries, **not** a dispatch count or an extra cap. The small
model can also use these slots. A zero share leaves the usual order intact;
APS can still use spare slots. No primary evidence is removed, and none of
these comparisons automatically changes `transcription.txt`.

`ink-contrast-2x-v1` estimates paper brightness (locally for grid windows),
suppresses thin ruling on a copy, finds an ink envelope inside the original
box, adjusts contrast and doubles the crop with interpolation before adding
the usual white padding. It may erase genuine strokes or amplify noise. Too
little ink or an oversized frame means no dispatch, not a finding of blankness.
The source, primary attempts, item status and independent text are unchanged.

Top-level `recovery` counts additional attempts separately from the primary
`budget.batch_attempts`. Each qualifying item's `recovery` records its status,
skip reason, context item IDs and attempts, including source bounds, preparation,
padded dimensions and grayscale frame digest. `also_seen_in` links the entire
proposal to overlapping contextual readings when wording matches literally
apart from whitespace, with at least four alphanumeric characters. It is not
independent corroboration or an assignment to a particular row or field.

## Handwriting second opinions

On Apple Silicon, setting **both** `INKROUTE_TROCR` (physical runtime directory)
and `INKROUTE_TROCR_PIN` (independently recorded digest) explicitly authorizes
`cursive-conflict-v1`. Both are unset by default. Configuration and pin checks
apply even on pages with no eligible lines. No new command or manual crop.

Only a non-grid print-layout line or supplemental paper window classified
as cursive, with at least four
letters in the Vision reading, can qualify. A successful pair must disagree
on words (`reader_disagreement`); for Vision alone the localized wording must
be absent from all overlapping readable bands (`band_mismatch`). Compare
lowercased runs of letters and digits, ignoring punctuation and spacing. This
can miss systematic errors or flag a correct line because a broad crop was
wrong. No dispatch on failed or empty primary attempts, masks, items carrying
sensitivity hints, or standalone diagram marks. Script detection can be wrong.

Except for the deferred labels above, visual recovery has priority.
Up to four disputed lines in page item order
can then use spare slots under the same total of 24 recovery and 96 page
attempts, with no more than 16 primary pairs plus extra comparisons combined.
The 110-second admission cutoff still applies. Each comparison reuses the
exact padded line, checked against its original frame digest. The reader sees
no neighbor text, reference spelling or primary readings. `recovery.handwriting`
records the installation pin and counts, or is null when not configured.
A new literal difference leaves the recovery status `disagreement`, even if
two of three engines agree. No status or spelling is promoted to the draft.

In review, **Different words** compares Vision against RevCity or TrOCR.
Highlighted spans exclude a shared prefix and suffix. They are not model
probabilities or a reconstruction from parts. `revcity_word_differences` on
an item and `word_differences` on a TrOCR attempt use one-based positions of
alphanumeric runs and common UTF-8 byte counts within each token. Equal counts
are required (1–32 tokens, each at most 128 bytes); null means no alignment,
not agreement. Punctuation, combining marks and token splits can be lost in
this view. Always check the complete original attempts and the image.

## Historical English comparisons

A separately [installed APS TrOCR model](../adapters/trocr/APS.md) enables
`historical-lines-v3`. Set both `INKROUTE_APS` and `INKROUTE_APS_PIN` for an
authorized run, neither otherwise. This is independent of the small model.
The model can invent fluent text on blank paper. It never fills empty regions.

After the first visual pass and small-model recovery, compare up to 12 remaining lines.
Eligible targets are supplemental `writing` windows, positive cursive
non-grid `text` lines and mixed-layout `text` targets suitable for line
comparison. The latter gate is geometric, not proof of handwriting.

Start in item order. If a `text` crop lies entirely inside a larger eligible
`writing` window, try the first such window in its place. Only if the window
gets a slot, defer the smaller crop to the end of the queue. Multiple pieces
may share one window; it is attempted once. Partial overlaps and equal
rectangles do not count. A protected or oversized window cannot take a slot
from a fragment. No item or primary reading is removed or reordered. A
fragment can still be valuable when the broader reading is wrong.

For a deferred crop, `recovery.deferred_for_item_id` links to the larger
item. The review also links there, even if no slot remained for the smaller
crop. The link records scheduling, not agreement: the larger attempt may
have failed, and its words are never assigned to the fragment.

Require four alphabetic
characters from Vision, successful primary attempts, no previous recovery
attempt, no sensitivity hint or mask overlap and a horizontal frame no wider
than 16 times its padded height. Disagreement is not required. Neither form
values nor labels, diagram nodes, grid rows, bands or standalone marks qualify.

`recovery.historical` records the engine, pin, comparison cap, dispatch count
and padded pixel total, or is null if disabled. Its `item_ids` array lists
the one-based item IDs in actual batch order, including failed readings but
not skips. It is empty if configured but unused. The batch shares the same
16-comparison, 24-recovery and 96-attempt ceilings. A crop that would exceed
4,194,304 cumulative pixels gets `batch_pixels`. Each `historical_line`
attempt uses the original hash-checked padded pixels. Inspect the raw reading,
word differences and source crop together. Neither the primary reading nor
`transcription.txt` changes. A line can still be mislocalized or incomplete.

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

### Visual recovery controls

For [E33](../docs/research/experiment-log.md#e33--visual-recovery-after-empty-readings),
use the same setup with Vision only and a fresh output directory. These are
small development controls, not independent writers. Generate pixels before
recognition; use the expected strings only for comparison afterward.

```sh
mkdir "$WORK/recovery"
nix develop --no-update-lock-file .#document --command python3 -B - <<'PY'
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path
import os
out = Path(os.environ['WORK']) / 'recovery'
for size in (9, 11, 14, 17):
    for tone in (80, 219, 236, 246):
        page = Image.new('L', (480, 150), 255)
        ImageDraw.Draw(page).text((28, 70), 'River Road 1846', fill=tone,
                                  font=ImageFont.load_default(size=size))
        page.save(out / f'line-{size}-{tone}.png')
for name in ('white', 'rules', 'emptybox', 'speckles'):
    page = Image.new('L', (480, 150), 255)
    draw = ImageDraw.Draw(page)
    if name == 'rules':
        for y in range(15, 150, 20):
            draw.line((0, y, 479, y), fill=120)
    if name == 'emptybox':
        draw.rectangle((70, 50, 190, 98), outline=170)
    if name == 'speckles':
        for x in range(45, 430, 23):
            draw.point((x, 45 + x % 5), fill=55)
    page.save(out / f'{name}.png')
words = 'Rose Lake Elm - Hill Oak West - Ash Park East - Pine Vale South -'.split()
for size in (9, 12, 16):
    page = Image.new('L', (1600, 680), 255)
    draw = ImageDraw.Draw(page)
    for y in range(60, 621, 35):
        draw.line((12, y, 1585, y), fill=90)
    for x in (12, 160, 690, 1330, 1585):
        draw.line((x, 60, x, 620), fill=90)
    for i, word in enumerate(words):
        if word != '-':
            draw.text((190, 90 + 35*i - size), f'{word} Road {1840+i}', fill=85,
                      font=ImageFont.load_default(size=size))
    page.save(out / f'grid-{size}.png')
PY
for page in "$WORK/recovery"/*.png; do inkroute transcribe "$page"; done
```

Compare `band` items on single lines and controls, and `row` items in source
order on grids. Count missing or extra windows separately. Check literal
`attempts[0].text` and `recovery.attempts[0].text` separately against the
rendered string, with no punctuation or whitespace normalization. Report all
nonempty mismatches, no-text responses and any text on negative controls.

For future authorized regressions, freeze references outside recognition,
score plain text edits, missing bands, localized lines/cells, exact labels and
answers, node readings, directed paths, wrong associations and unsupported
insertions separately. Count timeouts and limits, including pages with zero
readings. Compare the same pixels and workers against the Vision-only baseline.
Reserve unseen matched pages for counterbalanced manual versus assisted review;
include finding omissions in elapsed time and independently check residual
errors. Development-page scores cannot establish a time saving.
