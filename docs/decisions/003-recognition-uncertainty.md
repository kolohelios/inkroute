# 003 · Keep character evidence and competing word readings

**Status:** Opt-in for [single synthetic lines](../../evaluation/ALTERNATIVES.md)
and [automatically detected synthetic lines](../../consumer/DRAFT.md#revcity-alternatives-on-detected-lines).
The ordinary [RevCity worker protocol](../../adapters/revcity/worker.py) still
returns a string. No change to ordinary drafts or the stable planner.

## Why

A transcription can be reliable except for one character. A highly uncertain
signature can instead have several incompatible word boundaries. Showing
only one string hides both problems. Substituting a known name can hide the
very disagreement a researcher needs to see.

## Evidence and limits

A disposable Kraken/RevCity July 2025 probe compared the greedy reading with
CTC prefix search. It retained the blank and up to 16 nonblank labels per time
step and at most 512 prefixes, tracking paths ending in blank separately so
repeated letters were handled correctly. A tiny synthetic enumeration checked
the recurrence. Candidates were generated without a dictionary or reference.
A post-hoc comparison found a reference spelling among alternatives even when
the greedy string was wrong. The same was not true of every crop.

The greedy label peak is the maximum frame score over its run, **not** the
probability the character is correct. Model steps are not source rectangles.
Summing retained line scores by final token was an exploratory diagnostic,
not a general word alignment algorithm. Beam pruning loses probability mass;
case, punctuation, word splits and missing letters complicate comparisons.
No reusable accuracy or calibration estimate follows from this trial.

## Decision

Preserve the original reading. Where supported, attach bounded alternatives
and the source attempt, decoder settings, span alignment and score semantics.
Allow a whole span to remain unresolved. Never turn scores from different
workers or crop variants into a single uncalibrated probability. Keep identity
resolution and human corrections outside recognition.

For [signatures and marks](../../ROADMAP.md#signatures-and-marks), do not
require a sequence of letters at all. Preserve the region and distinguish a
possible signature role from a literal reading. A cross is not evidence for a
particular surname. Do not seed a signature reading from the printed name or
penalize a deliberate abstention against an identity supplied by a researcher.
Report missed marks separately so abstaining on every region cannot pass.

Before shipping, test insertions, deletions, repeated characters, ambiguous
spaces and unknown glyphs on independent writers. Measure top-k coverage,
wrong high-confidence readings and reviewer time separately from first-pass
errors. Prefer fewer alternatives if more choices slow correction.
