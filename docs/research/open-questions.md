# Open questions

The [first multi-line test](../../evaluation/JEV-MULTI.md) covers zero through
three lines on synthetic pages. Repeat the first two tests with new hands,
adjacent printed text and more lines than the current count schema permits.

Ordered by what would most change the next routing decision. These are
proposed tests, not commitments to a worker or permission to use a dataset.

| Question | Discriminating test | What would change our mind? |
| --- | --- | --- |
| Can a judgment model localize more than one entry without inventing handwriting? | Freeze the questions, include zero, one and multiple entries, ruled lines and degraded copies. Match predictions to references one-to-one. | Duplicates, omitted lines or boxes on empty forms rule out trusting a positive box alone. |
| Are the proposed boxes usable for OCR? | Send only the proposed pixels to workers. Keep misses in the text denominator. Compare with a detector baseline and report oracle crops only as diagnostics. | Good overlap with clipped letters still warrants changing segmentation. |
| Does routing beat the best fixed engine? | Compare identical pages, permitted workers and budgets; stratify by writer, size and noise. Track the gap to a post-hoc oracle. | No oracle headroom means improve readers or input quality before training a router. |
| Can we warn reviewers about weak spans without drowning them in choices? | Freeze a decoder and vary the alternative count. Include true readings absent from the list, blanks, repeated letters and ambiguous signatures. | Low recall at a useful list size or slower review argues against expanding the list. |
| When is a blank template useful? | Compare correct, wrong-revision, partial and absent templates on unfamiliar forms. | Reject a strategy that presents inferred labels as visible text or increases false answers. |
| Can a researcher actually finish faster? | Compare manual transcription and correction on different but comparable pages, to the same review standard. | More elapsed time, lost detail or unsupported assertions outweigh gains in edit distance. |

Keep independent test sets grouped by source, hand and template. If an example
informs a prompt or threshold, move it to development. See the
[acceptance protocol](../../evaluation/README.md#complete-page-acceptance-target).
