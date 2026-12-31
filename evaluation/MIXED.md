# Mixed page draft experiment

This is a local development walkthrough, **not** a new planner or draft mode.
One RGB page goes to the [Rust example](../tools/inkroute/examples/structure/mixed.rs)
via `structure --mixed`. The [Python harness](mixed.py) runs only three
[generated pages](mixed_fixtures.py). It has no document argument or cloud
sender. Recognition is off unless requested. Use trusted executables only.

## Run

```sh
out=$(mktemp -d)
export INKROUTE_STRUCTURE="$PWD/tools/inkroute/target/debug/examples/structure"
nix develop --offline --no-update-lock-file --command cargo build --locked \
  --manifest-path tools/inkroute/Cargo.toml --features draft-png --example structure
mixed() {
  nix develop --offline --no-update-lock-file .#document --command \
    python3 -B -m evaluation.mixed --detector "$INKROUTE_STRUCTURE" "$@"
}
mixed --output "$out/layout"
# Optional local Apple Vision; no weights to download.
bash adapters/vision/swiftc.sh -warnings-as-errors \
  adapters/vision/{VisionWorker,main}.swift -o "$out/vision"
mixed --output "$out/vision-draft" --vision "$out/vision"
```

For independent line comparisons, first [provision and verify RevCity](../adapters/revcity/README.md#record-and-verify-a-runtime-pin).
Use a physical absolute runtime path and an independently recorded pin, not
a freshly computed substitute. No implicit network, setup, or inference retry.

```sh
nix develop --offline --no-update-lock-file --command cargo build --locked --release \
  --manifest-path tools/inkroute/Cargo.toml --features local-recognition --example revcity_evidence
py=$(nix develop --offline --no-update-lock-file .#revcity --command \
  python3.11 -IB -c 'import sys; print(sys.executable)')
mixed --output "$out/compare" --vision "$out/vision" --compare \
  "$PWD/tools/inkroute/target/release/examples/revcity_evidence" \
  "${runtime:?set runtime}/inkroute-revcity" "${INKROUTE_REVCITY_PIN:?verify first}" \
  "$py" "$PWD/adapters/revcity/runtime_pin.py"
```

`--mixed` on the evidence example admits only six exact synthetic frames
**after** routing. The original no-flag probe still admits only its one
fixed frame. Pixel drift (including renderer changes) can therefore stop
the experiment. Investigate before changing any digest. An evidence error
aborts that page; an ordinary Vision failure remains visible. Vision uses the
existing evaluation subprocess adapter, not the production draft supervisor.
This is not one production grant and does not change production limits.

## Reading the outputs

- **Plain text**: Full-width bands cover the source once. Prefer low-ink cuts
  roughly every 500 rows; subdivide at long quiet gaps unless that would
  exceed 25 bands. Vision reads these independently, in band order, not from
  recognized field strings. Suspected masks and located identifier values
  are whitened on the band copy only. `plain.suppressed` records these
  rectangles. `plain.gaps` lists one-based bands with no reading, including
  potentially empty margins. A failed band prevents a standalone `.txt`;
  JSON keeps partial output and every status. Internal Vision ordering may
  still mix columns. No guarantee of completeness or safe redaction.
- **Structure**: `structure`, `nodes`, `links`, `unresolved` and `fields`
  retain [the earlier geometry and context](STRUCTURE.md). `items` have
  overlay IDs; `source` means one-based structure ID for nodes and residual
  text, field ID for labels, masks and values. Link endpoints are structure
  IDs, not item numbers. Covered text proposals remain present but skipped.
  `empty` means no central mark detected, not proof of absence. A shape can
  carry a line even without a readable name. No kinship interpretation.
- **Node context**: Keep the whole shape. If upper ink is cooler than the
  local background and a lower stripe contains mostly contrasting non-cool
  ink, also try a wider `body` ending near that stripe. This may separate a
  printed caption or cut real writing. Never assume a particular role or
  take the better-looking reading. Bounds are half-open source `[x,y,w,h]`.
- **Routing**: Call Vision on eligible targets with 12 white pixels of padding.
  `compare_line` requests an independent RevCity attempt only with explicit
  comparison enabled, for line-shaped paired values or cursive residual text.
  Multiline shapes are not fed to the line model. Fields reference both
  attempts instead of choosing one. `disagreement` compares literal strings;
  inspect individual states, since a missing reading can also differ. See
  [alternatives](ALTERNATIVES.md) for uncalibrated character and word evidence.
- **Limits**: Plain bands, labels, and content are separate evaluation passes,
  each limited to 32 frames and 4,194,304 pixels. At most 16 content frames
  also receive comparison on the identical pixels. Limits leave explicit
  omissions. An incomplete structure or form list suppresses page reading.
  Sensitivity hints are fallible; even unknown material stays local.
- **Review**: The PNG keeps the full source with numbered boxes, connector
  support, possible caption cuts and band gaps. The JSON keeps the raw RGB
  source digest, grayscale frame digests, statuses and literal engine output.
  Treat recognized strings as untrusted. Overlays and reports are sensitive.

## Scoring

References enter only after recognition. Measure normalized (NFKC, casefold,
whitespace collapse) character edits on the independent text. Separately
count multiset matches and extras for whole-node Vision readings, directed
pairs with **both** endpoints read, and label/value pairs. The unnamed
connector on the mixed page counts in geometry tests, not named links.
A missing reading is not a match. The Vision control is fixed, not an engine
winner. Comparisons never change the scores. See [E29](../docs/research/experiment-log.md#e29--independent-text-and-mixed-page-evidence)
for failures, post-hoc tuning and the separate local diagnostic.
