# Independent whole-page comparison (experimental)

`inkroute transcribe document.png` is still local. With a separately
provisioned broker, the experimental `.#draft` package also supports:

```sh
inkroute transcribe --cloud-qwen4-max "$approved_png_sha256" \
  /absolute/physical/path/to/broker "$approved_broker_sha256" document.png
```

**This command authorizes disclosure of every pixel**, not just disputed
regions, to a trusted operator broker for one OpenRouter `qwen/qwen4-max`
comparison through `alibaba/us-east-1` (no zero-retention guarantee). It
also authorizes up to USD 0.10 for that comparison. Obtain permission to
process and store the full page this way first. Screen it independently.
Do not rely on automatic detection, a review overlay, or a model instruction
to conceal sensitive content. Do not pass an API key on the command line.

There is **no paid client in the package**. A provider account or key alone
will not enable this. The operator supplies and controls the broker and
billing ledger. This is an integration interface, not supported private
deployment qualification. For a network-free exercise use the test below.

## What changes

- Supply lowercase SHA-256 of the approved PNG file and of the approved
  executable. A mismatch withholds the bundle; investigate, never auto-repin.
  Trust and secure the installation including parent directories, interpreter
  and dependencies. Executable digest checks before local work and around
  broker use are samples, not authentication or atomic pinning through spawn.
- Run the normal local pass first. Do not displace local attempts. Skip if
  no primary band is readable, all 96 attempts were used, 105 seconds have
  elapsed since starting the grant, or any detected mask or sensitivity hint
  exists. Also check primary and recovery text for the same English keywords.
  This can block legitimate pages **and miss sensitive ones**. There is no
  override. The broker gets up to 65 seconds within the original cooperative
  CLI deadline. No retry, alternate model, provider fallback or second crop.
- The same three files are published. `transcription.txt` remains the local
  band draft. In `review.html` follow **Cloud comparison** beside Draft text.
  `extraction.json` keeps the local policy, items and recovery; an explicit
  grant sets `cloud_allowed: true` and adds `cloud.policy: cloud-page-v1`.
  This records permission for this execution only, **not** future consent.
  A candidate includes [suggested line pairs](#reviewing-line-pairs), not
  cloud coordinates or accepted text. Keep the entire bundle private,
  including unverified or apparently invented text.
- `skipped` means zero dispatches (`protected_context`, `no_readable_band`,
  `attempt_budget`, `time_budget`). Otherwise `attempts: 1` counts one
  transport attempt, not proof of billing. `candidate` and `unread` record
  the broker's text, mode and declared charge. `failed` / `broker_declined`
  means the broker reports no submission. `unconfirmed` discards any apparent
  text or charge on transport error, missing or invalid receipt. Local work
  can still be published. Do not interpret exit success as cloud success.
- **Do not retry an uncertain charge.** Check the private broker ledger even
  if no bundle was published. Cancellation, installation drift, uncertain
  process cleanup or publication failure can withhold a bundle after dispatch;
  they cannot undo disclosure or billing. Two invocations are two grants;
  hashes and output-directory checks are not durable deduplication.

## Reviewing line pairs

In **Cloud comparison**, use **Review differences** and **Next difference**
to step through proposed pairs that disagree. Follow a band link to see all
local lines in that band and **Locate band** to see the original pixels.
**Same** means exact text, not independent verification. **Unplaced**
means no proposed pairing, not that either reader necessarily omitted text.
Follow **Unpaired passages** in the page navigation or cloud summary to
review what remains. The last paired difference also links to these passages.
The cloud panel retains the full reading and an expandable list of unplaced
cloud lines; the original local attempts stay in the item cards.

Each passage groups unplaced lines between consecutive proposed pairs,
including the material before the first pair and after the last. If no lines
pair, there is one passage for the whole page. Previous and next pair links
provide context; the quoted text is from the cloud reading. Local band links
lead to the original evidence and source. A failed or unread band appears in
draft order as an omission, not an extra line. The summary links to passages
where any unplaced line contains a numeric character, separately from the
paired **Check numbers** links.

**A passage is not a match.** The two sides can differ in length, refer to
different regions or be empty on one side. A neighboring pair can be wrong,
especially where reading order changes. No cloud coordinates, text edits or
new pairings are inferred. This is an offline presentation of the existing
alignment and item statuses; the extraction format is unchanged.

Highlights show textual differences, not individual errors. Within each
pair the review finds exact, case-sensitive alphanumeric runs that occupy
the same positions in every longest ordered word match. Between those
anchors it highlights what remains after removing a common character prefix
and suffix. This can separate two changed digits without highlighting all
the intervening words. Added text is marked only where it appears; spacing-only
changes have a dotted outline. Repeated words may leave a broad highlight.
Above 128 runs on either side, the review labels its fallback to a single
broad comparison. Neither the underlying text nor the pairing changes.

**Check numbers** links to paired differences whose ordered runs of Unicode
numeric characters differ. It preserves repetitions and leading zeroes and
includes adjacent `$`, `£`, `€`, `¥`, `₹` and `, . / : -` between numeric
characters. This is a reading aid, not a number parser: a currency sign
separated by a space, a changed month name, a negative sign or a difference
on an unpaired line can go unnoticed. Check both originals even without a cue.

`cloud.alignment.policy: band-lines-v2` runs offline only for `candidate`
receipts, including simulations. It takes the first attempt of each candidate
`band` in draft order, not omission notices, recovery attempts or overlapping
regions. For `status: ready`, `bands[].item_id` points to the existing item
and its approximate source rectangle. Each `lines[]` entry contains a
`local_line` in that attempt, a `cloud_line` in `cloud.text` (or null) and
`status: same | different | unplaced`. `unplaced_cloud_lines` lists remaining
cloud line numbers in order. Numbers start at one. Split on LF or CRLF;
blank lines count towards numbering but produce no entries. Raw text stays
unchanged. No assignment to a row, field, individual word or person is implied.

For matching only, lowercase Unicode text, remove `[unclear]` and `[obscured]`,
and tokenize alphanumeric runs. For each line pair count ordered shared words
(longest common subsequence, including multiplicity). Require at least two
shared words and twice the shared count divided by the combined word count
at least 2/3. Keep only unique mutual best scores; discard both sides of any
reading-order inversion. This first pass preserves the original `band-lines-v1`
pairs. The review still supports that earlier policy.

**Weaker spelling-based suggestions** (`basis: spelling`) are a subset of
**Different**. They can connect lines with broken word boundaries or several
OCR substitutions. The second pass never revisits a line with *any* qualifying
word match, even if tied, rejected or out of order. Both lines must have at
least two tokens and 18 alphabetic characters each. Concatenate the tokens
and count single-character insertions, deletions and substitutions (Unicode
scalars). Divide the minimum count by the longer length. A pair must be each
other's nearest match across the whole page, at most 30% apart and at least
ten percentage points better than any alternative on both sides. Even short
or previously placed lines can veto a proposal. Discard proposals crossing a
retained word pair, then both sides of remaining crossings. These thresholds
are heuristics, not confidence estimates. Near-identical entries with distinct
years can be linked incorrectly. Verify the pixels before accepting any text.

`alignment.spelling` is `checked` or `limit`. Exceeding 33,554,432 edit-distance
cells discards the entire spelling pass, keeping word pairs. The implementation
skips pairs whose length difference already implies at least 40% distance.
A short or rewrapped line can remain unplaced even when correct. Above 512
nonblank lines, 2,048 words or 65,536 UTF-8 bytes on either side, `status:
limit` omits all pairings, not the original readings. No extra recognition,
replacement, confidence score or cloud request is involved.

### Possible local source windows

Some differences show an original-pixel crop between the two readings. Use
**Enlarge 2×** and scroll horizontally to inspect the handwriting, or follow
**Local evidence** to see the existing item's attempts and alternatives.
**Locate on source** still points to the broader band. Check that context:
a window can clip strokes, include nearby writing or show the wrong line.
It is not a box returned by the cloud reader.

`alignment.source_policy: local-window-v1` adds an optional `source_item_id`
to `different` lines only. Resolve the ID against `items` and its existing
source bounds. The suggestion uses **only local primary Vision text** to
choose a window, never the cloud string or alternatives. Candidate `text`
or `writing` items must have one line, be fully inside the band, at most
half its height and at least three times as wide as tall. Both local items
must be readable and free of sensitivity flags.

For each nonblank local line and eligible window, lowercase and concatenate
alphanumeric characters. Compare sets of four-character substrings. The score
is 2,000 times the shared count divided by the combined set sizes, rounded
down. Require at least ten distinct shared substrings, a score of 600 or
more and a lead of at least 120 over the runner-up in **both** directions.
Discard links with tied or reversed vertical centers. Even unpaired local
lines compete, so a cloud reading cannot break a tie. No window is required
for line comparison. `source_status: checked` does not guarantee a link;
`limit` omits all windows if eligible single-line text exceeds 65,536 UTF-8
bytes before geometry checks. No source fields are required when no windows
are available. This adds no OCR attempts, external requests or image files.

## Broker contract

The trusted executable must enforce the route, single submission, billing
and privacy policy itself. Its environment is cleared, working directory `/`,
only argument `--inkroute-cloud-page-v1`, stderr discarded. It runs as the
operator, **not sandboxed**. No inherited key, filename, original PNG stream,
local readings or reference text are in this protocol. A broker able to read
the operator's files is privileged even if the wire input is limited.

Read stdin to exact EOF. One compact UTF-8 JSON object, LF, then exactly
`width * height * 3` bytes of original, interleaved, top-to-bottom RGB8
(grayscale replicated), at most 4,194,304 pixels. Header fields:

- `version: 1`, `model: qwen/qwen4-max`, `provider: alibaba/us-east-1`;
- `width`, `height`, `rgb_sha256` (lowercase digest of just the pixel bytes);
- `prompt` (fixed literal whole-page transcription instructions),
  `max_tokens: 4096`, `max_cost_nanousd: 100000000`.

The broker must check the complete request and its own operator authorization
before sending. Encode metadata-free pixels, use the exact prompt, temperature
zero, reasoning disabled, JSON object with exactly one `text` string, and
reject truncated/refused responses. Pin the route, deny training/data
collection, disable fallback and retries. Recheck provider prices and terms,
reserve conservatively and durably against the per-request and cumulative
limits **before** sending, serialize concurrent reservations, and reconcile
charged amounts including failures. Leave unknowns reserved. Decline if not
able to enforce the limits. Provider unit prices and reply validation cannot
by themselves cap spend. Never include prompts, pixels, provider IDs, raw
logs or credentials in a receipt.

Write exactly one UTF-8 JSON object starting with `{`, at most 128 KiB,
then exit zero. No duplicate or extra fields. Example shape:

```json
{"version":1,"model":"qwen/qwen4-max","provider":"alibaba/us-east-1","request_sha256":"<lowercase SHA-256 of exact stdin bytes including header and LF>","mode":"simulation","cost_nanousd":0,"text":"Invented example"}
```

`text` is at most 64 KiB UTF-8, no control characters except tab, CR, LF.
`live` requires a confirmed positive integer cost in billionths of a US dollar
within the grant. `simulation` means no external submission or charge.
`declined` requires zero cost and empty text and is only for a known refusal
before submission. If uncertain, return no receipt and exit nonzero. A broker
receipt is a trusted statement, not a signed attestation. The request digest
binds the exact bytes, not freshness across identical invocations.

## Operator-side validation

The [offline protocol helpers](../adapters/cloud/protocol.py) and
[ledger transitions](../adapters/cloud/accounting.py) are reference code for
an operator building a standalone broker. **Neither module is an executable
broker**. They do not authorize processing, read a key, send HTTP requests,
open an account, lock files, or persist data. Do not dynamically import a
mutable checkout into a privileged worker. Pin and review the complete
operator installation, including its interpreter and dependencies.

1. `read_frame` validates the exact header and body, including the fixed
   prompt, and returns the request binding and image. Independently check
   authorization for the exact pixels, dimensions and route. `payload`
   re-encodes only the pixel array. The request requires data collection
   denied and uses price ceilings of USD 1.50 input and 4.50 output per
   million, with no separate image/request charge. `check_catalog` rejects
   unreviewed prices, ambiguous endpoints and unavailable capabilities.
2. `available` checks a separate non-management, non-resetting key with a
   positive limit no higher than USD 0.10 including BYOK usage. Operator
   policy must also verify sufficient remaining funds. The trial installation
   required USD 0.079872 (32,768 planned input tokens with 1.25× cache-write
   allowance plus 4,096 output tokens). This is not a hard token bound or
   a guarantee of provider enforcement. Neither the presence of a key nor
   these checks grant permission to export a document.
3. Under an exclusive lock, replay the complete private journal with
   `Ledger.apply`, account for all other historical commitments, then
   **durably append** the record from `Ledger.reserve` before any submission.
   That reserves the full USD 0.10 against the USD 10 experiment limit.
   Reject duplicate bindings, unreadable or partial records and any pending
   reservation. A new binding is not proof that a page was never sent.
4. Call `generation` on the response **before** parsing the reading. Persist
   the identifier privately for reconciliation only, and append `observed`
   with the charge. Check the separate generation metadata via `check_charge`
   before appending `billed` and releasing the unused balance. A metadata
   lookup is not permission to repeat inference. Missing, mismatched or
   unrepresentable costs leave the full reservation pending. There is no
   automatic expiry or release event. A crash without a recoverable identifier
   requires manual investigation.
5. Only after settlement, use `reading` and `receipt` for the live result.
   Invalid JSON, refusal, truncation or a missing reading must not erase a
   charge. Even a reconciled bill can correspond to an `unconfirmed` CLI
   result. Do not return provider errors as transcription candidates.

## Network-free test

From the repository root, run synthetic CLI comparisons with a disposable
stub, no personal files, provider access or account required:

```sh
nix develop --command cargo test --locked --all-features \
  --manifest-path tools/inkroute/Cargo.toml --lib --bin inkroute -- \
  alignment::tests alignment::spelling::tests alignment::windows draft_cli::review::
python3 -B -m unittest evaluation.test_alignment_audit evaluation.test_window_audit
INKROUTE_DRAFT_BIN="$(nix build --no-link --print-out-paths .#draft)/bin/inkroute" \
  nix develop .#document --command python3 -B -m unittest -k cloud \
    evaluation.test_transcribe adapters.cloud.test_protocol
```
