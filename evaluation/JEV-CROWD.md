# Does Vision need neighboring pixels, or just space?

[E17](JEV-MULTI.md) recovered punctuation with 12 pixels of surrounding
source. Two things changed together: the dimensions of Vision's input and
the ink it could see. This experiment separates them. **No new Jev calls**:
this is a local crop diagnostic, not detection on unseen pages.

```sh
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.jev_crowd
```

[Replay](jev_crowd.py) reconstructs every Vision `INK1` frame and requires
its exact SHA-256 in the [synthetic record](jev_crowd_observations.json).
The operator ran 268 distinct frames sequentially on Apple Silicon using the
same Vision worker binary as E17. All 24 frames shared with E17 yielded the
same readings. No failed attempts. Duplicate frames reuse one observation,
not independent repeats. Ordinary CI runs without a model or credentials.

## Paired design

Use the six nonempty E17 pages, 12 cursive targets (175 normalized characters).
The two zero-count pages offer no crops. Make [three independent twins](jev_crowd_pages.py)
per page, using reference geometry **only to place distractions**: a printed
`9` three pixels to the left, `Note` three pixels below, or a two-pixel rule
four pixels below spanning half the target width. No target pixels change.
These are controlled perturbations, not independent writers or natural pages.

1. **Fixed:** reuse the clean refined coordinates. Every tight crop must be
   byte-identical across all four conditions. No label text goes to the worker
   except what is actually present in the crop pixels.
2. **Refit:** start from the original Jev boxes and rerun the unchanged E17
   ink adjustment on the modified pixels. Jev never saw the changes. This
   isolates whether nearby marks move local boundaries.
3. Compare tight input against a 12-pixel border per side: all white, two
   pixels of source plus ten white, or all source. All three bordered inputs
   have identical dimensions for each box. Score localization on the box
   **before** the margin. E17 one-to-one matching, IoU ≥0.5, NFKC, case
   folding and whitespace collapse apply; punctuation counts.

## Results

Exact localized readings out of 12. Every arm matched 12/12 boxes, including
those that mistakenly captured printed text. These results are for the
handwriting only, not total page transcription.

| Boundaries | Neighbor | Tight | White | Two source | All source |
| --- | --- | ---: | ---: | ---: | ---: |
| Fixed | None | 5 | 12 | 12 | 12 |
| Fixed | Left digit | 5 | 12 | 12 | 12 |
| Fixed | Note below | 5 | 12 | 12 | 11 |
| Fixed | Rule | 5 | 12 | 12 | 12 |
| Refit | None | 5 | 12 | 12 | 12 |
| Refit | Left digit | 3 | 6 | 4 | 5 |
| Refit | Note below | 3 | 4 | 4 | 4 |
| Refit | Rule | 5 | 12 | 12 | 12 |

A white border alone recovered all seven missing punctuation marks on the
clean sample. With a note below, the all-source arm went from 6/175 edits at
fixed boundaries to 40/175 after refitting. It reproduced the literal `Note`
on eight lines. Merely switching the margin to white could not undo ink
already inside the box. Conversely, the left digit never appeared as `9`,
but added bullets and other symbols appeared in readings. Marker counts alone
understate contamination; replay also reports exactness and edit totals.

## Post-hoc attempt and counterexample

After inspecting those results, try splitting a narrow lower band off the
refitted box when at least three empty rows separate it from the main line.
Require the upper ink to span at least half the width and reach two thirds
of the box height, and the lower ink to span less than one third of the width.
This changed all 12 note boxes and none of the other 36. It restored 12/12
exact with any bordered input for the note case. Left-digit performance did
not improve. There were 48 additional distinct frames in this follow-up,
included in the 268 total.

The [punctuation counterexample](test_jev_crowd.py) draws a legitimate
exclamation dot below a word. The split drops it even with 12 extra source
pixels. That is a geometry failure, not a measured OCR error. Do not use the
split to discard ink. Preserve alternative boundaries and test recognition
on blind crowded-page proposals, including detached accents, corrections,
short neighboring words and layouts where the extra ink belongs to the line.
