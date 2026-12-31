# Inspect RevCity alternatives for one synthetic line

From the repository root, with just Python 3:

```sh
python3 -B -m evaluation.alternatives
```

This displays a [recording](alternatives.json), **not new inference**. The
input is [E16's synthetic cursive line](jev_fixtures.py) `cursive_river`.
The reference is `The river`. The old and new worker paths both read
`The niver`. Neither receives the reference. The new path keeps that original
reading even when a better candidate is available.

| Evidence from this run | First | Second |
| --- | --- | --- |
| Emission at step 20 | `n` 0.89683 | `r` 0.08069 |
| Second word, summed across compatible lines | `niver` 0.84638 | `river` 0.07615 |
| Complete line | `The niver` 0.83889 | `The river` 0.07548 |

The wrong character had the strongest emission. None of these scores is a
probability that the reading is correct. The blank is a CTC alignment symbol,
not evidence that a field is empty. This example was selected because of a
known error; one recovered alternative is **not** an accuracy improvement.

## Run the real worker (optional, native Apple Silicon)

Follow [RevCity provisioning and verification](../adapters/revcity/README.md)
for a **separate** runtime with the matching updated `worker.py`. Do not copy
individual files over an existing trusted installation or automatically
accept a new pin on mismatch. Use the previously verified physical runtime
path and its independently recorded `INKROUTE_REVCITY_PIN`.

```sh
bash evaluation/alternatives.sh "$runtime"
```

Requires cached Nix inputs, Cargo dependencies, and the externally provisioned
model. It builds a Rust example and generates the fixed 384×88 synthetic crop.
The example checks the raw raster digest before dispatch. No page path, private
input, cloud route or model download. A successful run prints JSON including
the runtime pin. The recording omits this installation-specific field. A pin
failure withholds the report; do not retry with a different worker.

## How to read the report

- `text` is the unmodified greedy string. `review_required` is true and
  `calibrated` is false. `alternatives: null` means evidence was unavailable,
  **not** that the text was unambiguous. An empty reading remains empty.
- `characters` lists each greedy Unicode scalar, its half-open model-step
  interval, its peak emission, blank and up to five competing nonblank
  emissions at that same step. These are neither grapheme clusters nor image
  boxes. Some competing alignments insert or delete characters altogether.
- CTC prefix search tracks separate masses for paths ending with blank and
  nonblank. Each step keeps at most 512 collapsed prefixes after combining
  paths. Identical consecutive symbols collapse unless separated by a blank.
  `lines` shows the first five retained sequences by descending mass; exact
  ties break lexically. No dictionary, expected names, spelling correction or
  other worker's readings influence the search.
- `words` uses the original string's half-open **UTF-8 byte offsets**. Split
  by Unicode whitespace without changing punctuation, case or spelling. Only
  lines with the same token count contribute, by ordinal position. Equal
  counts do not prove correct alignment. The five most massive candidates
  are shown; the original word and its mass are also recorded independently.
  Do not concatenate marginal winners into a line that was never observed.
- The search trims tiny floating-point excess above unit mass per step;
  it never scales up scores to compensate for label or beam pruning. `retained_mass` sums
  surviving line scores; `incompatible_word_count_mass` is the portion not
  used for words. For each word, candidate masses plus `omitted_mass` sum to
  the compatible mass, up to rounding. `greedy_mass` is a lookup, **not** an
  additional term. Absence from a truncated beam does not rule out a reading.

The [Rust grant and wire contract](../tools/inkroute/RECOGNITION.md#single-line-revcity-evidence-local-recognition)
are experimental. Nothing here changes `plan`, ordinary `draft` or which
worker reads a region. Next measure top-k recall, missing alternatives and
correction time on independent lines, especially split and joined words.
