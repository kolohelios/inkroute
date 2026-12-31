# From an authorized page to a transcription draft

**Product objective · [#33](https://github.com/kolohelios/inkroute/issues/33)**

A researcher opens a handwritten census, a typed birth certificate or a
handwritten letter and chooses **Draft transcription**. The same operation
returns a draft they can inspect alongside the original. They can follow an
uncertain reading back to the page, compare alternatives, repair an omission
or correct the text. They need not identify the script, draw boxes or pick a
model before starting.

## One boundary for every page type

- **The application** preserves and renders the original, verifies its revision
  and obtains explicit, revocable permission for this page and processing scope.
  It supplies bounded image pixels, not collection access. The installation
  determines which local workers are trusted and permitted, not the document.
- **Inkroute** derives the structure and recognition work, executes it locally
  and returns a structured draft. It owns the adapters, worker confinement,
  provenance and recognition evaluation. The planner is one internal step;
  its [v1 CLI](tools/inkroute/SPEC.md#implemented-inkroute-plan) remains usable
  independently. A plan never grants permission.
- **The application** verifies the source, generation and permission again
  before showing results. It owns the review UI, corrections, explicit approval,
  version history and saving. For Kinledger this includes sources, citations,
  evidence and conclusions. None belong in the recognition contract.

A page grant must explicitly cover analysis and the permitted derived crops.
Never expand a selection-only grant into page processing. Invalidation stops
new dispatch, requests cancellation and discards the stale draft. The current
[reviewed-region permit](consumer/README.md#experimental-reviewed-page-host)
is not page-level consent. [Personal experimentation and supported private
deployment](consumer/PRIVATE-OCR-READINESS.md) are separate decisions.

## What Inkroute must derive

| Stage | Result the reviewer can inspect |
| --- | --- |
| Page analysis | Orientation, text blocks, columns and table boundaries, with a transform back to original page coordinates. |
| Classification | Print, handwriting, mixed, non-text or uncertain regions. A mixed block may need further subdivision. |
| Segmentation | Paragraphs, lines, table rows and cells with parent relationships and proposed reading order. |
| Engine selection | A policy chooses among permitted, available adapters for each region. Record the reason for comparison or abstention. |
| Recognition | Bounded attempts on derived crops. Preserve independent verbatim readings, including disagreements, and explicit failure states. |
| Reconstruction | Ordered paragraphs for a letter, labels beside values for a certificate, rows and cells for a census. Preserve gaps and ambiguous order rather than silently flattening or filling them. |
| Review preparation | Each draft span or unresolved slot links to its region, geometry, crop transform, attempt, engine/model and policy provenance where applicable. Flag weak coverage, disagreements and failures without treating different engines' scores as comparable. |

A draft is a proposal, never an accepted transcription. A reviewer can add,
split, merge, reorder or exclude regions and request a new reading within a
fresh grant. Distinguish those overrides from automatic findings. Preserve
prior candidates for comparison in the caller, not an Inkroute database.

### Signatures and marks

Separate **what is visible** from **what the region might be for**. A printed
signature line can be empty. A cross may be a mark, a cancellation or a letter.
A flourish may be intentionally unreadable. A proposed signature region should
retain its source location and visible marks even when no name can be read.
Offer a literal reading only where supported; otherwise flag the mark for
review without inserting a presumed name into plain text or extracted fields.
A blank, a visible but unreadable mark and an unexamined region are distinct.
Never infer whether someone signed, who made a mark or why.

Evaluate mark detection and false positives separately from name accuracy.
Use independently readable name entries for spelling tests, not a presumed
signer's identity. Include blank lines, crosses, initials, scrawls and unrelated
strokes. Finding an ambiguous mark and declining to name it can be correct.

## Rust-first engine

Put new recognition and reconstruction logic in the Rust library behind the
CLI. Keep the Python evaluation harness as an independent consumer, Swift for
Apple Vision and Python for Kraken and its trusted installation verifier.
The native `.#draft` command handles bounded PNG decoding, deskew, page
preparation (layout, limits, ordered regions and classification), paragraph
grouping and label/value proposals for [stacked lines](consumer/DRAFT.md#field-pair-candidates)
or [aligned columns](consumer/DRAFT.md#side-by-side-field-candidates). The Rust [page executor](tools/inkroute/src/execution.rs) shares
the planner. A Rust [one-shot grant](tools/inkroute/src/authorization.rs)
wraps execution with revocation, launcher checks and RevCity admission.
Its [local supervisor](tools/inkroute/src/authorization/supervision.rs) runs
the recognizer and trusted installation verifier. The Rust
[automatic draft grant](tools/inkroute/src/authorization/draft.rs) binds the
source before analysis and returns a complete review-only JSON report.
The [Rust launcher](tools/inkroute/src/draft_cli.rs) monitors the direct parent,
signals and page deadline through publication. The Python host remains a
separate reference, not a step in the packaged page pipeline. Evaluate further
changes with identical synthetic rasters and workers; preserve contracts,
limits, cancellation and explicit failures.

## Delivery order

1. **[First unassisted page](https://github.com/kolohelios/inkroute/issues/34).**
   Start with upright, single-column synthetic print.
   Feed a bounded grayscale page to one experimental operation. Generate IDs,
   boxes and order from pixels. Use a documented print-only baseline, not a
   claim of script detection. Run the existing planner and permitted local
   adapter on detected lines. Return ordered, review-only text with linked
   candidates, uncovered areas and explicit partial or unsupported outcomes.
   No whole-page OCR fallback. Keep fixture answers outside the operation.
2. **Broaden layout.** Add rotation, columns, paragraph grouping and table
   reconstruction. Test coordinate round trips, merged lines, missing cells,
   margins and conflicting reading orders. Preserve the same page interface.
3. **Broaden routing.** Separate page structure (form, table, prose or mixed)
   from text style within each region (machine print, handwritten print or
   cursive). Measure missed regions, mixed content, blank fields and non-text
   separately. Compare classifiers against actual recognition errors, including
   abstentions and uncertain characters or words. Show why a region needs
   attention. Measure assisted recovery separately from the original draft.
4. **Qualify complete pages.** Use the [whole-page evaluation protocol](evaluation/README.md#complete-page-acceptance-target)
   across all three document families. Compare the time and edits needed to
   reach a reviewed transcription with manual work. A correct route or a good
   reading on a reference crop cannot compensate for a missing paragraph.

### Later, optional: historical form templates

Recognize a known form and revision only when the layout supports a match.
Align a blank reference to suggest region boundaries, printed labels and
label/value relationships. For example, a registration card may have different
front and back panels. Keep template-supplied text and its source separate from
observed ink; never fill an answer from a template. Test wrong revisions,
partial scans and unrelated lookalikes against the same pages without templates.
Unknown forms must still work through ordinary segmentation and region routing.

### Current evidence

The [research journal](docs/research/README.md) connects the benchmark results
to routing, uncertainty and transcription decisions. It separates synthetic
observations from historical evidence and proposed behavior.

The first [synthetic print baseline](consumer/README.md#experimental-page-draft)
now runs without annotations. The [mixed register example](evaluation/document.py) detects real line boxes,
but a simulated reviewer supplies labels and adds a missed faint annotation.
It remains an assisted regression test. Start with synthetic pages only;
real-page evaluation requires separate data approval. Deployment safety
[#23](https://github.com/kolohelios/inkroute/issues/23) is an independent gate,
not a substitute for recognition quality. No cloud service is required.
