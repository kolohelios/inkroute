"""Offline APS TrOCR batch worker; launch with trusted Python 3.11 -IBS."""

from contextlib import redirect_stdout
from importlib import metadata, util
import json
import os
import struct
import sys
import tempfile


_spec = util.spec_from_file_location(
    "_inkroute_trocr_worker", os.path.join(os.path.dirname(os.path.realpath(__file__)), "worker.py")
)
worker = util.module_from_spec(_spec)
_spec.loader.exec_module(worker)

ASSETS = {
    "generation_config.json": "b081ca8aa658d4c738fc4a49da7ebf73bb69f8a2365917e9dedb0d90dfcd239a",
    "tokenizer_config.json": "badcc9c1b7e1cb706aa3c3a48304846e2152d9542e709d0dab7f3ba8d9d20505",
    "processor_config.json": "f08dec04ab7e3e4e9df1621e2afa02501122891441ba41e406bda472558f9962",
    "config.json": "226975bf26a7cad9e3d622b243fac5660f8ac1376354140dd8c75bc758d3af84",
    "tokenizer.json": "dd6783fd244855ae8bdd72562fc7b93d61c97d6333c9bd4dd1dee46682d28c1f",
    "model.safetensors": "8417f851174d4e7e1942ef88b73efc8ee98d43406c6ee359bbe6b366e67b95a3",
}
DOMAIN = b"inkroute-trocr-aps-tree-v1\0"
MODEL_BYTES = 1_335_747_032
# Direct inference dependencies; the tree pin also binds all transitive files.
VERSIONS = {
    "torch": "2.9.1",
    "transformers": "5.5.0",
    "tokenizers": "0.22.2",
    "safetensors": "0.8.0",
    "numpy": "2.2.6",
    "pillow": "11.3.0",
}


def tree_options():
    return dict(assets=ASSETS, domain=DOMAIN, root_file_limits={"model.safetensors": MODEL_BYTES})


def read_batch(stream):
    header = stream.read(8)
    if len(header) != 8:
        raise ValueError("short APS header")
    magic, count = struct.unpack(">4sI", header)
    if magic != b"APS1" or not 1 <= count <= 12:
        raise ValueError("invalid APS header")
    remaining = worker.MAX_PIXELS
    crops = []
    for _ in range(count):
        crop = worker.read_crop(stream, require_eof=False, remaining_pixels=remaining)
        remaining -= len(crop[2])
        crops.append(crop)
    if stream.read(1):
        raise ValueError("trailing APS data")
    return crops


def load(runtime):
    scratch = os.environ["INKROUTE_SCRATCH"]
    if not os.path.isabs(scratch):
        raise ValueError("scratch must be absolute")
    scratch = os.path.realpath(scratch, strict=True)
    if not os.path.isdir(scratch) or os.path.commonpath((scratch, runtime)) == runtime:
        raise ValueError("scratch must be a directory outside the runtime")
    os.umask(0o077)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      TOKENIZERS_PARALLELISM="false", HF_HUB_DISABLE_PROGRESS_BARS="1",
                      OMP_NUM_THREADS="4", OPENBLAS_NUM_THREADS="1")
    for key in ("TMPDIR", "TMP", "TEMP", "XDG_CACHE_HOME", "HF_HOME", "HF_HUB_CACHE",
                "HF_ASSETS_CACHE", "HF_XET_CACHE", "HF_MODULES_CACHE", "HUGGINGFACE_HUB_CACHE",
                "TORCH_HOME", "TORCHINDUCTOR_CACHE_DIR", "TRITON_CACHE_DIR"):
        os.environ[key] = scratch
    for key in ("TRANSFORMERS_CACHE", "PYTORCH_TRANSFORMERS_CACHE", "PYTORCH_PRETRAINED_BERT_CACHE"):
        os.environ.pop(key, None)
    tempfile.tempdir = scratch

    deps = os.path.join(runtime, "deps")
    for name, version in VERSIONS.items():
        if [dist.version for dist in metadata.distributions(name=name, path=[deps])] != [version]:
            raise worker.IntegrityError("unexpected APS dependency version")
    sys.path.append(deps)
    import numpy as np
    import torch
    from PIL import Image
    from tokenizers import Tokenizer
    from transformers import VisionEncoderDecoderModel

    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    tokenizer = Tokenizer.from_file(os.path.join(runtime, "tokenizer.json"))
    model, info = VisionEncoderDecoderModel.from_pretrained(
        runtime, local_files_only=True, trust_remote_code=False, use_safetensors=True,
        output_loading_info=True,
    )
    if any(info.get(key) for key in ("missing_keys", "mismatched_keys", "unexpected_keys", "error_msgs")):
        raise ValueError("inexact APS weight load")
    model.to("cpu").eval()

    def generate(crops):
        with torch.inference_mode():
            images = (Image.frombytes("L", (w, h), pixels).convert("RGB") for w, h, pixels in crops)
            a = np.stack([np.asarray(img.resize((384, 384), Image.Resampling.BILINEAR), dtype=np.float32)
                          / 127.5 - 1 for img in images])
            pixels = torch.from_numpy(a.transpose(0, 3, 1, 2).copy())
            return model.generate(pixels, do_sample=False, use_cache=True).tolist()

    return generate, tokenizer


def recognize(runtime, crops):
    generate, tokenizer = load(runtime)
    readings = []
    for start in range(0, len(crops), 4):
        group = crops[start:start + 4]
        try:
            rows = generate(group)
            if len(rows) != len(group):
                raise ValueError("unexpected generation count")
        except worker.IntegrityError:
            raise
        except Exception:
            readings.extend([None] * len(group))
            continue
        for ids in rows:
            text = None
            try:
                if 2 in ids[1:]:
                    text = tokenizer.decode(ids, skip_special_tokens=True)
                    if not isinstance(text, str):
                        text = None
            except worker.IntegrityError:
                raise
            except Exception:
                pass
            readings.append(text)
    return readings


def main(args):
    options = tree_options()
    try:
        if len(args) == 2 and args[0] == "--inspect":
            pin = worker.tree_pin(args[1], **options)
            worker.verify(args[1], pin, **options)
            print(pin)
        elif len(args) == 3 and args[0] == "--verify":
            worker.verify(args[1], args[2], **options)
        elif len(args) == 2 and not args[0].startswith("--"):
            runtime, pin = args
            worker.verify(runtime, pin, **options)
            crops = read_batch(sys.stdin.buffer)
            try:
                with redirect_stdout(sys.stderr):
                    texts = recognize(runtime, crops)
            except worker.IntegrityError:
                raise
            except Exception:
                texts = [None] * len(crops)
            worker.verify(runtime, pin, **options)
            print(json.dumps({"version": 1, "readings": [{"text": text} for text in texts]},
                             separators=(",", ":")))
        else:
            return 1
    except worker.IntegrityError:
        return 3
    except Exception:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
