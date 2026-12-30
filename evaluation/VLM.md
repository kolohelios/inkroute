# Local vision-language extraction pilot

`synthetic-vlm-v1` asks whether a model can read values directly from an
invented page even when line detection abstains. This is an evaluation-only
experiment, **not a new `inkroute draft` route**. No file input, document
uploads, credentials, paid calls, retries, model installation or automatic
selection. Running the model requires explicitly supplying local artifacts.
The output is a count report, not an approved transcription.

```sh
# From the checkout with Nix flakes. No model, no OCR, no scores for unrun arms.
bash evaluation/vlm.sh
# On Apple Silicon macOS 14+ with the artifacts described below:
bash evaluation/vlm.sh --native-fonts --vision --qwen "$HOME/.cache/inkroute/qwen3-vl-2b-b13842"
```

The flags are optional, in that order. `--native-fonts` selects Arial and
Apple Chancery; otherwise the forms use Pillow print. `--vision` adds the
existing packaged OCR control (Swift compiler and macOS SDK required).
It does not change the pages. Omitting `--qwen` avoids all VLM calls. Nix
and Cargo may fetch build dependencies. CI uses the real Rust validator,
synthetic replies and the packaged draft, never a model.

## Operator-provisioned local runtime

Use a trusted directory outside the checkout, with no untrusted writers.
These are external dependencies, not included in the Inkroute distribution.

1. Obtain [llama.cpp b13842 macOS arm64](https://github.com/ggml-org/llama.cpp/releases/tag/b13842)
   (`llama-b13842-bin-macos-arm64.tar.gz`, MIT). Verify the archive SHA-256
   `521315441466304bd7af15533003b6f95eb5e0ef6e204c7c5f1b9327a756b3bd`
   before unpacking. Keep `llama-b13842/llama-mtmd-cli` and its matching
   libraries together under the runtime directory.
2. Obtain these two GGUF files from the [pinned Qwen release](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/tree/52d6c8ffea26cc873ac5ad116f8631268d7eb503)
   (Apache-2.0), directly in the runtime directory, about 1.55 GB combined:
   `Qwen3VL-2B-Instruct-Q4_K_M.gguf` and `mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf`.
3. Check the executable and both files against the [pinned hashes](vlm_local.py).
   The adapter samples those hashes before and after the suite. It does not
   authenticate the dynamic library closure or prevent replacement between
   checks. Do not use a runtime supplied by a document.

The backend runs one process per image with an empty environment, `--offline`,
macOS `sandbox-exec` network and fork denial, local files and a temporary PNG.
The OS-specific profile is not a general file sandbox. The provider receives
only PNG bytes, a fixed prompt and a time budget. The runner reserves up to
90 seconds per query and 180 seconds for the strip group including layout;
these are cooperative checks, not hard resource ceilings. Context 4,096,
image-token setting 1,280, maximum 512 generated tokens, temperature 0,
seed 1. The runner reports input PNG and prompt hashes, dimensions, settings,
model and executable hashes and observed elapsed times, not memory bounds
or the model's internal resize. No server, remote provider or fallback.

## Protocol

- Use the [same prompt](vlm.py) with all schema shapes and no filled examples
  on every full page. No fixture ID, expected type, boxes, reference labels,
  answer values or expected row count go to the model. A fourth, unrelated
  [cursive letter](cursive.png) tests whether it invents records.
- A separate **role-informed** census comparison uses the packaged detector's
  horizontal rule interiors and outer vertical bounds, keeping the column
  divider. Each strip gets the same name/date prompt. No grid or more than
  eight rows means no calls and all targets missing. Never crop by reference.
  A failed row cannot move the following readings up. This arm changes both
  the visual context and the prompt, not just image size.
- The [grammar](vlm.gbnf) constrains generation. Independently, the
  [Rust validator](../tools/inkroute/examples/vlm_reply.rs) accepts one JSON
  object up to 16 KiB: `document_type` and `records`. Census records require
  `name, birth_date` (up to eight); registration `name, birth_date, address,
  occupation`; marriage `spouse_1, spouse_2, marriage_date, marriage_place`
  (at most one record per form). `unknown` requires no records. Values are
  nonblank strings up to 256 UTF-8 bytes or explicit nulls. Reject all-null
  records, duplicate/extra/missing keys, controls and malformed output. No
  JSON repair. Empty records arrays allow abstention. Validation is not
  verification of a reading.
- Compare by field key and row position, never by best text match. `verbatim`
  counts identical strings; `exact`, `exact_rows` and edit counts use NFKC,
  case folding and collapsed whitespace. Wrong type, invalid replies, timeouts
  and abstentions keep every target in the denominator. Extra records and
  nonempty answers for blank fields contribute unsupported values and edit
  insertions, not reference units. A wrong-type or multi-record strip gets
  no credit. Rejected outputs are not scored as valid hallucinations.
- Vision is a **localized OCR control**, not structured extraction. The scorer
  attributes existing line readings using reference geometry after recognition;
  it cannot assess invented values on a blank field. No comparison ranks or
  merges candidates. No full-page VLM output claims line coordinates.

## Development observations, Apple Silicon

Two sequential native-font runs agreed on page, crop and prompt hashes and
all scores. Times include model startup per call, not provisioning. Inference
charges: $0. No historical pages or private records were used.

| Input | Whole page Qwen verbatim | Qwen detected strips | Inkroute + Vision localized OCR |
| --- | ---: | ---: | ---: |
| Census | 6/6 | 5/6 | 6/6 |
| Registration | 3/3 | — | 0/3 (blocked) |
| Marriage | 4/4 | — | 0/4 (blocked) |

Qwen left occupation blank and emitted no records for the unrelated letter.
The whole census took 3.1–3.3 seconds versus 3.8 seconds for three strips;
one strip added an accent to a name. The two bordered forms produced
`unresolved_grid` before Vision could run. This is not a same-image comparison
of the two recognizers on those forms.

**These examples were used during prompt development.** With only a generic
JSON-object constraint and verbal field lists, all three full-form replies
failed validation. With the stricter grammar but still verbal field lists,
only the census yielded populated records; registration was misclassified.
Explicit empty templates improved these examples. The result is not a blind
accuracy estimate or evidence for historical handwriting, other writers,
production use or correction-time savings.
