# Offline line-pair checks (E50)

Do not use this check to choose a reading, dispatch a reader or resolve
ambiguous lines. It compares two alignment objects for **identical input
strings**, after recognition. No images, keys or network are needed for the
[synthetic tests](../consumer/CLOUD.md#network-free-test).

## Inputs and checks

Use the E49 saved local reports and E45 Max whole-page strings for familiar
[Bentham validation previews](BENTHAM.md) 28, 30, 33 and 37–42. These are
external research inputs, not checkout fixtures. Use E43 `pkg` bands for the
first six rows and E44 reports for the last three. Check the original image
digest and that the saved E45 Vision words agree with the primary candidate
bands. Do not include omission notices, line specialists or reference text in
either alignment. Compare the Rust `alignment::align` from #102 with the
[current version](../tools/inkroute/src/authorization/transcribe/alignment.rs)
on `items` and `cloud.text` in an offline test harness. This direct check is
not a second authorization or a demonstration of actual broker dispatch.

After both runs, supply the page's newline-separated reference transcription:

```python
from evaluation.alignment_audit import audit

counts = audit(items, cloud_text, v1_alignment, v2_alignment, reference)
```

`audit` checks line coverage, reading order, status against exact text,
identity of all prior placements, and explicit spelling provenance for new
pairs. Count every old and new pair. Count unplaced lines separately on each
side. Reject inconsistent comparisons rather than silently discarding lines.
Also verify that each new pair has a labeled review link to its band.

## Reference proxy

Fixed before inspecting reference agreement, not a calibrated accuracy test:

1. Lowercase each line, keep alphanumeric characters and take the set of all
   overlapping five-character strings. For each reference line retain only
   strings absent from all other reference lines on the page.
2. For each proposed pair locate its two readings **independently**. Count
   distinct shared strings per reference line. Require at least four and a
   lead of at least three over the runner-up; otherwise abstain.
3. Report `agree` for the same reference line, `conflict` for distinct lines,
   and `inconclusive` when either reading abstains. Do not drop abstentions.
   This uses some of the same textual evidence as alignment. It cannot prove
   physical location, an accurate transcription or the absence of false links.

## Additional stress checks

Post hoc, for every new pair delete just its proposed cloud line, starting
from the full page each time. Repeat alignment and check whether the same
local line now has a partner. This tests accidental relinking, not performance
on naturally missing material. Also try distinct invented records with nearly
identical wording: a unique nearest line need not be the right one. Keep the
original transcripts visible and preserve the abstentions.
