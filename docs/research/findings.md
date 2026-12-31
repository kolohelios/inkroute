# Findings that changed the design

## A missing region is not a recognition error

In the [held-out line smoke test](../../evaluation/README.md#first-held-out-run-macos-270-arm64),
missing a faint line happened to cost the same number of character edits as
recognizing it badly. Only one failure can be repaired by changing OCR workers.
The [POPP pilot](../../evaluation/POPP.md) failed before OCR on every page.
Track coverage, order, splits, merges and abstentions alongside text metrics.
A zero-error result on selected crops can coexist with unusable page output.

## Style, structure and best reader are different questions

A region can be handwritten on a form, in a letter or beside a table. Its
style alone cannot establish which marks belong together or which engine will
read them best. [Jev](../../evaluation/JEV.md) correctly labeled every padded
style probe, but the illustrative policy made an error Vision alone avoided.
Conversely, a specialist can recover useful name fragments that a general
model misses. Test actual recognition after selecting a region, not just the
class or box. Keep the whole page available for context within its grant.

## Recognition depends on the pixels the model actually sees

Replacing artificial joins with [continuous pen trajectories](../../evaluation/PAGES.md#continuous-word-strokes)
changed the score without changing the recognizer. In a separate line probe,
a one-pixel shear changed a middle word. Trimming helped one reading and hurt
another. RevCity scales to a fixed height, so even adding white space changes
stroke scale. Do not erase a rule crossing handwriting on the only copy.
Preserve original pixels, transformations and all attempts. Variants of one
crop are correlated, not independent votes.

[Multi-line localization](../../evaluation/JEV-MULTI.md) exposed two distinct
problems: the box questions returned rectangles even on blank fields, and
sharper geometry alone did not improve exact line readings. A separate count
suppressed the empty-page proposals. After local adjustment, giving OCR a
little surrounding image restored punctuation without enlarging the box used
for attribution. The [crowding probe](../../evaluation/JEV-CROWD.md) found that white padding
alone was sufficient on the clean samples. Nearby printed notes confused
boundary refinement more than the margin itself. All boxes still passed the
overlap threshold even when Vision copied an extra word on eight lines.

## Agreement can repeat an error

In the [cloud comparison](../../evaluation/VLM.md#one-off-synthetic-cloud-comparison),
every wrong structured field also appeared in that model's separate text pass.
Some errors looked like plausible spelling corrections or substituted visually
similar characters from another alphabet. Preserve verbatim strings. Normalize
only for explicitly named metrics. Compare unsupported assertions with
omissions: leaving an answer empty differs from supplying a plausible wrong one.

## Weak evidence can be local to a letter or span

In an exploratory RevCity probe, the reference spelling was absent from the
best reading but appeared among retained alternatives. Another line was too
ambiguous for a reliable blind human reading. The distinction matters:

- A high-scoring prefix need not justify a surname. A low character score does
  not reveal which alternative is right, and an omitted letter has no peak.
- A spelling known from another source is not a direct observation of ink.
  Human readings can be uncertain, copied twice or corrected later. Version
  references independently and preserve what the reviewer could not read.
- Partial reference overlap is not accuracy. Matching common words out of
  order does not penalize invented text. Mask explicitly unknown spans, report
  their coverage separately and retain a full-page denominator wherever known.

See [uncertainty](../decisions/003-recognition-uncertainty.md) for what the
probe actually computed and why it is not a confidence calibration.
