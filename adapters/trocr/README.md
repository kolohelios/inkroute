# TrOCR small handwritten · optional local second opinion

For the separate historical English reader, see [APS TrOCR](APS.md).

This is an experimental reader for **already localized, disputed cursive
lines**, not a general OCR engine or a blank detector. On invented controls it
returned text even on plain white paper. Use the [page policy](../../consumer/TRANSCRIBE.md#handwriting-second-opinions)
and inspect original pixels. The default package does not contain weights,
ONNX Runtime or an automatic installer. No model, download or inference in CI.

## Trusted installation (Apple Silicon, macOS 14+, CPython 3.11)

The separately acquired [Xenova quantized conversion](https://huggingface.co/Xenova/trocr-small-handwritten/tree/02bea33ca09a70e2e2d91140a7e6e1a729606a5b)
of [Microsoft TrOCR small handwritten](https://huggingface.co/microsoft/trocr-small-handwritten)
is labeled MIT. The original model is fine-tuned on IAM handwriting, not a
validated model of historical documents. Check provenance, licenses and
suitability before obtaining dependencies. Use only the exact files below;
no remote code, deserialization of Python models or model discovery. The
three SHA-256 digests are fixed in [worker.py](worker.py). The
[wheel hashes](macos-arm64.txt) are for arm64 Python 3.11, not source builds.

The next block needs network access **only for provisioning**, not to run a
page. From the repository root in `nix develop .#revcity`, use a new, trusted,
private, nonsynced directory outside any checkout. Use a physical absolute
path (not `/tmp` on macOS). Review the installation before recording its pin.

```sh
set -eu
umask 077
install_root=$(mktemp -d /private/tmp/ink-trocr.XXXXXXXX)
rt="$install_root/runtime"
mkdir "$rt"
python3.11 -m venv "$install_root/setup"
"$install_root/setup/bin/python" -Im pip --isolated install --no-compile \
  --only-binary=:all: --require-hashes --target "$rt/deps" \
  -r adapters/trocr/macos-arm64.txt
base=https://huggingface.co/Xenova/trocr-small-handwritten/resolve/02bea33ca09a70e2e2d91140a7e6e1a729606a5b
for asset in onnx/encoder_model_quantized.onnx onnx/decoder_model_quantized.onnx tokenizer.json; do
  curl --proto '=https' --proto-redir '=https' -fsSL --max-filesize 41000000 \
    "$base/$asset" -o "$rt/${asset##*/}"
done
python3.11 -IBS adapters/trocr/worker.py --inspect "$rt"
```

Record the digest independently, outside the runtime tree. `--inspect` reads
the tree twice. The pin binds sorted relative paths, entry types and regular
file contents. It rejects extra root entries, special files, links, oversized
trees and model drift. It does not authenticate the initial dependency set,
file modes, OS, packaged interpreter or worker. Do not repin to clear a failure.
Do not use an installation that other processes can change.

```sh
# Use the independently recorded pin, not fresh inspection output.
python3.11 -IBS adapters/trocr/worker.py --verify "$rt" "${PIN:?set the recorded digest}"
export INKROUTE_TROCR="$rt" INKROUTE_TROCR_PIN="$PIN"
# Continue with the usual installed Vision reader and packaged inkroute transcribe.
```

Set both variables only for authorized runs. Unset both to disable. The Rust
host verifies the tree before primary execution. A supervised child receives
one existing grayscale INK1 frame, never the input path, draft or other
readers' output. It verifies before third-party imports and after inference.
The host clears the environment, uses isolated Python without site or bytecode
writes, and applies `sandbox-exec` network, fork and file-write denials. The
profile does **not** deny unrelated file reads. Thread counts are not hard CPU
or memory limits. The 20-second attempt timeout and process-group cleanup are
cooperative host controls. The system sandbox is deprecated. These measures
assume trusted, quiescent local installations, not safe execution of untrusted
packages or qualification for supported private deployment.

Greedy decoding uses the pinned RGB bicubic 384×384 preprocessing, CPU
encoder/decoder, start and end token 2, and a 48-step limit. A missing end
token is a failed reading, not an accepted prefix. A verified inference error
leaves a failed attempt; transport, integrity or authorization loss withholds
the bundle. No language correction, score calibration or winner selection.

## Checks

`python3.11 -B adapters/trocr/test_worker.py` uses only the standard library.
For the [E34](../../docs/research/experiment-log.md#e34--handwriting-second-opinions)
page comparison, install the draft package and Vision as in the root README.
Start without either optional reader, repeat with TrOCR, then with TrOCR and
RevCity. Run the following from the checkout with each configuration. These
are invented synthetic cases only; the scoring code reads references after
execution. A missing or extra line fails the count check rather than shifting
subsequent references silently. Inspect alignment visually before interpreting
counts. Compare the same source hashes, Vision attempts and `transcription.txt`
across runs. Do not run readers concurrently.

```sh
export RUN=$(mktemp -d /private/tmp/ink-trocr-eval.XXXXXXXX)
nix develop .#document --command python3 -B - <<'PY'
import collections, json, os, re, subprocess
from pathlib import Path
from evaluation.pen_fixtures import pen_pages
from evaluation.cursive import cursive_page
from evaluation.page_fixtures import pages
from evaluation.metrics import edits
out = Path(os.environ['RUN'])
counts = collections.Counter()
for key, image, lines, *_ in [*pen_pages(), cursive_page(), *pages(native=True)]:
    path = out / (key + '.png')
    image.save(path)
    subprocess.run(['inkroute', 'transcribe', path], check=True)
    report = json.loads((path.with_suffix('.inkroute') / 'extraction.json').read_bytes())
    print(key, report['recovery']['attempts'])
    if not (key.startswith('pen_') or key == 'cursive_letter'):
        continue  # other five pages are routing controls
    items = [i for i in report['items'] if i['role'] == 'text']
    for i, ref in zip(items, lines, strict=True):
        expected = ref['text']
        v = i['attempts'][0]['text'] or ''
        counts['lines'] += 1
        counts['primary_exact'] += v == expected
        for a in i.get('recovery', {}).get('attempts', []):
            if a['engine'] != 'trocr_small_handwritten':
                continue
            assert a['frame_sha256'] == i['attempts'][0]['frame_sha256']
            counts[a['status']] += 1
            t = a['text'] or ''
            counts['new_exact'] += t == expected and v != expected
            counts['characters'] += len(expected)
            counts['vision_edits'] += edits(expected, v)
            counts['trocr_edits'] += edits(expected, t)
            w, x, y = [re.findall('[A-Za-z0-9]+', s) for s in (expected, v, t)]
            counts['words'] += len(w)
            counts['vision_word_edits'] += edits(w, x)
            counts['trocr_word_edits'] += edits(w, y)
            if len(w) == len(x) == len(y):
                for target, first, other in zip(w, x, y):
                    counts['alternative_correct_only'] += first != target == other
                    counts['vision_correct_only'] += first == target != other
            else:
                counts['unequal_counts'] += 1
print(counts)
PY
```

The earlier crop diagnostic used the generated reference rectangles (not the
page router), with either 12 white pixels per side or none. Negative inputs
were 400×88 white grayscale, alone or with a horizontal rule, a diagonal X or
an empty rectangular outline. Those bypassed the admission test deliberately;
never use the model alone to decide whether text exists.
