# Inkroute handoff for Kinledger

**Demo scope: synthetic only.** Propose a separate, default-off
Kinledger PR using generated fixtures. This handoff is not an SDK, a deployment
approval, or authorization to process real, private, or research material.

## Recommended next demo: Draft transcription

Use a separate, default-off Kinledger change. Bundle a synthetic printed page
and let the researcher click **Draft transcription** without drawing boxes,
labeling text or picking an engine. Show the page beside ordered draft lines.
Selecting a line highlights its source rectangle. Show missing readings and
uncovered areas; keep corrections in memory and provide **Discard**, not Save.
Time the complete review, including OCR and finding omissions, against a
comparable manual task. A successful render alone does not show time savings.

Pin a reviewed revision that exports the [draft package](DRAFT.md). Run its
absolute `bin/inkroute draft` once per grant, not Nix or individual helpers.
The older pins below do not supply this operation. Inkroute runs segmentation
and OCR. The app grants scope, sends SIGTERM on invalidation, discards stale
results even after exit 0 and renders only a complete, validated report. Test with a
fake worker first. For a real text demo, separately opt in to local Vision on
macOS with the bundled fixture only. No document picker, collection access,
cloud service, analytics or persistent output. A grant must cover the synthetic
page and its derived crops; do not reinterpret a single-region grant.

## Earlier planner or selected-region integration profiles

- **Published `v0.1.0` (verified commit
  `ee40e44dd6b61f4c1459056b89d3303d887122e8`):** use the default `inkroute`
  executable for an optional planner preview only. It takes labels and
  geometry, not pixels; a `recognize` or `compare` plan step grants no authority.
  This is the recommended first PR if a planning preview is enough.
- **Optional experimental evaluation, not a release:** for synthetic recognition,
  pin `3f654d54855236cef8f7425cf4c843a02bc553da` and take the planner, separate
  `.#recognition` executable, and any reference host code from that same locked
  revision. Use a fake local worker. Do not pair the published planner with an
  experimental recognizer or assume matching version strings mean compatibility.

Review the source revision and lock hash; retain the lock in Kinledger. Resolve
absolute executable paths at build/install time. No Nix invocation, downloads,
worker discovery, or model provisioning at document open. Keep manual review
available if the feature is off, unsupported, unavailable or fails validation.

## Selected-region PR acceptance checklist

- [ ] Default off. Opening a fixture, navigating, or selecting a proposal starts
  nothing. Require explicit opt-in and an action for the current reviewed region
  before dispatch. The host grants single-use authority for that region and its
  allowed worker(s), not the page or other plan steps. If using the page reference
  helper, narrow both the request and permit to one reviewed region and its
  allowed workers. An `unknown_line` needs Vision then RevCity; if either is
  declined, keep it manual. Do not change the label to force another route.
- [ ] Assert the worker receives only the selected crop, never the page, adjacent
  pixels or unselected regions. Verify the exact inward-rounded bounds and the
  reference helper's 12-pixel white border, if used, with a synthetic pixel test.
  Reject whole-page boxes and unreviewed or multi-line handwriting selections
  before dispatch. For a comparison, both workers receive identical crop bytes.
- [ ] Bind work to source revision, page, region, pixels and a host generation.
  Edits, relabeling/reselection, navigation, source replacement, cancel or consent
  withdrawal invalidate it, even when the new pixels and geometry are identical.
  Test both an in-flight result and a completed result waiting to render.
- [ ] Revoke on invalidation, stop pending/active work and discard late or partial
  output. Check authority and generation immediately before render and at the
  commit boundary; order those checks with invalidation in the host. Remove any
  visible stale candidate. Cancellation alone is not a publication guard.
- [ ] Show the exact source crop beside the verbatim candidate(s) for human review,
  including engine and failure status. No ranking, auto-accept, retries or
  fallback OCR. Test that candidates cannot enter saved fields, files, logs,
  telemetry, caches or sync, even after a reviewer accepts or leaves the view.
  This PR has no OCR commit path; manual work remains independent.
- [ ] Record the exact pin, native platform and passing checks in the PR. Limit
  deployment to explicit developer/test opt-in and synthetic CI on tested native
  targets (`x86_64-linux`, `aarch64-darwin`); no production rollout, private pilot,
  real workers or models. Passing these checks is not real-data approval.

## Reproduce the experimental no-model checks

From the Inkroute root at the reviewed experimental SHA, with Nix flakes and
locked build dependencies already provisioned (`--offline`):

```sh
set -e
nix develop --offline --no-update-lock-file .#revcity --command \
  python3.11 -B -m unittest consumer.test_permit consumer.test_document consumer.test_runtime
nix build --offline --no-update-lock-file --out-link result .#default
nix build --offline --no-update-lock-file --out-link result-recognition .#recognition
test ! -e result/bin/inkroute-recognize
test -x result-recognition/bin/inkroute-recognize
python3 -B consumer/test_consumer.py "$PWD/result/bin/inkroute"
nix develop --offline --no-update-lock-file .#revcity --command env \
  INKROUTE_PLANNER_BIN="$PWD/result/bin/inkroute" \
  INKROUTE_RECOGNIZE_BIN="$PWD/result-recognition/bin/inkroute-recognize" \
  python3.11 -B -m unittest -v consumer.test_live
```

Require the packaged live test to run, not skip: it uses a synthetic subprocess
and checks revocation during recognition, discarding earlier text and stopping
later work. These checks do not replace Kinledger's host acceptance tests.
For the planner-only profile use the planner contract's acceptance check with
its release SHA, not the experimental recognition commands above.

See the [consumer contract](README.md), [planner wire spec](../tools/inkroute/SPEC.md#implemented-inkroute-plan),
[release scope](../release/v0.1.0.md), and [experimental recognition contract](../tools/inkroute/RECOGNITION.md).
Track private OCR separately in [#23](https://github.com/kolohelios/inkroute/issues/23)
and the [readiness review](PRIVATE-OCR-READINESS.md).
