# 004 · A judgment model proposes; the planner decides

**Status:** experimental direction, not a default route. The
[synthetic pilot](../../evaluation/JEV.md) replays decisions offline.

## Context

A single slant measurement cannot distinguish a hand-printed number from a
joined word reliably. A page-level form decision also cannot tell us which
pixels belong to a particular answer. Conversely, identifying a template
revision is unnecessary for recognizing an isolated line.

## Decision

Ask different questions at different scales:

1. Page: what structures are present? Where might regions be? Blank forms,
   letters with headings and mixed pages are all legitimate inputs.
2. Region: is the writing machine print, handwritten print, cursive, mixed,
   absent or uncertain? A mixed region may warrant another subdivision.
3. Policy: given measured costs and errors on comparable regions, which
   **permitted** reader or comparison should the Rust planner attempt?

A classifier may supply scores or candidate coordinates. It cannot grant
permission, choose a provider, increase budgets, silently omit a region or
approve a reading. Remote classification is itself a disclosure requiring
permission before any image leaves the host. An unavailable or unsupported
judgment must not cause implicit cloud fallback. Preserve explicit gaps.

## Alternatives and review trigger

Do not hard-code one engine per style or ask a model to pick a plausible
winner without evidence. Compare a fixed worker, the existing slant policy,
a proposed policy and an offline best-per-region oracle. Where the oracle
cannot improve on a single worker, more routing complexity has no demonstrated
benefit. Revisit only with held-out page coverage, correction time, latency,
privacy and cost evidence. Measure local-only and remote-enabled modes apart.
