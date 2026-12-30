# Local vision-language extraction pilot

`synthetic-vlm-v1` asks whether a model can read values directly from an
invented page even when line detection abstains. This is an evaluation-only
experiment, **not a new `inkroute draft` route**. No file input, document
uploads, credentials, paid calls, retries, model installation or automatic
selection. Running the model requires explicitly supplying local artifacts.
By default the output is a count report. Opt in to see independent plain text
and structured drafts (`synthetic-vlm-v2`). Neither output is approved.

```sh
# From the checkout with Nix flakes. No model, no OCR, no scores for unrun arms.
bash evaluation/vlm.sh
# On Apple Silicon macOS 14+ with the artifacts described below:
bash evaluation/vlm.sh --native-fonts --vision --qwen "$HOME/.cache/inkroute/qwen3-vl-2b-b13842"
# Human view or machine-readable drafts (choose one; both run the same experiment):
bash evaluation/vlm.sh --native-fonts --show --qwen "$HOME/.cache/inkroute/qwen3-vl-2b-b13842"
bash evaluation/vlm.sh --native-fonts --transcribe --qwen "$HOME/.cache/inkroute/qwen3-vl-2b-b13842"
```

The flags are optional, in that order. `--native-fonts` selects Arial and
Apple Chancery; otherwise the forms use Pillow print. `--vision` adds the
existing packaged OCR control (Swift compiler and macOS SDK required).
It does not change the pages. Omitting `--qwen` avoids all VLM calls. Nix
and Cargo may fetch build dependencies. CI uses the real Rust validator,
synthetic replies and the packaged draft, never a model.

## Independent plain text and structured drafts

Insert `--show` or `--transcribe` after any `--vision` and before `--qwen`.
`--show` requires the model and renders only the two whole-page candidates,
not the control scores. Each `|` marks a model line; controls and backslashes
are escaped for display. Use `--transcribe` for JSON, including control scores.
Without a model it reports a dry run, not measured omissions.

For each `pages[]` entry, `full.candidate` contains the validated structured
reply, even if its type was wrong. `transcription.plain_text` comes from a
**separate** process given the same complete PNG and a fixed transcription
prompt, not the extracted fields or the reference. Even an `unknown` letter
gets a transcription attempt. A failed call leaves its candidate null and
retains its status and missing targets. Neither pass repairs the other.

The [text grammar](vlm_text.gbnf) requests nonempty line strings. The Rust
validator independently checks one `lines` object (1–64 strings, not all
blank, 16 KiB total input). It rejects embedded newlines, unsafe controls
except tabs, and duplicate or extra keys. It joins lines with LF without
changing spelling or spacing. `[illegible]` is a requested marker, not a
confidence guarantee. The 512-token generation cap can cut off replies;
truncated JSON fails validation. Valid JSON can still omit or invent text.

The [scorer](vlm_text.py) compares every heading, label and entry in fixture
order. Reference line breaks are LF; adjacent cells in one row and side-by-side
column headings use a tab. Raw edits count spacing, punctuation and case;
normalized character and word edits use NFKC, case folding and collapsed
whitespace. Invalid or missing text scores as empty. `score_limit` means
edit counts are null, not zero. These are development examples, not evidence
of historical accuracy or a supported Kinledger interface.

## Offline cloud comparison rehearsal

On the native-font Mac, without a key or model:

```sh
nix develop --offline --no-update-lock-file .#document --command python3 -B -m evaluation.cloud_plan
```

This runs **offline**. It checks all four native PNG images and both
prompt hashes, constructs 24 proposed JSON requests in memory, and prints
only request hashes, sizes, routing metadata and a token-cost scenario.
Different fonts or rasterization may deliberately fail the byte pins. CI tests
the planning logic with synthetic stand-ins, never cloud access. No private
files, arbitrary inputs, strips, retries or provider fallback. The proposed
JSON-object response format is not the local grammar; endpoint support,
image accounting and reasoning controls remain unverified.

The rates in [cloud_plan.py](cloud_plan.py) are a snapshot of OpenRouter
provider quotes before discounts, not live prices. The 4,096 input tokens
per call are **an assumption**, not a cap. The estimate is neither a budget
reservation nor permission to spend. There is no paid execution path.
[Issue #19](https://github.com/kolohelios/inkroute/issues/19) still requires
explicit approval of these whole pages, a protected main-only manual run,
verified non-resetting provider limit, enforceable bounds, cumulative
reservations including pending charges and billing reconciliation.

### Check advertised cloud routes without inference

```sh
nix develop --offline --no-update-lock-file .#document --command \
  python3 -B -m evaluation.cloud_routes --public-catalog
```

Here `--offline` applies to Nix, **not** the catalog check. The Python command
makes three public HTTPS GETs to OpenRouter, sending only the fixed model paths.
No credentials, prompts, images, redirect following or retries. This is never
run in CI; tests mock transport and build responses in memory. Reject ambiguous
routes, missing advertised capabilities, unavailable endpoints, unexpected
charges and rates above plan. A passing catalog is not a guarantee that an
inference request would work, be billed as expected or reach the same route.

| Model | Provider tag | Input / output ceiling per million tokens | Cache write factor allowed |
| --- | --- | ---: | ---: |
| Qwen3-VL 235B Instruct | `deepinfra/fp8` | $0.20 / $0.88 | 1× |
| Qwen4 35B | `alibaba` | $0.06 / $0.36 | 1.25× |
| Qwen4 Max | `alibaba/us-east-1` | $1.50 / $4.50 | 1.25× |

The proposed payloads cap unit prices and disallow separate per-image and
per-request charges. Assuming all input tokens are charged at the allowed
cache-write rate **instead of** the base input rate, 24 calls at 4,096 input
and 512 output tokens each would cost $0.09396224. Neither this assumption
nor `max_price` enforces a total spend ceiling. Uncertain billing blocks paid use.

The `openrouter-synthetic` GitHub environment is restricted to the `main`
branch with owner approval and no administrator bypass. Owner self-review is
allowed. No workflow uses the environment yet. Never put a credential in a
repository secret, a workflow input, a PR, a log or a chat message.

### One-off synthetic cloud comparison

A separately authorized, operator-run experiment outside the repository used
all 24 planned payloads at `0e0c800d`: four native-font PNG images × two
independent prompts × three routes. No strips, retries, fallback or private
pages. This does not enable paid CI or add a sender to the checkout. Each
reply went through the same Rust validator and scorers as the local pilot.
All 24 validated. Generation records matched the provider, canonical model
and individual response costs; the account usage change agreed with the sum.

| Model | Verbatim fields | Raw text edits / 566 | Normalized edits / 562 | Median seconds per call | USD for four pages |
| --- | ---: | ---: | ---: | ---: | ---: |
| Local Qwen3-VL 2B (earlier baseline) | 13/13 | 16 | 5 | — | 0 inference fees |
| Qwen3-VL 235B Instruct | 12/13 | 7 | 3 | 5.02 | 0.00213704 |
| Qwen4 35B (`20261203`) | 11/13 | 6 | 2 | 2.14 | 0.00078540 |
| Qwen4 Max (`20261115`) | 12/13 | 5 | 1 | 1.86 | 0.01488270 |

Cloud total: 27,612 input and 1,608 output tokens, **$0.01780514**. Timings
cover the inference HTTP exchange, not billing checks. The runner reserved
against a local budget before each request, then reconciled before sending
the next. For Max it used a 131,072-token planning allowance based on the
bounded request bytes and [one image](https://www.alibabacloud.com/help/en/model-studio/vision),
not the full context or a provider-enforced spend limit. The highest local
reservation plus prior charges was $0.264456965. Neither observed costs nor
these assumptions establish hard billing guarantees for future runs.

All three cloud models transcribed the cursive letter verbatim, proposed no
records for it, and left the registration occupation null. None missed a
populated field or asserted an extra one. Qwen4 35B added accents to two
census names. Max added an accent to `Corin`; the 235B model did that and
also substituted Cyrillic U+0435 and U+0432 for Latin `e` and `v` in the
surname. **Each wrong field was repeated in the same model's independent
transcription.** Agreement is not verification. Cloud JSON mode also differs
from the local grammar. These four prompt-development examples cannot establish
which model works best on historical pages.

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

## Dual-output observations, Apple Silicon

Two native-font v2 runs (JSON and terminal view) agreed on edit counts.
The initial grammar allowed empty strings; the letter repeated them until
truncation and was rejected. Requiring nonempty strings during generation
produced the following results on those same development examples:

| Page | Raw character edits | Normalized character edits |
| --- | ---: | ---: |
| Census | 7/127 | 0/127 |
| Registration | 2/176 | 0/174 |
| Marriage | 3/192 | 1/190 |
| Cursive letter | 4/71 | 4/71 |

The census put cells on separate lines. The marriage text added an accent to
`Corin` while structured extraction read it correctly. The letter produced no
structured records but did yield text, including a spurious `He` before the
date. All 13 populated fields were verbatim. No page was verbatim as plain
text. Keep both drafts and review the image rather than reconciling silently.

## Structured development observations, Apple Silicon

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
