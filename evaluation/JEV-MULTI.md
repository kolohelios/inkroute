# Can Jev find multiple handwritten lines that Vision can read?

**Synthetic development only.** In the [first pilot](JEV.md) every page had
one cursive line. This time the model had to distinguish none, one, two or
three and supply separate locations. We scored only the cursive lines, not
page transcription, printed labels, field association or reviewer time.

## Reproduce without models or credentials

```sh
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.jev_multi
```

To include the local layout control, build `evaluate` as in the [first
pilot](JEV.md#replay-the-comparison) and append
`--evaluator tools/inkroute/target/debug/examples/evaluate` to the command.
[Replay](jev_multi.py) checks hashes of the exact synthetic requests and
Vision `INK1` frames against [frozen observations](jev_multi_observations.json).
No live sender, workers, model downloads or paid CI. Byte-level changes in
rendering or compression can invalidate replay. Replaying is not rerunning a
model or estimating its variability.

## What was fixed before inference

[Eight 800×1000 grayscale pages](jev_multi_pages.py): empty ruled form, typed
memo with signature rule, signed form, annotated prose, two entries crossing
rules, two marginal additions, three-line letter and a faded resampling of the
same letter. Two pages per count. The simulated signature is an ordinary
cursive name. The pages reuse five pen paths, not independent writers.

- One image per OpenRouter Decisions call to TypeSafe Jev 1.16 (`20261216`,
  `typesafe/zdr`), no fallback or inference retries. Four parallel questions:
  count and first, second and third cursive rectangles from the top. No
  supplied count, boxes, reference text or page ID. No class for overflow.
- Accept only the first *count* slots. Reject a missing or invalid count rather
  than treating it as zero. Preserve duplicates, never substitute later slots.
  Convert fractional boxes to half-open pixel bounds by flooring left/top
  and rounding right/bottom up. No confidence threshold or score calibration.
- Send only original grayscale crop pixels to the local Apple Vision worker,
  sequentially on Apple Silicon. Compare tight bounds and 12 additional source
  pixels on each side, clipped to the image, **not** artificial white padding.
  Keep geometry unchanged for scoring. Also run tight reference boxes as a
  diagnostic; reference locations never guide the automatic arms.

## What happened

Jev got **8/8 counts** right. Each negative page still returned three boxes;
using rectangles alone would have sent six unnecessary crops to OCR. Two
second-line predictions failed IoU 0.5: one cut off the bottom of a ruled
entry (0.375), the other included too much space beside a memo annotation
(0.484). The latter yielded the right date with extra context but still failed
attribution. Both letter variants localized all three lines.

**Follow-up after inspecting those failures:** [refine locally](jev_refine.py)
using only pixels and the prediction. Search a quarter of a line height farther
on each side and half a height above and below. Count pixels below gray 208,
ignoring rows at least three-quarters dark in the analysis mask only. Group
supported rows across gaps up to one eighth of the proposed height. Use the
unique band with greatest positive vertical overlap, otherwise preserve the
box. Bound the ink in that band, then independently choose the OCR margin.
Also test refined tight and expanded reference crops to separate the effects.
No extra model decisions. This is a Python evaluation prototype, not Rust
runtime behavior.

| Vision input | Located /12 | Located and exact /12 | Attributed edits /175 | Ordered edits /181 |
| --- | ---: | ---: | ---: | ---: |
| Jev tight | 10 | 6 | 46 | 24 |
| Jev +12 | 10 | 10 | 41 | 18 |
| Refined tight | 12 | 5 | 7 | 7 |
| Refined +12 | 12 | 12 | 0 | 0 |
| Reference tight (diagnostic) | 12 | 10 | 2 | 2 |
| Reference +12 (diagnostic) | 12 | 11 | 1 | 1 |

- [Attribution](jev_multi_scores.py) maximizes one-to-one matches at IoU ≥0.5,
  then summed IoU, then index order, never using text. Compare normalized
  strings within matches. Missing targets cost deletions; unmatched output
  costs insertions. A misplaced reading can incur **both**, even if legible.
- Ordered edits ignore coordinates. Join cursive lines in predicted ordinal
  order within each page and compare with top-to-bottom references. Six
  intervening spaces explain the different denominator. Both metrics use
  NFKC, case folding and collapsed whitespace; punctuation still counts.
- The Rust `print-grid-v6` layout control proposed 58 lines, including print.
  For 6/12 cursive targets at least one proposal reached IoU 0.5. This is
  coverage, not a handwriting classifier or a competing OCR score.
- Eight individually reconciled calls cost **$0.000442407** total. Median
  HTTP time 314.5 ms, excluding billing checks and local processing. Vision
  processed 72 distinct frames. No hosted billing is required for replay.

The [crowded-crop follow-up](JEV-CROWD.md) holds Jev proposals fixed and
introduces nearby print. It separates margin effects from changes to the
local boundary adjustment.

## What we still need to break

Tighter localization alone lost punctuation. Margins helped here, but can
admit neighboring labels or another writer's line. Cropping to reference ink
is not an upper bound on OCR. The adjustment was designed on these pages;
freeze it before testing crowded rows, shortened rules, stamps, skew, new
writers, blank negatives and more than three targets. A bounded count is not
a general page segmenter. No historical generalization or routing change.
