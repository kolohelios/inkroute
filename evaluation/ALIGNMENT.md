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

## Local source windows (E51)

Reuse the nine familiar E50 pages and fixed inputs. Compare the Rust #103
aligner and the new one on the same items and saved Max reading. Render the
replay as a simulation and check source IDs, SVG view boxes and navigation.
Only after linking, load `lines` from the [pinned previews](BENTHAM.md),
verify the RGB pixels and run:

```python
from evaluation.window_audit import audit

counts = audit(items, cloud_text, v2_before, v2_after, lines)
```

Require exact v2 equality after removing only the source annotations. Count
all differences, including those without a crop. Use the standard Bentham
one-to-one assignment at IoU ≥ 0.5 across **all** `text` and `writing` items
before looking up the proposed IDs. Count missing assignments as unmatched,
including cases where a competing box won. For assigned windows apply the
E50 text locator to both readings against the reference lines in polygon
order. Count agreement only when both select the assigned line, conflict if
either selects a different one, otherwise inconclusive. The two checks are
not independent of the evidence used to make proposals. Overlapping boxes
can contain extra or clipped text; agreement cannot establish crop accuracy.

Post hoc, mark each linked window unread in isolation and repeat the direct
alignment. Count abstentions and replacements; compare each replacement
rectangle with the removed one, without treating overlapping alternatives
as known correct. Separately run the packaged CLI on row 37 with fresh Vision
and a simulation requiring the E50 request digest. Do not infer live dispatch
eligibility from the nine-page direct replay.

## Highlight comparison (E52)

Use the same stored E51 inputs and compare the #104 review renderer with the
[new one](../consumer/CLOUD.md#reviewing-line-pairs). Do not feed reference
text back into either. For every `cloud-diff-N` list item check the two
`excerpt` elements, the original crop's `viewBox` if present, and the
navigation targets. Decode HTML entities after removing markup. Require
identical paired strings before and after. Removing marked text on both sides
of a new pair must leave identical strings. Count marked Unicode characters
on both sides, not UTF-8 bytes, and count separate mark elements as well.
Compare the combined highlighted length per pair, retaining ties, increases,
long-line fallbacks and spacing-only changes. Check numeric links separately;
exclude unpaired text from that denominator, not from the review.

Run the [synthetic tests](../consumer/CLOUD.md#network-free-test), including
all 961 pairs of word lists of length zero through four over a two-word
alphabet. Enumerate matching index subsets independently to check which pairs
occur in every maximum alignment. Separately replay rows 37 and 41 through
the packaged CLI with fresh Vision and an exact RGB-bound simulation; check
the draft and review, distinguishing optional historical-reader differences.
These checks do not measure human effort. Less marked text can also mean more
individual highlights to inspect.

## Unpaired passages (E53)

Use the E52 inputs and paired-line results, not reference text. Compare the
new review to #105. Independently reconstruct expected groups by counting
the preceding paired positions for each nonblank line on its own side.
Use `(band item ID, local line)` for local order and cloud line number for
cloud order. Count each omitted band at its position in the draft, separate
from lines. Pool entries with the same preceding-pair count and omit empty
intervals. Verify every position once, order within each side, both boundaries,
previous/next navigation and numeric cues based only on unplaced text. Check
that original difference readings, highlights, crops and numbers are unchanged.

The [network-free checks](../consumer/CLOUD.md#network-free-test) include
all 20 monotonic partial pairings of two three-line sequences. Also check
blank lines, omissions, hostile markup, spelling-based context, no pairs and
no gaps. Separately replay the packaged E52 rows 37 and 41 with fresh Vision
and simulations bound to each saved request digest. Compare the two drafts,
items and alignments; expect the new simulation executable to have a different
broker pin. No real broker or network is needed. In WebKit, follow the passage
links and inspect the source navigation and omitted-band notices. These are
presentation checks, not proof of correct line order or reviewer benefit.
