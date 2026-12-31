# Inkroute research journal

**Question:** On a previously unseen page, is reviewing the draft easier than
transcribing it by hand to the same standard? We have not measured that yet.

| Start here | What it answers |
| --- | --- |
| [Experiment log](experiment-log.md) | What did we try, what failed and what did we measure? |
| [Findings](findings.md) | Which conclusions survive comparison across experiments? |
| [Engine comparison](engine-comparison.md) | Which component can see which inputs, and where does it fail? |
| [Open questions](open-questions.md) | What should we test next, and what would change the decision? |
| [Evaluation protocols](../../evaluation/README.md) | How do we reproduce results and score a whole page? |
| [Roadmap](../../ROADMAP.md) | What is the product supposed to become? |

## Decision records

1. [Why route multiple engines?](../decisions/001-multi-engine-routing.md)
2. [Why keep transcription and extraction separate?](../decisions/002-transcription-and-extraction.md)
3. [Why preserve character and word uncertainty?](../decisions/003-recognition-uncertainty.md)
4. [What authority should a judgment model have?](../decisions/004-judgment-model-routing.md)

## Reading the evidence

- **Synthetic development:** useful for controlled changes and regression tests.
  Tuning on the same examples invalidates claims of held-out accuracy.
- **Synthetic held-out:** independent of development by the stated split, not
  representative of historical writers or scans.
- **Public historical development:** the [POPP training subset](../../evaluation/POPP.md)
  measures row geometry only. It is neither an OCR test nor a held-out set.
- **Exploratory observations:** small authorized trials can expose a failure mode.
  They cannot estimate population accuracy. Where inputs cannot be published,
  keep only the general lesson and propose a reproducible test.

Record new work in the [log](experiment-log.md). Put detailed commands and
metric definitions next to the benchmark in `evaluation/`; link rather than
copying an evolving runbook. Never mistake a proposed decision for an API.
