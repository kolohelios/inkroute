# Local structure overlays

The `structure` Rust example proposes regions for inspection. It does not
recognize text, choose workers or change `inkroute draft`. The synthetic demo
accepts no document or reference arguments. From the repository root:

```sh
nix develop --offline --no-update-lock-file --command cargo build --locked \
  --manifest-path tools/inkroute/Cargo.toml --features draft-png --example structure
out=$(mktemp -d)
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.structure \
  --detector tools/inkroute/target/debug/examples/structure --output "$out/overlays"
open "$out/overlays/workshop.png"  # macOS
```

The output directory must not already exist. Inspect `workshop.png` beside
`grayscale.png`, then `cursive_letter.png`, `blank.png`, `tinted_paper.png`
and `empty_ruling.png`. These are generated development fixtures. No external
models, network, annotation boxes or OCR workers are involved.

## Reading an overlay

Numbers identify proposals within this render, **not reading order or links**.
Regions can overlap. Badges try to avoid other regions but can cover ink. Always
compare with the unannotated source and inspect the space outside the boxes.

- **Red — shape.** A broad area of sustained color, including empty fills.
  Mean RGB channel spread above 17 in 4×4 tiles, at least 22 of 25 neighbors
  active. Four-connected components recover fills without most thin connectors.
  Reject near-page-size color, not every shadow or stain.
- **Blue — ruled.** Four or more overlapping horizontal ridges. These may be
  empty paper, a form or a table. Rules are not guaranteed to enclose the ink.
- **Purple — texture.** Connected 16×16 tiles with broad local tone occupancy.
  Synthetic noise is a positive control for this cue, not a photo benchmark.
- **Green — text.** Residual dark bands split at wide horizontal gaps. The
  original grayscale crop supplies `script-slant-v2` hints: **P** print-like,
  **C** cursive-like, **?** unknown. Italics and upright handwriting are
  confounders. Contents of large blocks need a separate local pass.

## Contract and limitations

The trusted example takes one metadata-free PNG on stdin, under the same
admission rules as the [draft decoder](../consumer/DRAFT.md#input-and-output).
`decode_color_png` retains packed RGB alongside the existing grayscale page;
monochrome samples are repeated across channels. Ordinary decoding retains no
extra color buffer. No PDF parser or private ingestion route is added.

One JSON object: `version: 1`, `width`, `height`, `review_required: true`,
`truncated` and up to 128 `regions` with `kind`, `style`, and half-open
`bounds: [x,y,width,height]` in source pixels. `truncated` means proposals were
omitted, not that the remainder is blank. Empty results are not proof of blank
paper. Proposals are neither safe crop boundaries nor redaction masks.

The development run and post-hoc revisions are recorded in
[E26](../docs/research/experiment-log.md#e26--color-and-structure-overlays).

## Trace adjacent diagram levels

After the same build, use a separate new directory:

```sh
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.diagram \
  --detector tools/inkroute/target/debug/examples/structure --output "$out/diagram"
```

This [synthetic harness](diagram.py) runs `structure --connections` with
only RGB PNG pixels. No fixture key, node positions, count, handwriting,
expected links or OCR results guide the detector. The independent validator
checks IDs, level order, coverage and path bounds. The scorer assigns a node
only if its box contains just one expected center with no competing one-center
box. It scores directed endpoint pairs, **not** pixel-perfect paths. Partial
proposals count as proposals and are also reported separately.

The separate v1 report keeps dimensions, `review_required` and `truncated`.
`nodes` retain the ordinary one-based shape proposal IDs and source `bounds`.
`ink` estimates central contrast relative to the local median: `marked`,
`uncertain` or `no_mark_detected`. None establishes handwriting, an empty field
or a person. An empty shape may still carry a connection.

The [Rust experiment](../tools/inkroute/examples/structure/diagram.rs) groups
vertically overlapping boxes into levels. It follows narrow dark ridges between
adjacent levels at two flank distances, sampling every two rows across the
middle two thirds of the gap. It needs at least 80% support there and allows
short breaks. Projecting each end quarter toward the level helps reject near
misses. Competing attachments, intersecting candidates and destinations near
a side edge can cause abstention. A truncated region list disables tracing;
more than 128 starting ridges withholds that corridor and flags truncation.

`links` give upper and lower IDs and at most 97 sampled source `[x,y]` points.
Colored segments interpolate between samples, not through the shapes. In
each outer margin, look for nearby continuation toward the row. Purple
`supported` requires hits over at least half of each margin and reach of at
least two thirds. Orange `partial` requires hits over at least one third on
both sides but fails the stronger test. Both require human review. Neither
proves contact with a particular border. `unresolved` lists all nonfinal
nodes without a proposed outgoing link. Never infer a relationship or join
pages by proximity. Only one downward proposal per source is supported;
sideways layouts, forks, crossing strokes, decoration, scales and clipped
pages are limitations. See [E27](../docs/research/experiment-log.md#e27--tracing-without-reading-labels).

## Ruled form fields

Use the same `structure` example build. The [walkthrough](forms.py) accepts
only the three generated [fixtures](form_fixtures.py), not document paths.
It writes geometry overlays and separate review JSON into a new directory:

```sh
out=$(mktemp -d)
export INKROUTE_STRUCTURE="$PWD/tools/inkroute/target/debug/examples/structure"
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.forms --detector "$INKROUTE_STRUCTURE" --output "$out/forms"
# Optional on macOS: explicitly request sequential local OCR on those fixtures.
bash adapters/vision/swiftc.sh -warnings-as-errors \
  adapters/vision/{VisionWorker,main}.swift -o "$out/vision"
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.forms --detector "$INKROUTE_STRUCTURE" \
  --vision "$out/vision" --output "$out/readings"
```

`structure --fields` takes the same PNG stdin. The separate v1 report includes
page dimensions, `review_required`, `truncated` and at most 128 fields.
[The Rust example](../tools/inkroute/examples/structure/forms.rs) revisits
ruled panels with at least four horizontal peaks, filters close peaks, and
classifies column neighborhoods by neutral/warm versus cool dark pixels.
A role is a color hypothesis, **not** classification of print or handwriting.
It also probes above the first rule for a title or an entry, and to the right
for writing past the rule. Regions may overlap, clip ink or import neighboring
material. Do not use them for redaction. A truncated input suppresses extraction.

`id` indexes proposals, `panel` references the original one-based ruled region,
and `row` numbers local bands (1 reserved for possible title). `label` and
`value` are nullable source `[x,y,width,height]`. `inline` links a nearby
following entry; `below` links a lone label and a lone entry in consecutive
bands. `label_only` and `value_only` retain unpaired material. `obscured`
means a suspected solid block; `value` then locates the block, not its contents.
Only the first qualifying block per band is used. Bright paper, colored
ornaments and same-color writing are important failure modes.

The Python adapter checks geometry and IDs, then optionally tries each
eligible crop once, grayscale with 12 white pixels of padding. The trusted
local Vision executable uses the ordinary worker protocol; this synthetic
harness is not the packaged draft supervisor. It preserves literal text and
separates `candidate`, `unread` (empty response), `failed`, `crop_limit`,
`unexamined`, `withheld`, `obscured` and `no_entry_detected`. Blank and
illegible are review possibilities, not conclusions. `context_ids` reference
proposed panel titles and immediately preceding all-capital or temporal labels;
they never rewrite values. No dates or identities are inferred.

Simple English label cues suggest health or identifier sensitivity. Recognized
identifier labels suppress their value attempt; suspected masks are not read
as values. A missed label, mixed crop or failed detector can defeat these cues.
**All fields, including unknowns, stay local** (`cloud_allowed:false`). There
is no remote sender or route. See [E28](../docs/research/experiment-log.md#e28--ruled-form-fields).
