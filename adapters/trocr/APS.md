# Historical English lines · optional offline APS TrOCR

The American Philosophical Society's [18th-century English OBB model](https://huggingface.co/american-philosophical-society/trocr-18th-c-english-obb/tree/2209e51ef06567495fbce78bf1c294d3a91ac8b1)
(MIT per model card) fine-tunes Microsoft TrOCR base handwritten on oriented
line boxes from the [Revolutionary City Corpus](https://zenodo.org/records/15776323).
It does not detect lines. It can invent dates, words and numbers even on
white paper, rules, marks and boxes. See [page policy](../../consumer/TRANSCRIBE.md#historical-english-comparisons)
and [E36](../../docs/research/experiment-log.md#e36--historical-english-line-comparisons).
No weights or third-party inference packages ship with Inkroute.

## Provision separately

Use a trusted Apple Silicon Mac, CPython 3.11 (as in `nix develop .#revcity`),
a private nonsynced directory outside the checkout and several GiB of free
space. Check provenance, terms and suitability first. This step uses the
network, not page execution. The [wheel lock](aps-macos-arm64.txt) and the
six SHA-256 digests in [aps.py](aps.py) bind the tested files. Do not use
source distributions, Python checkpoint files or repository model code.

```sh
set -eu
umask 077
base=$(mktemp -d /private/tmp/ink-aps.XXXXXXXX)
rt="$base/runtime"
mkdir "$rt"
python3.11 -m venv "$base/setup"
"$base/setup/bin/python" -Im pip --isolated install --no-compile \
  --only-binary=:all: --require-hashes --target "$rt/deps" \
  -r adapters/trocr/aps-macos-arm64.txt
url=https://huggingface.co/american-philosophical-society/trocr-18th-c-english-obb/resolve/2209e51ef06567495fbce78bf1c294d3a91ac8b1
for name in config.json processor_config.json generation_config.json tokenizer.json tokenizer_config.json model.safetensors; do
  curl --proto '=https' --proto-redir '=https' -fsSL --max-filesize 1335747032 \
    "$url/$name" -o "$rt/$name"
done
python3.11 -IBS adapters/trocr/aps.py --inspect "$rt"
```

Independently record the inspected SHA-256 outside the tree. Do not repin
on failure. Keep the runtime immutable during execution. Only the pinned
root `model.safetensors` may exceed 512 MiB (1,335,747,032 bytes); the
2 GiB total, 32,768 entries and link exclusions still apply. The tree digest
uses a distinct APS domain. It does not authenticate the original install.

```sh
python3.11 -IBS adapters/trocr/aps.py --verify "$rt" "${APS_PIN:?set recorded digest}"
# With the installed Vision worker and .#draft package, for an authorized page:
INKROUTE_APS="$rt" INKROUTE_APS_PIN="$APS_PIN" inkroute transcribe document.png
```

## Execution and limits

The host verifies the installation before primary execution. A single child
receives `APS1`, a big-endian u32 count and 1–12 ordinary `INK1` frames
(4,194,304 pixels total). No paths to pages, transcript, previous readings
or prompts. It verifies before dependency imports and after inference. It
loads local safetensors only, on CPU. Grayscale becomes RGB, bilinear 384²,
float32 divided by 127.5 minus one. Groups of four use deterministic beam
search (four beams, maximum length 128, no repeated trigram, length penalty
2, early stopping, start/end 2, key/value cache enabled). Missing end token
or ordinary inference error yields explicit `null` in the corresponding
ordered `{text: ...}` entry of `{version: 1, readings: [...]}`. No retries.
A broken envelope, bad pin, nonzero exit or lost authority withholds the page.

The host clears the environment and uses `-IBS`. `sandbox-exec` denies
network, forks and file writes except in a host-created private scratch
directory for temporary files and caches. It is deprecated and does **not**
block unrelated reads or secure hostile dependencies. The batch has a
55-second host timeout and 64 KiB reply cap within the existing page limits.
Neither timeout nor thread settings are hard memory/CPU quotas. As with the
[small reader](README.md), this is experimental, not qualified private
deployment. `python3.11 -B adapters/trocr/test_aps.py` needs no weights.
