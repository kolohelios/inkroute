# Can a style classifier improve routing?

This synthetic development experiment separates three decisions: **is this
page a form**, **where is handwriting**, and **what style is in a region**.
The classifier predicts appearance, not an engine or a transcription.
Nothing in `inkroute draft` uses these predictions. There is no credential
handling, HTTP sender or paid CI job here.

The [multi-line follow-up](JEV-MULTI.md) tests zero through three cursive
lines, local boundary refinement and actual OCR on predicted crops.

## Replay the comparison

From the checkout with the pinned Nix shells available:

```sh
nix develop --offline --no-update-lock-file --command cargo build --locked \
  --manifest-path tools/inkroute/Cargo.toml --features draft-png --example evaluate
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.jev tools/inkroute/target/debug/examples/evaluate --replay
```

Omit `--replay` to inspect request sizes, hashes and the current Rust
`script-slant-v2` classifications without loading observations. Replay uses
[recorded synthetic answers](jev_observations.json), **not live inference**.
A changed PNG, prompt or routing option changes the request hash. Replay
rejects missing or unused observations rather than attaching them by position.
Use the same rendering environment; different Pillow or compression builds
may change PNG bytes even when an image looks identical.

## Protocol

- [16 standalone probes](jev_fixtures.py): three each of machine print,
  separate pen strokes (block capitals and digits), connected cursive and
  mixed styles, plus two empty fields and two non-text graphics. Examples
  include June across styles and the same four digits in two styles. One
  six-way `choice` per probe. These are generated directly, not cut from a
  page with reference boxes. The initial two 384×88 requests were rejected
  with HTTP 400 before any decision (0/2 usable, no fee). The new input
  protocol adds 148 rows of matching paper above and below each region,
  without rescaling. Its results are reported separately. Do not infer a
  universal minimum dimension from this observation.
- [Four complete pages](jev_pages.py): a permit, a form with empty fields,
  an office memo with label-like lines and a letter. A `noul` question asks
  about forms (threshold 0.5). A separate `box` question on the same page
  asks for a single cursive line. Score the predicted fractional rectangle
  against the bounds of the rendered pen ink, using intersection over union
  (IoU) ≥0.5. Never transmit the reference, coordinates, IDs or expected
  answer. Every page contains one target; this does not measure absence
  detection, multiple lines, reading order or full-page segmentation.
- [OpenRouter Decisions](https://openrouter.ai/docs/guides/features/decisions),
  TypeSafe Jev 1.16 (`20261216`), fixed `typesafe/zdr` route, no fallback.
  The separately authorized operator run used only generated PNG images and
  the fixed questions in [jev.py](jev.py). Neither model scores nor reported
  confidence are calibrated here. Missing, malformed and refused answers
  get no credit; a partial page still counts both targets.
- **Independent OCR comparison:** nine single-style probes, original 384×88
  grayscale pixels sent unchanged to the two local workers in separate
  `INK1` frames, sequentially on Apple Silicon. The other seven probes have
  no single target engine and are not scored as OCR lines. No OCR uses a
  reference string. Count NFKC/case-folded, whitespace-normalized character
  edits, including deletions for missing readings. The Rust policy maps
  print to Vision, cursive to RevCity and unknown to manual. The illustrative
  Jev policy maps print and block to Vision, cursive to RevCity and everything
  else to manual. The oracle takes the lower of both edit counts **after**
  scoring each line. It cannot be used at inference time.

## First measurements

Jev classified **16/16** padded regions correctly. It gave the permit and
blank request form scores of 0.98 each, versus 0.02 for the memo and letter.
All four cursive lines cleared IoU 0.5 (0.907, 0.876, 0.837, 0.863 respectively;
mean 0.871). The initial two rejected region requests remain failures of the
unmodified input protocol, not successes of this one. The 20 billed decisions
cost $0.000503118 in total; median HTTP time was 300 ms per request excluding
billing checks. These are observations, not a latency or price guarantee.

| Single-style policy | Normalized edits / 57 characters |
| --- | ---: |
| Always Vision | 0 |
| Always RevCity | 21 |
| Rust slant policy | 11 |
| Jev style policy | 1 |
| Per-line oracle | 0 |

Rust's three-way classifier sent all three block probes to cursive, abstained
on the printed digits, and classified all mixed probes as cursive. Its labels
cannot express block, mixed, blank or non-text. Jev's richer labels helped
here but routing cursive to RevCity changed `The river` to `The niver`.
Correct style does not establish the best engine. No automatic routing change.

The fixtures reuse a few pen paths, the page prompts have one handwriting
target, and one worker comparison is post hoc, not a held-out study. The
next test should freeze prompts and vary writers, resolution, orientation,
noise and incomplete lines. Include zero and multiple handwritten targets,
signatures and overlapping labels; compare real OCR on the detector's own
boxes. Keep page omissions and failures in the denominator and measure
correction effort, not just label accuracy.
