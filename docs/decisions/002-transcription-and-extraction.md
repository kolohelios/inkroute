# ADR 002: Keep transcription and extraction separate

**Status:** Proposed; advisory direction, not an implementation claim.

## Context

A transcription records what is visible in reading order; extraction proposes
label/value or row/cell relationships. A region locates ink; wider page context
can help interpret its role but does not locate a reading by itself.

## Decision

- Keep region-linked verbatim readings and structural proposals separate. An
  authorized contextual pass may offer a separate text or extraction candidate;
  preserve its input scope and provenance, and do not invent coordinates for it.
  Keep gaps explicit. Neither draft repairs or verifies the other.
- Treat historical form templates as optional alignment aids for known revisions.
  Keep template labels and their source separate from observed ink; never supply
  an answer from a template. Unknown forms still use ordinary segmentation.
- Inkroute returns review-only drafts. Kinledger owns review, corrections,
  approval and saving, including sources, citations, evidence and conclusions
  ([roadmap boundary](../../ROADMAP.md#one-boundary-for-every-page-type)).

## Evidence and limitations

- [VLM pilot](../../evaluation/VLM.md#structured-development-observations-apple-silicon):
  page context yielded values where layout blocked localized OCR. This was not
  a same-image recognizer comparison. In the [cloud comparison](../../evaluation/VLM.md#one-off-synthetic-cloud-comparison),
  separate prompts to the same model repeated wrong readings; agreement is not verification.
- [Page benchmark](../../evaluation/PAGES.md#ruled-grid-comparison): exact flat
  text coexisted with missing cell assignments. Neither synthetic development
  suite establishes historical accuracy or reduced review effort.

## Rejected alternatives and reconsideration

Reject extraction as transcription, agreement as verification, and mandatory
form templates. Revisit contextual passes and templates on held-out pages;
measure omissions, unsupported values, source attribution and correction effort.
Compare with and without templates on wrong revisions, partial scans and lookalikes.
