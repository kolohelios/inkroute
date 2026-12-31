# ADR 001: Route recognition by region

**Status:** Proposed; advisory direction, not an implementation claim.

## Context

A page can mix print, handwriting and non-text. Page structure (form, table,
prose or mixed) helps locate and order regions; it does not determine how each
region should be read. A style label describes ink, not expected OCR accuracy.

## Decision

- Keep the Vision baseline where available and permitted. Use local, bounded
  region attempts; make comparison or abstention explicit, especially for
  ambiguous regions. A route never expands the caller’s grant.
- Run comparisons without passing one reading to the other worker. Preserve
  verbatim alternatives, failures, crop geometry and engine/model and policy
  provenance. Agreement can reflect shared mistakes; scores are not assumed
  comparable across engines. Do not silently merge or pick a winner.
- Inkroute owns layout, routing, recognition and draft provenance. Kinledger
  owns authorization and revalidation, review, corrections, approval and saving
  ([roadmap boundary](../../ROADMAP.md#one-boundary-for-every-page-type)).

## Evidence and limitations

- [Jev](../../evaluation/JEV.md#first-measurements) got 16/16 padded style probes
  right, but its routing policy made one edit where Vision alone made none.
- [Page routing](../../evaluation/PAGES.md#slant-routing-experiment) increased
  edits from 19 to 183 on the same five synthetic pages. These development
  samples do not establish historical accuracy or review savings.

## Rejected alternatives and reconsideration

Reject one engine per page, a fixed style-to-engine rule and always running both
workers. Revisit on held-out pages with varied hands and scan conditions, using
paired attempts on the detector’s own boxes. Count omissions and refusals, and
compare complete-page accuracy, runtime and reviewer correction effort.
