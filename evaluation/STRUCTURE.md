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
