# Private OCR readiness: native macOS

**NO-GO for private documents.** At [the reviewed revision](https://github.com/kolohelios/inkroute/commit/3f654d54855236cef8f7425cf4c843a02bc553da),
Inkroute supports synthetic integration, not a private pilot. The [Kinledger
handoff](KINLEDGER.md) needs no model or private source. This review covers
Inkroute, not a Kinledger implementation or an installed machine. Keep
[#23](https://github.com/kolohelios/inkroute/issues/23) open.

## Evidence and outstanding gates

Each row needs evidence on the proposed deployment, not just passing CI.

| Owner / gate | Observed control and limit | Required before approval |
| --- | --- | --- |
| Operator + Inkroute: installation | The [reviewed host](document.py) checks the RevCity installation before and after each dispatch. A digest does not authenticate provisioning, cover the entire loaded dependency closure or bind a later pathname lookup. The raw CLI does not enforce that pin. | Rebuild the guard and runtime from approved sources on pinned Apple Silicon macOS and Nix CPython 3.11. Protect executable paths, parent directories and interpreter closure; retain an independently approved manifest and pin outside the installation. Test that replacement during a check-to-launch interval cannot direct pixels to an unapproved worker. Reject drift; never silently repin. |
| Inkroute + operator: isolation | The [profile](../adapters/revcity/revcity.sb) denies network, fork and writes for sandboxed inference. It does not confine the host or generic workers. `sandbox-exec` is deprecated. | Qualify each OS build and review permitted reads including `kern.hostname`. Repeat forbidden file, network, write, descriptor and crash-residue tests with synthetic sentinels. Keep Vision disabled unless independently qualified; CPU selection is not containment. |
| Operator + Inkroute: resources | The host limits padded RevCity crops to 16:1 and admits one local attempt. The [guard](../adapters/revcity/guard.c) locks one checkpoint inode and samples direct-child RSS against 1,280 MiB, then checks peak RSS on exit. Neither prevents spikes or bounds total host use. | Decide explicitly whether a hard memory ceiling is mandatory. If so, block until enforced and tested; the [VM probe](../evaluation/vm/README.md) never booted a guest. Otherwise record accepted residual risk. Set and test aggregate concurrency, storage and page-time budgets, including verification and cleanup, under contention and pressure. |
| Inkroute + operator: recovery | A surviving inner guard can reap its child and remove its staged model. Rust normally owns scratch cleanup. Losing all supervisors can leave work or scratch. | Exercise startup, staging, inference, forced group loss, non-removable scratch and restart. Require independent teardown and verified recovery or refuse new work pending operator resolution. Identify ownership and liveness before cleanup; preserve unrelated entries. No global sweep. |
| Kinledger: authority and release | [PagePermit](permit.py) binds a snapshot, not a person, source record, expiry or UI generation. Cancellation is cooperative. | Test the [handoff](KINLEDGER.md) including queued replies. Require current source and consent at dispatch, display and explicit save. Verify no payloads in diagnostics, telemetry, caches, crash reports or sync. |

## What the synthetic checks establish

- The [merged Gate](https://github.com/kolohelios/inkroute/actions/runs/52639390944)
  passed. A separate local forced-CLI-death run failed; a repeat series found
  one empty directory in 12 trials, with the staged checkpoint gone and lock
  free. A simulated inconclusive parent lookup at cleanup reproduced the
  omission. That does not establish the precise cause of the intermittent run.
  Recheck the guard and its installation pin after any fix.
- A mocked worker boundary accepted a full-page `print` box: all 48 pixels of
  an 8×6 fixture plus white padding. A distinct byte copy also matched the
  permit. Neither geometry validation nor pixel equality proves user intent.
  An `unknown_line` with only Vision available stayed manual.
- [Live tests](test_live.py) exercise pipe closure and whole-report discard,
  not suppression after return. Four [held-out synthetic lines](../evaluation/README.md#first-held-out-run-macos-270-arm64)
  on reference crops, a missed faint date and no human review timings cannot
  establish historical accuracy, safe automatic routing or reviewer savings.

## Decision to record

Before changing the default, require a separate deployment decision in #23
identifying the reviewed builds, enabled engines, test results, residual risks,
owner and rollback trigger. Keep machine-specific secrets and source identifiers
out of public evidence. Any unresolved gate means manual review only for private
material. A qualification decision is not per-document consent.

A later save feature requires its own review. Confirm the chosen or corrected
text explicitly and revalidate the source revision and grant in the commit
operation. Define local retention, deletion and backup policy first. Keep
original, candidate and correction distinct; bind approved provenance to the
source revision, page, selected bounds and origin, crop digest, planner policy,
worker and runtime digests where applicable. Treat even digests as sensitive.
No automatic acceptance or persistence.
