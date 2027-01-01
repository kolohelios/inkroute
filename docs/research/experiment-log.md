# Public experiment log

IDs identify experiments, not releases. Unless noted, these are development fixtures, not held-out or historical OCR evidence. No entry measures human review time. OCR edit counts are normalized unless labeled raw; layout attribution is scored separately from flattened text.

## E01 — First held-out synthetic lines
[Protocol](../../evaluation/README.md#protocol) · [First run](../../evaluation/README.md#first-held-out-run-macos-270-arm64)
- **Hypothesis / method:** Fixture labels or a frozen 4%-ink heuristic can route print and script. On macOS 27.0 arm64, Vision and pinned RevCity each read the same four reference crops from two held-out synthetic volumes; layout gating replays those attempts, not OCR on detected boxes.
- **Observation:** Character/word edits: Vision 0/45 and 0/10; RevCity 22/45 and 8/10; fixture-label routing 4/45 and 3/10; automatic and layout-gated routing each 22/45 and 8/10. Exact names/dates were 2/2 each for Vision, 1/2 each with fixture labels and 0/2 each otherwise. Layout hit 3/4 slots, missing a faint date Vision read; no splits, merges or extras, and no inversion in just one comparable pair.
- **Impact / next:** The heuristic called both print fields cursive; equal edit counts hid the layout omission. Keep routing off and reserve new groups for evaluation. Font script is not handwriting.

## E02 — Faint notes and gutter order
[Unassisted print](../../evaluation/README.md#unassisted-synthetic-print) · [Assisted register](../../evaluation/README.md#assisted-register)
- **Hypothesis / method:** Recover faint lines and separate columns without annotations. Four rearranged print pages check crop geometry, order and transport; macOS Vision scores actual crops. A separate register checks the assisted path.
- **Observation:** Regression checks require recovery of 2/3 faint notes within three pixels per ink edge; the gray-230 note stays uncovered (10 character and 2 word deletions). The gutter case requires 4/4 boxes in column order; the old detector merged the top pair and inverted the lower pair, but its merged crop was not OCR-scored. The assisted register needs a simulated reviewer to add the fourth box.
- **Impact / next:** Distinguish automatic recovery from assisted rescue and geometry from text; keep the below-threshold note as a negative.

## E03 — Unassisted whole-page print baseline
[First native observation](../../evaluation/PAGES.md#first-native-observation-1)
- **Hypothesis / method:** A pixel-only draft can preserve reviewable structure and text. Run `print-columns-v3` (`19c1035c`) with Vision on five pages, macOS 27.0 Apple Silicon, Pillow 13.0.0.
- **Observation:** Localized 24/35; edits 169/681 characters and 28/114 words; exact attributed names and dates each 4/8, with 0/60 order inversions. The census read at 0/127 character edits but localized 1/9 regions and 0/6 individual values. Degraded print localized 3/6; 73 spurious boxes among 78 proposals tripped the 32-attempt guard, costing 168/168 characters and 27/27 words.
- **Impact / next:** Filter noise and recover cells without relaxing the guard or dropping refusals.

## E04 — Specks, ruled cells and a faint date
[Speck filter](../../evaluation/PAGES.md#isolated-speck-filter-comparison) · [Grid](../../evaluation/PAGES.md#ruled-grid-comparison) · [Faint line](../../evaluation/PAGES.md#faint-line-recovery-beside-a-dark-mark)
- **Hypothesis / method:** Target layout failures without changing OCR. Compare `print-columns-v3` → `v4` → `print-grid-v5` → `v6` on matching page pixels and Vision worker hashes.
- **Observation:** v4 cut degraded proposals 78→6 and extras 73→1; localized 5/6 and cut edits to 18/168 characters and 3/27 words, but missed the date. v5 raised census localization 1/9→9/9, with 6/6 values in the right cells and exact; text stayed at 0/127 edits. v6 suppressed the blocking mark on the layout copy, giving 6/6 and 0/168 on the notice; across five pages, 35/35 localized, 8/8 names and 8/8 dates exact, and 1/681 character and 1/114 word edits (from 19/681 and 4/114).
- **Impact / next:** Preserve the limits and test new noise and grid patterns; the paler E02 note still fails.

## E05 — Field-link suggestions and verse negatives
[Stacked](../../evaluation/PAGES.md#field-pair-development-suite) · [Across gutter](../../evaluation/PAGES.md#side-by-side-development-suite) · [Missing value](../../evaluation/PAGES.md#one-missing-value)
- **Hypothesis / method:** Geometry can suggest directed label→value links. Portable and Apple Silicon Vision runs score one-to-one attributed endpoints at IoU ≥0.5: stacked fixtures (`synthetic-field-pairs-v1`) and eight side-by-side pages (`synthetic-side-fields-v1`/`v2`).
- **Observation:** Stacked: 54/54 lines, 5/5 target links, 2 false of 7 proposed (both in the poem). Across the gutter: 56/56 lines, 7/10 targets in v1 and 10/10 in v2, with 3 verse false links in both (10 and 13 proposals). v2 marked the one missing value's label; a separate ninth-page gap control produced 3 false links and 1 false marker where v1 abstained. Vision read both endpoints exactly for every correct link in completed runs; a separate v1 Vision run exceeded budget.
- **Impact / next:** Treat links and markers as suggestions, not field semantics; test more competing prose and verse layouts.

## E06 — Paragraph membership and order
[Paragraph suite](../../evaluation/PAGES.md#paragraph-development-suite)
- **Hypothesis / method:** Group lines without changing the underlying stream. `synthetic-paragraphs-v1` compares portable and Vision drafts on three print pages against ordered groups and adjacent joins.
- **Observation:** Both localized 28/28, with 0/117 inversions, 12/12 exact groups and 16/16 joins with no extras. Vision matched 12/12 normalized group texts and scored 0/951 character and 0/182 word edits. Removing the grouping fields reproduced the ordinary reports.
- **Impact / next:** Check grouping on unseen layouts; do not pool these pages with the five-page baseline.

## E07 — Deskew improves attribution, not flattened OCR
[Tilt protocol](../../evaluation/PAGES.md#tilted-print-development-suite) · [First native observation](../../evaluation/PAGES.md#first-native-observation)
- **Hypothesis / method:** Opt-in deskew separates tilted lines. `synthetic-skew-v1` compares ordinary and deskew drafts on one seven-line note at seven angles (−6° to +6°, including 0°), in portable and Apple Silicon Vision modes.
- **Observation:** Localized 19/49→49/49 in both modes; native merges 5→0, exact attributed names and dates each 3/7→7/7, and character edits unchanged at 0/1,680. Corrections had the expected sign on 6/6 tilted pages; the control was unchanged.
- **Impact / next:** Measure attribution as well as OCR; repeated rotations are not independent samples or a supported angle range.

## E08 — Slant routing loses to default Vision
[Slant experiment](../../evaluation/PAGES.md#slant-routing-experiment)
- **Hypothesis / method:** Classify line appearance before routing. Compare `script-slant-v1` with the `print-grid-v5` Vision baseline on identical five-page inputs, using pinned RevCity for cursive and manual handling for unknowns.
- **Observation:** Called 17/18 print targets print (one missed); 13/17 script targets cursive and 4/17 unknown. Vision-only vs routed vs routed without RevCity: 19/681 vs 183/681 vs 331/681 character edits; 4/114 vs 50/114 vs 58/114 word edits. Routed census readings dropped from 6/6 exact to 0/6 despite correct cells. `script-slant-v2` migration parity on 19 inputs per mode (native Vision only) is not a routing gain.
- **Impact / next:** Keep default Vision. Style labels do not predict the better transcript, and manual omissions count against the page.

## E09 — Same-crop worker comparison
[Paired lines](../../evaluation/PAGES.md#paired-line-comparison)
- **Hypothesis / method:** RevCity may supply useful alternatives to Vision. Run both on the same five development pages and score streams independently against a matched Vision-only control; no best-of score.
- **Observation:** Vision vs RevCity: 19/681 vs 401/681 character edits and 4/114 vs 102/114 word edits. Disagreement on all 34/34 proposals with text; neither read the extra proposal. Of 35 targets, 33 were exact only in Vision, 2 in neither and 0 in RevCity alone or both. No RevCity attempt was blocked; 331 s paired vs 6.8 s Vision-only includes runtime checks.
- **Impact / next:** Disagreement is not evidence of a useful alternative. Test candidate usefulness and review cost separately on appropriate material.

## E10 — Pen stroke shear and joins
[Pen suite](../../evaluation/PAGES.md#pen-stroke-development-suite) · [First paired observation](../../evaluation/PAGES.md#first-paired-observation)
- **Hypothesis / method:** Added shear or lowercase joins change recognition. `synthetic-pen-v1` renders four treatments of one five-line pen letter; paired Apple Silicon Vision and RevCity use identical page pixels.
- **Observation:** 20/20 line instances localized, no inversions, text from both workers for all proposals. Vision vs RevCity character edits per 71: upright separate 13 vs 20, slanted separate 11 vs 15, upright joined 13 vs 22, slanted joined 11 vs 15 (totals 48/284 and 72/284). Word edits 23/64 and 41/64; 13/20 lines exact in neither stream.
- **Impact / next:** Slant helped both here; repeat with independent writers before inferring any engine-selection rule.

## E11 — Continuous word strokes
[Continuous strokes](../../evaluation/PAGES.md#continuous-word-strokes)
- **Hypothesis / method:** Redrawing the same letter as continuous word paths may change readability. Compare `pen_slanted_joined` with single-path alphabetic words (separate dots and crossbar), sequentially with the same Vision worker.
- **Observation:** Both localized 5/5 lines; character edits fell from 11/71 to 1/71 (a missing period). Shape, weight, spacing and placement changed as well as connectivity.
- **Impact / next:** Keep separate from E10; isolate geometry changes before attributing the gain to joins or an engine improvement.

## E12 — POPP historical row localization
[Protocol and result](../../evaluation/POPP.md#protocol-and-first-result) · [Dataset attribution](../../evaluation/POPP.md#attribution)
- **Hypothesis / method:** `print-grid-v6` might localize rows on public historical scans without OCR. `popp-generic-train-layout-v1` uses ten 1926 Paris census training pages; score pixels-only proposals one-to-one against ALTO rows at IoU ≥0.5.
- **Observation:** `layout_limit` on 10/10 pages, zero proposals and 0/299 annotated rows matched; one slot had no ALTO box. No order pairs. More than 99.6% of every page was below gray 208; facing pages may share a writer.
- **Impact / next:** Preserve limits and baseline; test background normalization separately. This is development row localization, not cell accuracy, OCR or US census evidence.

## E13 — Local VLM structured extraction
[Protocol](../../evaluation/VLM.md#protocol) · [Structured observations](../../evaluation/VLM.md#structured-development-observations-apple-silicon)
- **Hypothesis / method:** Read full pages even when the line detector abstains. `synthetic-vlm-v1` uses Qwen3-VL-2B-Instruct Q4_K_M (Q8_0 projector), llama.cpp b13842 on Apple Silicon, fixed schema prompt, grammar and Rust validation. Compare a role-informed census strip arm and localized Vision control.
- **Observation:** Two runs agreed: whole-page verbatim 6/6 census, 3/3 registration and 4/4 marriage. Detected strips scored 5/6 (added accent); prompt and visual context both changed. Vision scored 6/6, 0/3 and 0/4; the forms were blocked before OCR. Occupation stayed blank, and the unrelated letter elicited no records. Generic JSON with verbal lists failed validation on all three forms; explicit empty templates helped during prompt development.
- **Impact / next:** Freeze prompts and test new forms; neither valid JSON nor this blocked control establishes superior recognition, and the whole-page output has no line coordinates.

## E14 — Local VLM independent plain text
[Dual-output observations](../../evaluation/VLM.md#dual-output-observations-apple-silicon)
- **Hypothesis / method:** A separate full-page text prompt can preserve content outside the schema. `synthetic-vlm-v2` uses the same local runtime as E13, independent calls and nonempty line strings after empty-string repetition truncated a letter reply.
- **Observation:** Two runs agreed. Raw/normalized character edits: census 7/127 and 0/127; registration 2/176 and 0/174; marriage 3/192 and 1/190; letter 4/71 and 4/71. Structured fields were 13/13 verbatim; text was verbatim on 0/4 pages. Text added a marriage-name accent and an extra word on the letter, which had no structured records.
- **Impact / next:** Keep drafts separate and review against the image; test truncation and omissions on new inputs.

## E15 — One-off cloud synthetic comparison
[Cloud result](../../evaluation/VLM.md#one-off-synthetic-cloud-comparison)
- **Hypothesis / method:** Larger models may improve whole-page text without improving exact fields. Separately authorized run at `0e0c800d`: four native-font pages × two independent prompts × three fixed routes; no retries or fallback. Same validator and scorers as local, but JSON mode differs from local grammar.
- **Observation:** 24/24 replies validated. Verbatim fields, raw edits /566, normalized edits /562: local 2B (earlier) 13/13, 16, 5; Qwen3-VL 235B Instruct (`deepinfra/fp8`) 12/13, 7, 3; Qwen4 35B `20261203` (`alibaba`) 11/13, 6, 2; Qwen4 Max `20261115` (`alibaba/us-east-1`) 12/13, 5, 1. No cloud model missed a populated field or asserted an extra. Each repeated its wrong field text in its independent transcription. Reconciled total: $0.01780514 for 27,612 input and 1,608 output tokens.
- **Impact / next:** Agreement is not verification; four prompt-development pages do not rank historical performance. Observed costs do not guarantee future billing; no paid CI or sender was added.

## E16 — Jev v1 style, form and single-line boxes
[Protocol](../../evaluation/JEV.md#protocol) · [First measurements](../../evaluation/JEV.md#first-measurements)
- **Hypothesis / method:** Separate form recognition, handwriting localization and style from engine choice. TypeSafe Jev 1.16 (`20261216`, `typesafe/zdr`) answers six-way style probes, form scores at 0.5 and one box per page at IoU ≥0.5. Compare policies post hoc using Vision and RevCity on nine original single-style crops, including Rust `script-slant-v2`.
- **Observation:** Unpadded requests yielded 0/2 usable (HTTP 400); padded style probes 16/16, form decisions 4/4, single boxes 4/4 (mean IoU 0.871). Twenty billed decisions cost $0.000503118. Character edits over 57: always Vision 0, always RevCity 21, Rust policy 11, Jev policy 1, post-score oracle 0. Jev routed a correctly labeled cursive line to the worse reader.
- **Impact / next:** No routing change. Freeze prompts, vary writers and image conditions, include zero and multiple handwritten targets, and compare OCR on actual detector boxes with failures and correction effort counted.

## E17 — Counting, locating and reading multiple cursive lines
[Protocol and replay](../../evaluation/JEV-MULTI.md)
- **Hypothesis / method:** A separate count decision can suppress spurious ordinal boxes. Ask Jev 1.16 for a count and three boxes on each of eight synthetic pages. Test Vision on the accepted crops with and without 12 pixels of surrounding source. After seeing failures, try local ink refinement and additional crop controls.
- **Observation:** Counts 8/8 despite six raw boxes on the two negative pages. Original proposals matched 10/12 lines; Vision read 6/12 exactly, or 10/12 with context. Refinement matched 12/12, but tight crops lost punctuation (5/12 exact); adding context reached 12/12. Eight calls cost $0.000442407. No new paid calls for refinement or OCR.
- **Impact / next:** Keep localization boundaries separate from the pixels used for OCR. Freeze the adjustment before testing unfamiliar hands, crowded rows, nearby print and pages outside the count range. Post-hoc development result, not an automatic routing rule.

## E18 — Does the margin help, or does Vision just need space?
[Paired stress test and replay](../../evaluation/JEV-CROWD.md)
- **Hypothesis / method:** Compare tight, white and real margins on 12 E17 cursive targets. Add neighboring print or rules without changing the targets. Freeze E17 boxes, then rerun local refinement from the same Jev proposals. No new inference on Jev.
- **Observation:** White padding alone recovered all seven tight-crop misses on clean lines. With a note below, 12 pixels of source context gave 11/12 exact at fixed bounds but 4/12 after refinement, despite 12/12 localization. A post-hoc split restored 12/12 there, failed to address side labels (5/12) and clipped a genuine punctuation mark in a constructed negative.
- **Impact / next:** Preserve the unmodified proposal and competing crops. Measure imported text and clipped marks, not just overlap. Test blind proposals on unfamiliar pages before changing the engine.

## E19 — Blind versus role-informed localization on a historical form

**Exploratory only.** One separately authorized non-public scan. No published
input or replay, exhaustive annotation, independent writer sample or measured
review time. The comparison regions were previously selected for OCR, not
traced ink boundaries. Do not combine these results with synthetic scores.

- **Question:** Can a decision model locate handwriting without prior field
  identities? Send the same metadata-free grayscale page to Jev 1.16 in three
  fixed-route Decisions calls: generic page attributes and boxes, six ordinal
  answers on the first panel, then named field roles. No expected strings,
  reference boxes, template, identifiers or previous answers in the requests.
  The third pass is assisted by field roles, not blind layout discovery.
- **Observation:** The form, print, cursive and two panels were identified.
  Generic and ordinal probes both found the first entry. A generic signature
  box crossed the panel boundary; specifying the signer role isolated the
  appropriate panel but missed the 0.5 overlap threshold against the earlier
  crop. A requested printed label was placed on the other panel. Ordered boxes
  were not evidence of six correct or complete field assignments.
- **Downstream check:** Apple Vision on independently enlarged and white-padded
  proposals did not recover the complete first entry. Reapplying E17 ink
  refinement increased coverage of the earlier comparison crops but often
  expanded into surrounding content, reducing intersection over union. Three
  individually reconciled calls cost $0.000114807 in total. No fallback.
- **Next:** Compare whole-page and panel-local proposals with automatic panel
  detection, reversible coordinates and explicit handling of crossing boxes.
  Do not silently clip them or infer that an empty reading means a blank field.

## E20 — Separate panels before localization

**Exploratory follow-up to E19.** Same separately authorized scan. No
identifying content or reusable input in the checkout. The panel split was
automatic on this image; the choice of a two-panel policy was informed by
prior inspection. It is not general layout discovery.

- **Method:** Detect near-continuous dark borders and a central divider. Send
  metadata-free native-resolution panels separately to Jev 1.16. Compare
  generic and role-informed questions, mapping fractional boxes back to the
  original page. Some question groupings changed between passes. Do not
  attribute all differences solely to cropping. Four calls cost $0.000093387
  total, individually reconciled. No retries or fallback.
- **Localization:** Both signature prompts on the first panel improved from
  below to above IoU 0.5 against the previous comparison crop. The generic
  first-answer proposal moved the other way despite a higher model score.
  Generic and role-informed boxes on the same panel sometimes disagreed
  substantially. The additional fields lack independent box annotations.
- **Recognition:** A disposable, verified RevCity July 2025 installation read
  the proposed handwriting without candidate words or reference text. Local
  E17 refinement helped the first entry on the panel but not its signature.
  On the same reader, both tight whole-page proposals for the first entry
  produced fewer normalized edits than their panel counterparts. None was
  exact. These are paired crop diagnostics, not whole-page transcription
  scores. A plausible location is not a verified reading. Ambiguous signatures are not identity
  labels; retain competing attempts rather than selecting against a known name.
- **Negative control:** The same divider rule accepted a synthetic ruled table
  as two panels and missed broken and off-center dividers. Test competing page
  and panel hypotheses, including tables and crossing text, before adopting
  the split. No change to the packaged engine.

## E21 — Can an automatic crop retain useful word alternatives?

**Exploratory only.** Reused E19/E20 proposals for one ordinary name entry,
not a signature. Compared generic and role-informed boxes from the whole page
and the isolated panel, each before and after E17 refinement. Eight correlated
views of one entry are not eight independent examples. No new cloud calls.

- **Method:** A disposable guarded RevCity probe exported frame scores. A
  [bounded CTC search](../decisions/003-recognition-uncertainty.md) retained
  blank plus 16 nonblank labels per step and at most 512 prefixes. Checked the
  recurrence by exhaustive enumeration on short synthetic sequences. All eight
  greedy readings matched the earlier run. No supplied word list or reference
  during decoding. A synthetic transport check passed but misread its text.
- **Observation:** No greedy reading was exact. The tight generic whole-page
  proposal retained the exact full line well below the first few alternatives.
  Grouping paths by final whitespace-delimited token and summing retained
  scores brought the expected spelling into the first three word alternatives.
  Only one other crop retained that token; no panel variant did. Comparing
  against a reference after the fact is not an automatic selection policy.
- **Limit:** Final tokens are not general surname boundaries. Pruning discards
  substantial mass, and scores are not calibrated. Test split and joined words,
  unseen writers and missing-answer controls before recommending a list size.
  Measure correction time and keep alternatives separate from first-pass text.

## E22 — Bounded RevCity word alternatives in Rust
[Walkthrough, protocol and commands](../../evaluation/ALTERNATIVES.md)
- **Hypothesis / method:** Can an unassisted decoder retain a useful word candidate without changing the greedy line? Reuse E16’s known-error synthetic `cursive_river` pixels, RevCity July 2025 and an independently verified disposable installation. Compare ordinary v1 and opt-in evidence. Keep 16 nonblank symbols plus blank, 512 prefixes and five displayed readings; exclude mismatched word counts from token aggregation.
- **Observation:** Both paths read `The niver`. The expected `river` ranked second at the word and complete-line levels, despite the wrong `n` having a 0.897 peak versus 0.081 for `r`. Two evidence runs agreed. Wrong installation pin withheld all output. One selected development line, no evidence of general recall or faster review.
- **Impact / next:** Preserve the original. Test absent alternatives and ambiguous token boundaries on independent lines. Do not equate peak emissions, retained mass or agreement with correctness.

## E23 — Alternatives on automatically detected lines

- **Method:** Run the packaged draft sequentially on `evaluation.cursive.cursive_page()` with Vision and guarded RevCity July 2025. Compare script routing and comparison with `--revcity-evidence` against ordinary comparison. Validate geometry, padded crop digests, attempts and evidence independently in Python. No reference or dictionary during inference.
- **Observation:** All five lines routed to RevCity in script mode and had evidence in both modes. Removing the new keys reproduced the ordinary comparison report exactly (37,032 vs 4,741 bytes before removal). A wrong pin withheld the entire page. Ordinary Vision controls: synthetic census 9/9 regions, 6/6 exact cells, 0/127 character edits; parish register 7/7 regions, 0/116 edits.
- **Post-hoc inspection:** RevCity read `27 June 2846`. Both `17` and `1846` ranked second as individual words, but `17 June 1846` was absent from the five displayed lines. On another line the beam preferred an extra hyphen over the greedy reading. Keep the original and do not compose marginal alternatives. One familiar synthetic note, not a recall or review-time estimate.
- **Separate private layout diagnostic:** A dense ruled scan remained unsplit in all three modes. Built-in deskew abstained. An exploratory horizontal projection sweep exposed more regular rules but correcting the drift still yielded no regions. No OCR or cloud requests. Test dense row reconstruction separately; alternatives cannot help where no lines are proposed.

## E24 — Is a census rule a boundary or a writing line?

- **Fixed before scoring:** Worker-free local contrast, two independent drift estimates, repeated observed horizontal rules, vertical separators and between-rule proposals. Same [POPP training pages, metrics and reproduction steps](../../evaluation/POPP.md#dense-grid-pilot-e24) as the layout control. No count, template or annotations supplied to the detector. All ten page digests matched the rerun control (0/299, all blocked).
- **Initial failure:** 207 proposals, zero ALTO matches. Separately, a private layout-only diagnostic recovered a short regular run but many implausibly close vertical peaks. No private geometry labels or OCR.
- **Post hoc:** Strengthened local support, changed thresholds and allowed intervening distractor peaks. A public overlay showed writing on rules; added separate overlapping baseline windows. Revised between-rule envelopes matched **1/299**; baseline windows matched **299/299** with eight unmatched proposals, no inversions among 4,321 comparable pairs and one unboxed slot. Both passes proposed 307 bands. A repeat gave identical page counts. No selection rule was tested.
- **Limits:** The private scan produced a longer train with weakening support at the bottom, not a verified record count. Blank graph paper yielded 31 bands. All five native synthetic development pages yielded no dense grid, including the small census. Do not replace ordinary segmentation or treat geometry as populated records. Test footer boundaries, cell alignment and transfer to unseen layouts before recognition.

## E25 — Reading a diagram is not tracing its connections

- **Private exploratory diagnostic, not reproducible from the checkout.** Two authorized pages, no reference transcription. Test full-page local layout and recognition, and ask a cloud vision-language model for handwritten lines, printed roles and downward links. Only manually isolated chart pixels were sent, not adjacent forms. The prompt described the shapes and requested row order and one-based links, without supplying readings or target counts. Do not compare this assisted input directly with full-page results.
- **Failures:** All three draft preparation modes hit the attempt limit on both pages. Standalone full-frame Vision reported truncation. Local small-model outputs included extraneous and repetitive text. Cloud Qwen3-VL 235B proposed a reading for every visually populated node but reordered nodes, flattened lines on one page and reported no uncertainty. Interpreting indices in returned order, only 4/12 downward links agreed with visual inspection, including two self-links among the errors. No cross-page link was scored.
- **Post hoc:** Color differences, morphological opening and connected components on full pages localized the populated shapes but also picked up empty decorative areas. Vision on those crops agreed with most proposed readings, not all. The small model often failed to produce usable output even on individual crops, including spurious text in empty areas. A local color trace lost faint connectors; relaxing the threshold and widening the search recovered some support but did not establish continuous paths.
- **Subsequent review:** The document owner confirmed all 14 name readings in the combined, visually reviewed draft. This is not a score for any single engine, exact line breaks or the proposed connections. Adjacent forms require a separate field pass: retain section qualifiers, repeated values under distinct labels, blank fields and obscured fields independently. Manual inspection is not an automatic extraction result.
- **Implication:** Keep region identity, literal reading, printed role and connector evidence separate. Check self-links and ambiguous destinations; retain blanks and unresolved spans. No verified identities, general accuracy estimate or production change. Next test synthetic diagrams with reordered nodes, missing edges and empty shapes.

## E26 — Color and structure overlays

- **Method:** [Six synthetic development fixtures, protocol and commands](../../evaluation/STRUCTURE.md). Keep the input RGB and ordinary grayscale together, find color components, tonal texture and repeated ruling, then apply the existing slant diagnostic to residual text bands. Compare the same mixed page with and without color. Separate private visual check on both E25 pages: complete local rasters, no supplied boxes, counts, names, OCR or cloud requests. The color idea came from E25; these are not new held-out pages.
- **First pass:** The four synthetic fills were found in color and none in grayscale. Tinted paper became a single shape, noise was marked as both texture and ruling, and a connector was marked as text. The two private pages produced 18 shape and six ruled proposals, including empty areas and overlapping fragments.
- **Post hoc:** Tightened fill density and excluded near-page-sized shapes. Small tinted paper still failed until the extent test included padding. Required comparable background on both sides of rules, relaxed gap and overlap grouping and split residual bands at wide gutters with an ink-density floor. Added badge collision checks after noticing annotations could cover other regions.
- **Recheck:** Color workshop: four shapes (one deliberately empty), one ruled block, one texture patch and two print-like bands. Grayscale: zero shapes. Blank and tinted controls: no regions. Empty ruling: one block. Five synthetic cursive lines: three cursive hints, two unknown. No dense block on the small synthetic census despite visible ruling. On the private pages, visual inspection found proposals at all 14 populated shapes, plus three extras and one ruled block per page. Grayscale lost all shape proposals. Some writing crossed a boundary; printed italics received cursive hints. No formal box labels, photo evaluation, style accuracy or connector reconstruction. Retain original pixels and test nested content separately.

## E27 — Tracing without reading labels

- **Initial design:** Keep E26 shape IDs, estimate interior marks separately and trace grayscale strokes between adjacent levels without using names, expected counts or expected links. [Protocol, scoring and reproduction](../../evaluation/STRUCTURE.md#trace-adjacent-diagram-levels). Five synthetic diagrams initially; separate visual comparison on the two familiar E25 pages. Local only. The 12 within-page reference pairs come from visual inspection, not an independent annotated test set.
- **Initial observations:** All five expected synthetic links proposed plus a false link from a line passing beside a destination. On the private diagnostic, 10/12 matched. The first comparison used corridor endpoints, not evidence of contact at the boundary.
- **Post hoc:** Projecting path ends removed the synthetic near-miss and gave 11/12 private matches. Two flank distances recovered the remaining converging stroke. A new detached dash then falsely linked two aligned shapes. Checking fixed neighborhoods near borders rejected the dash but retained only 9/12 private links; following the local stroke under a strict continuation rule retained 8/12. Keep weaker traces as explicitly partial, not equally supported. The thresholds were adjusted on these pages.
- **Final:** Six synthetic pages: 22/22 centers matched, five supported pairs, no extra pairs, seven unresolved upper nodes. Alignment alone, long break, detached dash and ambiguous crossing yielded no links. On the earlier workshop page only one of three drawn connectors was proposed: the steeply diagonal links were missed. Separately, all 14 populated shapes had detected central marks and three other proposals had none. Eight supported and four partial pairs agreed with the 12 visually followed links, with no extras. Three other upper nodes remained unresolved. No cross-page matching, semantic relationships, OCR or general accuracy claim.

## E28 — Ruled form fields

- **Design:** Test color separation of labels and entries in E26 ruled panels, retaining unmatched material and suspected masks. Compare inline and next-row links, a heading, missing entry and solid block against a synthetic inventory sheet. Also use a same-ink register with blue graphics and an unruled negative. Separately inspect the same two authorized full pages as E25; no manual panel selection, template, expected text or answer count in detection. Local Vision only, no paid calls. [Protocol, fixtures and reproduction](../../evaluation/STRUCTURE.md#ruled-form-fields).
- **First pass:** Six intended inventory links but missed the black mask; three false links to graphics on the register. On the familiar private pages 38 and 16 proposals, including fragmented handwriting and a false rule through a label. Post hoc: filter peaks by spacing, join fragments, cap inline separation and probe for headings. A relaxed bright-block check flagged unrelated paper and missed one suspected mask. Revised to check a larger uniform white interior and a shallower dark strip. These are development adjustments, not held-out results.
- **Final synthetic:** Five inline pairs and one below, all six target centers contained. Vision reproduced the six values and nine labels/headings exactly; no value reading for the unfilled label, heading or mask. The same-ink register missed all three pairs and retained three graphics as unmatched entry proposals, all with empty readings. Unruled: no proposals. Repeated synthetic Vision run reproduced the readings. These are typeset examples, not handwriting accuracy.
- **Private diagnostic:** 23 and 14 proposals. Both panel headings read correctly, both suspected masks flagged without value attempts, one temporal qualifier linked to three measures. Of 25 proposed answer crops (including one unpaired fragment), 20 returned nonempty strings and five empty. Nonempty is **not** correct: observed substitutions, mixed scripts, missing punctuation, fragmented writing and a false pair. An unmatched label cannot distinguish an empty field from a missed value. No verified denominator for all fields or general sensitivity recall. Retain source context and uncertainty, not inferred facts.

## E29 — Independent text and mixed page evidence

- **Initial design:** One RGB decode, separate full-width Vision bands and structured targets. Reuse E26–E28; compare selected line-shaped entries and cursive residuals independently with guarded RevCity on fixed synthetic frames. No engine selection by score. [Protocol, scoring, fixtures and reproduction](../../evaluation/MIXED.md). Three synthetic development pages; separate local Vision diagnostic on the same two authorized pages, with prior readings used only for review. No cloud calls.
- **Failures and changes:** The first structure pass merged a dark block into a label on a taller band. Require a shared dark vertical span rather than crossing a fixed center strip. The first comparison validator expected calibration inside alternatives instead of on the standalone envelope and aborted. Adapted the validation view only. Coarse bands produced 44/142 normalized edits on the mixed page: Vision read across rows in column order. Post-hoc subdivision at quiet horizontal gaps reduced that to 1/142, but introduced a wrong name that was previously correct in the independent text. Prose and continuous cursive controls stayed at 0/173 and 0/71. These are not held-out pages.
- **Structured synthetic:** Four observed links including the one to an unmarked fill. Vision whole-node matches 4/5, one extra; named directed links 2/3, one extra; eligible label/value pairs 3/3. No fields or links on either control. Six comparison frames returned alternatives. All three typeset entries were wrong with RevCity and correct with Vision. Two of three cursive comparisons disagreed literally (punctuation and capitalization); the other agreed. A correct capitalized line appeared second in the beam. The wrong runtime pin and a frame from the original probe in mixed mode produced no report. Correct style, context and lexical agreement remain separate questions.
- **Private development diagnostic:** The 12 visually followed paths remained present (eight supported, four partial); this is not verification of named relationships. Whole-node OCR included printed captions. After seeing this, added a second color-based body proposal; 8/14 exact owner-reviewed names after case and whitespace normalization, 10/14 only if even missing word boundaries are ignored. Whole-node strings contained eight full names. Their post-hoc union with body readings covered nine, not an automatic draft. A separate contrast and enlargement trial recovered some names but broke others; not retained. Twenty of 25 proposed answer crops returned strings, five did not, and two suspected masks were excluded. Spelling errors and fragmentation remain. All ten coarse page bands had readings; of 23 revised bands, 18 returned text, four were empty and one failed. No complete private text reference, no private RevCity run, no general accuracy or speed claim. The name and complete transcription targets remain unmet.

## E30 — Local page bundles

- **Before running:** [Packaged protocol and reproduction](../../consumer/TRANSCRIBE.md#development-checks). Use the five native synthetic print pages and three E29 development pages without reference crops. One local grant, independent Vision bands first, at most 32 total attempts, optional guarded RevCity evidence. Inspect coverage, reading order, mixed associations and literal disagreements. No assisted corrections, private pages or paid calls.
- **Initial failure and revision:** On the small census the broad bands interleaved two names before their dates and added an accent despite correct tight cell readings. Post-hoc, cut the independent transcription at detected table rules or a full-page gutter. The census now has all three name/date rows in order, plus an unread trailing band. Across eight Vision runs, 44/53 final bands returned text and nine returned none (including whitespace and graphical regions). Keep explicit omission markers. Nonempty is not accurate: the ordinary letter still substitutes a digit for a pronoun. Workshop: four paths, three exact paired answers and one withheld mask; one of five populated names still read as “less” rather than “Tess”.
- **Comparison:** On the first packaged routing pass, the cursive page and workshop automatically scheduled five line and three entry comparisons. All eight returned alternatives, five disagreed literally (two lines and all three entries). The workers agreed on a line missing its final period even though the broad reading retained it. RevCity gave three wrong typeset answers. A wrong pin withheld the page. No winner selected.
- **Limits:** Synthetic worker checks cover a 38-row grid surviving the attempt cap and failed bands alongside successful siblings. Geometry controls cover repeated outlines and shared-border negatives. Neither is historical OCR validation. No measured reviewer time, independent unseen accuracy or evidence of deployment readiness.

## E31 — Dense transcription bands and broad colored frames

- **Initial method:** Run the E30 packaged command on 11 previously authorized local development pages, with Vision and a verified RevCity installation available. No manual crops, reference text, cloud processing or assisted corrections. Compare the same source rasters, workers and budgets. Count nonempty bands, truncations, separate row attempts, node coverage and disagreements, not accuracy. The reference collection is private; [synthetic reproduction](../../consumer/TRANSCRIBE.md#development-checks) covers mechanisms only.
- **Initial failures:** All 11 pages produced bundles, but only 32/58 bands returned readings. On four dense pages 14/17 bands hit the observation cap, even though 71/111 separate writing-window attempts returned strings. The narrow ridge detector missed all 15 visually populated boxes on one outlined diagram. In the full run only 15/266 attempts used RevCity. Seven returned alternatives and five had literal disagreements with another nonempty reading. An enabled worker is not evidence that the router used it well.
- **Post-hoc changes:** Divide dense pages into rule-aligned groups with separate header and footer, linking overlapping context to writing windows. Keep the original observation and 32-attempt limits. On the four development pages 83/96 bands gave text and one truncated, but only 24/32 separate row attempts returned strings. More broad coverage costs tight evidence. Neither a returned string nor a rule is a transcribed cell. On the diagram, repeated enclosed paper with a single outside sampling distance localized 11/15 interiors in a geometry diagnostic. Looking for exterior paper at several distances recovered 15/15. All returned readings. One questionable path prompted withholding traces on levels involving interior-only crops; the actual frame boundary is unknown. A diagnostic configured with a symlinked runtime path was refused and produced no page; the physical installation and unchanged independently recorded pin were used for validation.
- **Controls and limits:** [Packaged tests](../../evaluation/test_transcribe.py) use invented rounded frames and a 38-row table with a synthetic reader. Check full-band tiling, context, row budget, interior routing and unresolved links. [Geometry tests](../../tools/inkroute/src/structure/outlines.rs) include shared walls and close separate frames. These are development cases. No independent ground truth for the private readings, no validated diagram relationships, no unseen timing or error-rate claim.

## E32 — More coverage under one page grant

- **Before running:** Reuse the authorized E31 rasters for the seven pages with skipped items, same local readers, no new crops or reference text. Fix the schedule before recognition: up to three batches of 32 attempts, at most 16 comparisons, one deadline and no retries. Compare source hashes, item geometry, previous attempts and independent plain text. Count newly attempted regions separately from nonempty results. [Policy and reproduction](../../consumer/TRANSCRIBE.md#development-checks); [synthetic packaged tests](../../evaluation/test_transcribe.py) include 38 and 90 rows, complete coverage and visible overflow.
- **Overall:** All seven pages completed. Of 219 previously limited regions, 124 returned a candidate, seven returned competing nonempty readings that disagreed, and 88 returned no text. No regions on these pages remained limited. The extra 226 attempts did not change any existing attempt or plain-text draft. This measures additional evidence, not correctness. More regions take longer; other inputs can still exhaust the budget or deadline.
- **Dense pages:** All 164 previously limited writing windows on four pages were attempted. Of these, 103 returned text and 61 returned none. Including the 32 original attempts, that is 196/196 attempted, not 196 correct rows. Broader transcription and all prior readings stayed unchanged. No validated cell accuracy, unseen evaluation or evidence that the extra review work saves time.

## E33 — Visual recovery after empty readings

- **Method:** After E32, keep the primary schedule unchanged. Only consider regions whose attempts all reported no text. Try a single contrast-adjusted, rule-suppressed, refitted 2× Vision crop inside the same region, localized items first, using at most 24 spare slots. No target spelling, manual placement, engine ranking, cloud inference or replacement in plain text. [Policy](../../consumer/TRANSCRIBE.md#when-recognition-returns-no-text), [synthetic controls and reproduction](../../consumer/TRANSCRIBE.md#visual-recovery-controls), [packaged tests](../../evaluation/test_transcribe.py).
- **Synthetic lines:** Across 16 size/contrast settings of the same line, 6 primary bands were exact, 9 wrong and 1 empty. The enhanced crop of the empty band was exact. The 9 wrong nonempty readings remained wrong, including a changed year. Five bands on four negative pages had no primary text; two received extra attempts and neither produced text. No general accuracy estimate from one recovered string.
- **Post-hoc grid control:** After seeing that most additional proposals were writing windows, test three invented wide grids at different type sizes. All 48 windows were present. Of 36 populated windows, 32 primary readings were exact, three were wrong and one was empty. The one enhanced reading matched exactly, but the three incorrect readings remained. All 12 empty windows stayed empty without extra dispatch. These are typeset rows, not historical handwriting.
- **Familiar development pages:** Inventory the 11 local E31/E32 reports, rerun the nine pages with all-empty regions on identical rasters with Vision and verified RevCity available. Of 166 such regions, skip 12 for insufficient usable ink or crop limits, 8 for exhausted slots and 2 for protected context. Of 144 extra Vision attempts, 81 remained empty and 63 returned proposals: 51/67 writing windows, 10/56 text regions, 2/15 bands and 0/6 labels. The final nine runs took about 304 seconds in total, including primary recognition, with other validation work concurrent. No changes to original attempts or independent text. None of the new strings met the strict overlapping-context match rule. A window may include another row; a string can be noise. None of these 63 has an independent correctness score. The inventory excludes failed, partially read and undetected regions. It is not a count of all missing words.
- **Not promoted:** A temporary local Qwen3-VL 2B comparison used an invented line and a simulated empty primary reader, not private material. Initial parsing rejected CLI framing whitespace. After allowing surrounding blank lines, the model returned garbled text on the enhanced tight crop despite a readable enlarged whole-image diagnostic. Different framing and processing confound the comparison. No model integration in this policy. The post-hoc addition of context links and original pixel previews is for inspection only, not contextual inference. No evidence yet for reviewer time savings or residual error reduction.

## E34 — Handwriting second opinions

- **Exploration:** Test the [pinned quantized TrOCR small handwritten model](../../adapters/trocr/README.md) on the four synthetic pen variants and one continuous cursive rendering of the same five lines. Diagnostic reference cuts only: with 12 pixels of white padding the four pen variants gave 33 raw character edits versus 45 without, while continuous cursive gave 6 either way. The padded date was exact on each pen variant, the name wrong on all four. Direct model calls returned invented text on **all four** negative inputs (white, rule, X, empty rectangle). Do not use it to establish text presence or as an empty-crop fallback.
- **Post-hoc policy fixed before page runs:** [Only disputed nonempty cursive lines](../../consumer/TRANSCRIBE.md#handwriting-second-opinions), original padded frames, no spellings or neighbors sent to the reader, at most four per page. Compare packaged `transcribe` on identical complete pages: Vision, Vision with TrOCR, then Vision with verified RevCity and TrOCR. [Reproduction and metrics](../../adapters/trocr/README.md#checks). No private inputs, cloud calls, automatic corrections or selection of a winning reader.
- **Five repeated-note pages:** 25 localized lines, 11 exact primary readings, unchanged Vision attempts and plain text. With Vision alone as primary, broader wording conflicts triggered nine comparisons. On these lines Vision vs TrOCR gave 28 vs 21 literal character edits / 127 and 13 vs 7 alphanumeric word edits / 30. Eight wrong Vision words had correct alternatives; **two correct names gained incorrect alternatives**. Two additional complete word sequences, but no new verbatim lines. Identical wrong broad and narrow readings can escape the trigger.
- **With RevCity:** Primary disagreements triggered 17 comparisons, four more were skipped at the per-page comparison cap. On the selected lines Vision vs TrOCR gave 47 vs 33 literal character edits / 244, 22 vs 9 word edits / 59. Thirteen wrong Vision words gained correct alternatives, none the reverse on this subset. Three additional word sequences, no additional verbatim lines. A correct date gained stray punctuation. The five pages took about 293 seconds including all primary work under variable load. These are different subsets, not a head-to-head comparison of routing strategies.
- **Five other synthetic controls:** No TrOCR dispatches on band mismatches alone. With both primary readers, seven additional comparisons (one certificate, four letter, two register; zero grid or degraded print). Four matched Vision literally. In the other three TrOCR added a space before the period, including one where it correctly offered `I` instead of `1`. Across all ten pages the original Vision attempts and independent plain text were unchanged.
- **Post-hoc checks:** For nine of those 13 positions, the correct token was absent anywhere in the same line's Vision and RevCity greedy readings and displayed RevCity line and word alternatives (case-sensitive ASCII alphanumeric tokens). These nine occurrences were only three distinct words on repeated text. Added positional comparisons with shared prefix and suffix highlighting, not probability estimates. Four synthetic negative pages with a simulated nonempty reader caused zero specialist dispatches; a bad runtime pin withheld the bundle. These development examples do not show general handwriting accuracy or a reviewer-time benefit.

## E35 — Writing on tinted paper

- **Before running:** [Bentham validation previews, credits, protocol and reproduction](../../evaluation/BENTHAM.md). First three pages in file order, no supplied geometry or transcript. Then separately test all three local readers on the first four annotated line polygons per page. No engine ranking, tuning on the follow-up pages, private material or cloud processing.
- **#88 baseline:** Each sheet was treated as one large diagram node with peripheral fragments. Nine text proposals matched 0/74 annotated lines at IoU ≥ 0.5. Neither handwriting reader ran. Broad Vision text: 1,421/2,851 normalized character edits and 440/495 word edits. On the 12 assisted crops, Vision, RevCity and TrOCR respectively gave 209, 316 and 185 character edits / 472, and 69, 85 and 49 word edits / 87. One Vision abstention. No verbatim line from any reader. The initial diagnostic loader requested the wrong nested column path and stopped before inference; corrected it to the Parquet list path.
- **Post-hoc change:** Look for repeated peaks of interrupted dark strokes inside one page-sized node. Keep all existing evidence. An early geometry probe matched 61 lines; correcting the left edge of the first stroke run changed the result. A synthetic distractor exposed a horizontal rule bridging unrelated marks; exclude solid rows from the horizontal extent as well as peak detection. Rechecked final frame digests separately. [Synthetic tests](../../evaluation/test_transcribe.py) cover automatic scheduling without historical images in CI.
- **Development results:** 64 additional windows, 60/74 references matched across 73 proposals, 13 unmatched proposals. All 64 new Vision attempts returned text, but on matched lines 928/2,672 character and 364/468 word edits, **zero exact lines**. Only four received RevCity and TrOCR comparisons. On those four, Vision / RevCity / TrOCR had 19 / 21 / 18 word edits out of 28 and 37 / 54 / 57 character edits out of 150. Diagnostic crop performance did not transfer cleanly. Total page execution went from about 9 to 88 seconds on these three pages under variable load.
- **Follow-up:** The next three pages produced apparent form fields, so none triggered the new route. Both runs matched only 9/76 lines from 23 proposals. Broad drafts had 1,306/3,010 character edits and 374/550 word edits. Across all six pages the independent drafts and original Vision attempts were unchanged. One existing RevCity attempt on the sixth page returned text before and `Failed` on the rerun with the same frame and runtime digests. The cause is undetermined. No retry. The final rule exclusion was checked using a synthetic worker on the same six inputs: all proposal boxes and primary Vision frame digests matched the measured run. No claim of improved general transcription accuracy.
- **Review risk:** Post-hoc, count distinct alphanumeric tokens of length ≥4 per matched line, excluding words already in broad text or earlier readers of that line (Vision, RevCity, TrOCR order). Only 16 new tokens occurred in the corresponding reference line; 220 were absent from the entire page reference. This is a vocabulary check, not alignment or proof of invention. Line evidence may increase review burden. It is never spliced into the independent draft.

## E36 — Historical English line comparisons

- **Before inference:** Compare the [American Philosophical Society's historical TrOCR](../../adapters/trocr/APS.md) on the same [Bentham validation crops](../../evaluation/BENTHAM.md#historical-english-reader-e36) as E35. Separate 12 assisted polygons, 64 development writing windows and 23 follow-up text proposals. No reference hints, private inputs or cloud inference. The model card names Revolutionary City, not Bentham, for fine-tuning. This does not establish an independent training split. These six pages were already familiar.
- **Reader only:** All automatic grayscale frames matched E35 primary hashes. Assisted: 66/472 normalized character and 27/87 word edits (small TrOCR 185 and 49; Vision 209 and 69), still zero verbatim lines. On 60 matched development windows, Vision → APS: 928 → 199 character edits / 2,672, 364 → 88 word edits / 468. Seven APS lines verbatim, 12 exact after normalization, versus zero Vision. On nine matched follow-up lines: 61 → 17 / 410 character edits, 33 → 6 / 79 word edits; none exact. Fewer character edits on all 69 matched lines does not mean every word improved. Post-hoc per-line normalized word multiset comparison: 310 reference word occurrences present only in APS, 13 only in Vision, 93 APS occurrences beyond both reference and Vision multiplicities. This ignores order and cannot identify individual inventions. Generation took about 73.5 seconds over all 103 frames in one warm CPU process, excluding setup and image preparation.
- **Failure and decision:** The model supplied spurious text on all four direct controls, including a date on white paper. Do not dispatch on empty regions or use to establish that text exists. Post-hoc, add optional `historical-lines-v1` comparisons to [the page command](../../consumer/TRANSCRIBE.md#historical-english-comparisons), not to the independent plain text. Preserve original readings and shared budgets. The packaged experiment uses Vision plus APS only. A wrong pin withheld the entire bundle. The first local acceptance run started before the package existed (70 missing-executable failures); all 90 tests passed against the completed build.

- **Packaged, familiar pages:** The four negative pages triggered zero APS dispatches. All six historical pages preserved E35's primary Vision frames, readings and independent drafts. Of 36 development comparisons, 33 matched annotated lines: Vision → APS 520 → 115 / 1,437 character and 200 → 50 / 255 word edits. Of 13 follow-up comparisons, eight matched: 57 → 16 / 402 character and 32 → 6 / 78 word edits. All 49 APS outputs equaled their offline probe readings. Across the 41 matched attempts, only one verbatim APS line (four normalized exact). Eight unmatched comparisons remain unscored, not successes. Using E35's post-hoc vocabulary check against bands and localized Vision, 103 new distinct tokens per-line summed across matched attempts were in the corresponding reference and 31 absent from the whole page reference. This is not a correction-time study.
- **Next three pages in order, unchanged package:** The failure is now primarily getting lines to the reader. The mixed route produced 33 apparent labels and 24 text windows, matching just 1/27, 0/23 and 1/23 reference lines. **None of five APS dispatches matched a reference line.** No estimate of reader accuracy from these pages. Independent bands gave 1,093/3,233 character and 378/592 word edits. Across all nine pages, elapsed time was about 20–35 seconds per page under variable load. Improve manuscript versus form localization before expanding the comparison budget or inferring missing text. No generalization or reviewer-time claim.

## E37 — Manuscript columns mistaken for forms

- **Before running:** [Bentham protocol and credits](../../evaluation/BENTHAM.md#manuscripts-mistaken-for-forms). Reconsider apparent forms on validation previews 4–9, now development material. Reserve the next three in file order for one unchanged follow-up. Compare #90 with `local-page-v8` using Vision and separately pinned APS, no private pages, cloud inference, reference prompts or geometry in the page command. Preserve fields, primary targets and independent drafts. Compare maximum-cardinality IoU ≥ 0.5 matches for all `text` and `writing` hypotheses before scoring the actual comparison subset.
- **Development probes:** Projecting the previous tinted-paper method across the whole sheet alongside existing text gave 91/149 matches versus 11/149 before. Relaxing local peak prominence alone did not help. Post-hoc, restore the 1.5× prominence test, lower minimum strip density from 1/20 to 1/32 and keep about 80% of the estimated pitch around the peak. Require a column of broad windows, reject repeated long continuous rules, limit to mixed forms with at least four label-only fields and at most narrow inline values, and suppress near-duplicates. This is an additional crop hypothesis, not a determination that a form is absent.
- **Controls:** On invented repeated strokes at three spacings, one layout already used ordinary lines, two produced 13 new windows each. Adding solid rules prevented the new route at all three spacings, as did the three existing form fixtures. A separate alternating-column test rejects staggered blocks. These do not exclude false positives on dashed rules, repeated printed labels or damaged forms.
- **Development, packaged:** 47 → 160 proposals; 11 → 114 of 149 references matched, none of the previously matched references lost. Unmatched proposals rose from 36 to 46. Of 113 new windows, 109 matched and 111 had Vision text. On 109 matches Vision made 600/1,068 word edits. Of 54 new APS attempts, 53 matched: Vision → APS 718 → 332 / 2,700 normalized character edits and 281 → 80 / 480 word edits, one → five verbatim lines. APS made fewer character edits on 45 lines, more on three. Per-line word multisets as in E36: 211 reference occurrences only in APS, 14 only in Vision, 59 extra APS occurrences. Do not silently replace readings.

- **First follow-up:** 3 → 36 of 84 references matched (2 → 20/27, 0 → 0/29, 1 → 16/28), 39 → 79 proposals. On 35 matched new windows Vision made 176/349 word edits. Of 16 additional APS attempts, 14 matched: Vision → APS 235 → 114 / 687 character edits, 82 → 28 / 118 word edits, zero → two verbatim lines. APS was worse on one line by character edits. Processing all three pages went from about 71 to 92 seconds under variable load. No lost reference matches. More than half the references still lacked a matching line window.
- **Post-hoc change:** Row 11 had only short text fragments, no apparent fields or nodes. A diagnostic application of the new column detector found 22/29 matches. Admit this separate case only on mixed layouts with no grid, fields, nodes or print gutter, at least four fragments and none as broad as a third of the page. A short synthetic example already took the ordinary line route; a 36-line page with dark starts and faint continuations retained 36 fragments and added 36 broad windows. This gate is not general faint-ink detection.

- **Retest, not fresh:** The packaged extension matched 22/29 on row 11, with 22 added primary Vision readings. Eight received an APS comparison. Vision → APS 47 → 5 / 77 word edits on those eight, with just one verbatim APS line. This does not change the initial follow-up result.
- **Second follow-up:** Next three pages in order. 12 → 50 of 71 references matched (1 → 18/23, 11 → 11/20, 0 → 21/28), 34 → 73 proposals, no lost reference matches. Two triggered the form route; the ordinary line page was unchanged. None independently exercised the fragment extension. Of 39 added windows, 38 matched; Vision made 218/360 word edits there. Of 24 new APS comparisons, 23 matched: Vision → APS 269 → 84 / 1,153 character edits and 139 → 30 / 213 word edits, zero → four verbatim lines. Three had worse character edit counts with APS. Processing time rose from about 38 to 90 seconds total. The original form reports, primary items (excluding recovery) and independent drafts were unchanged on all 12 pages. These are line comparisons in one collection, not improved plain text, general accuracy or measured time saved.

- **Additional negative test, after both follow-ups:** Replacing the solid rules on the three stroke pages with repeated dashes incorrectly added 13 windows on each. Added a guard for repeated isolated, regularly spaced horizontal dashes. All three dashed controls and their solid counterparts then produced no new windows. Replayed all 12 public pages through the final package with a stub worker: item roles, bounds, paper metadata and primary frame hashes matched the measured runs; no new reader inference was used to retune the guard. Irregular or damaged rules remain a risk. Across the combined development and follow-up runs (including the post-hoc row 11), 109 of 214 added windows were skipped for a second opinion at the existing comparison cap. That is not 109 known errors. Post-hoc, 104 of those 109 matched a reference envelope. Of actual APS comparisons, 98/102 on supplemental `writing` items matched a line, versus 6/34 on earlier `text` items. This suggests testing comparison order within the same budget; an unmatched fragment may still be useful and geometry does not establish that APS will improve a reading. Reprovisioning the same pinned assets and wheels for this study changed the installation digest relative to E36. Comparing the 96 existing recovery attempts without that field, the readings, statuses and remaining attempt data were unchanged.

## E38 — Spending historical comparisons on larger crops

- **Before running:** [Protocol, attribution and paired scorer](../../evaluation/BENTHAM.md#historical-comparison-priority-e38). Compare #91 item order with a stable `writing`-first APS queue (`historical-lines-v2` pilot). Keep primary plans, visual and small-reader priority, eligibility and all budgets unchanged. Use Vision and APS only, whole public pages without geometry or transcript hints. Rows 4–12 were selected development cases with competing text and writing windows from E37. Reuse their baseline bundles; provision the same locked assets and wheels again (different installation digest). Run both packages on rows 16–18 in file order with one installation. Count dispatches matched to annotated lines, displaced and gained readings separately, never selecting a winner.
- **Pilot:** Development matched comparisons 77 → 105 of 108. All 30 gained attempts matched; only two displaced attempts matched. APS supplied 310 → 447 reference word occurrences missing from Vision, but extra occurrences beyond both Vision and reference also grew from 89 to 110. Unmatched fragments are unscored, not necessarily useless. On the first follow-up, 27/29 matched either way. All four displaced attempts matched. They supplied 17 additional reference occurrences versus nine gained; overall 80 → 72. Verbatim APS lines nevertheless rose from six to seven. No change to the other 25 readings. Do not globally demote earlier text.
- **Post-hoc revision:** Inspection showed that some displaced text boxes were independent of any eligible writing window. In `historical-lines-v3`, advance a larger eligible writing window only at a contained text crop's turn. Defer the smaller crop only if the window got a slot. Record the covering item and link to it in review. Preserve all other primary readings and count one dispatch for shared windows. Recheck the same pages and reserve the next three for a second follow-up. No new model, paid calls or private inputs.

- **Revised development results:** 77 → 97 matched comparisons of 108. Of 24 displaced attempts, two matched, supplying four additional word occurrences and three extra occurrences. Of 24 gained attempts, 22 matched: Vision → APS 103 → 22 word edits / 235, 86 additional occurrences, five reference occurrences present only in Vision, 17 extra occurrences. Across all matched comparisons, 310 → 392 additional occurrences but also 89 → 103 extra occurrences. Verbatim APS lines rose only from eight to nine. All 84 retained readings were unchanged. These are selected pages; unmatched fragments cannot be credited or dismissed using whole-line references.
- **Revisit and second follow-up:** On the familiar rows 16–18, the revision changed only two assignments rather than four. It still lost one geometric match (27 → 26 of 29) and supplied 75 rather than 80 additional word occurrences. On rows 19–21 the comparison policy made no difference. Only 19/85 reference lines were localized. The first two pages triggered no APS attempts at all; all 12 comparisons on the third were retained, matched and unchanged. No evidence for or against prioritization on those three pages. After observing no changes, extend once to rows 22–24 without adjusting the policy or selecting by layout.

- **Extension:** 48/79 references localized. One page triggered no APS attempts, two used 12 each. Both policies matched 19/24 comparisons and returned identical readings; no displacement. No demonstrated benefit on the six pages first inspected after the revision. The development gains justify testing this as an experimental scheduling preference, not generalizing a recognition improvement. Investigate why some pages get no suitable crops before increasing budgets.
- **Checks:** Across all 18 pages #91 and the revision used 173 APS attempts each, with identical page-by-page counts, primary items, visual recovery attempts and independent drafts. The first 15 revised runs preceded the review link and deferred-item metadata. Repeated row 9 with the final package: three linked fragments, identical batch, attempts and items after dropping that metadata. The extension used the final package. Timings varied with concurrent local builds; no speed or reviewer-time claim. Synthetic controls cover partial/equal rectangles, shared windows, masks, sensitivity, prior comparisons, pinning of frame bytes, pixel and attempt exhaustion. The pilot scorer initially needed a temporary dashboard variable-name fix before rendering the revised results; no recognition inputs changed.

## Exploratory notes — not reproducible benchmarks

These separately authorized diagnostics used non-public material. The examples,
raw outputs and identifiers are intentionally excluded. Do not pool these
observations with the numbered development results.

- **Whole pages vs panels:** Dense tables, dark borders and dividers defeated
  automatic layout. Splitting panels or enlarging pixels sometimes recovered
  more words, but the direction varied by reader. Valid structured responses
  still disagreed on names and row associations. Shared word counts ignored
  additions. Test paired page and crop conditions with ordered references.
- **Blind names and signatures:** Isolating the ink, increasing scale, sharpening
  or adding blank form context did not reliably resolve spelling across local
  and cloud Qwen variants. Context was not a substitute for pen evidence.
  Evaluate supplied-name verification separately, with absent-answer controls.
- **Line preparation:** A guarded RevCity comparison varied padding, trimming,
  straightening and rule removal. Even a one-pixel shear changed a reading;
  removing rules sometimes made it worse. Freeze transforms before scoring.
- **Decoder:** A [CTC probe](../decisions/003-recognition-uncertainty.md)
  recovered a reference spelling below the top choice, not on every line.
  Measure recall at a practical list size rather than showing a reviewer an
  entire beam. Do not grade ambiguous signatures as known identities.
