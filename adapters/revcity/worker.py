"""One already-localized, upright line. No segmentation or model discovery."""

import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import struct
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
MODEL = "revcity_july_2025.mlmodel"
SIZE = 16_156_526
SHA256 = "b8553455110cc5b4ed871655ea3f1637030423c2a2b7c4c001b3b37a00c72f4b"
MAX_PIXELS = 4 * 1024 * 1024


def read_line(stream):
    header = stream.read(12)
    if len(header) != 12:
        raise ValueError
    magic, width, height = struct.unpack(">4sII", header)
    # The model resizes to height 120. Bound the resulting sequence too:
    # a pixel-count limit alone would allow a 4-million-by-1 input.
    if (magic != b"INK1" or not width or not height
            or width * height > MAX_PIXELS or width > 64 * height):
        raise ValueError
    pixels = stream.read(width * height + 1)
    if len(pixels) != width * height:
        raise ValueError
    return width, height, pixels


def verified_weights(path):
    with path.open("rb") as source:
        data = source.read(SIZE + 1)
    if len(data) != SIZE or hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError


def check_runtime():
    if sys.version_info[:2] != (3, 11) or sys.platform != "darwin" or os.uname().machine != "arm64":
        raise ValueError
    for line in (ROOT / "macos-arm64.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            name, version = line.split()[0].split("==")
            if importlib.metadata.version(name) != version:
                raise ValueError


def recognize(model, width, height, pixels):
    # Torchvision imports Dynamo even for eager inference. Point the unused
    # compiler cache at existing read-only scratch to avoid a writable temp probe.
    os.environ["TORCHINDUCTOR_CACHE_DIR"] = str(model.parent)
    # TorchMetrics asks for a temp path at import. Avoid tempfile's writable
    # directory search; Seatbelt still denies any actual file creation.
    tempfile.tempdir = str(model.parent)
    import torch
    from PIL import Image
    from kraken.lib.dataset import ImageInputTransforms
    from kraken.lib.models import load_any

    torch.set_num_threads(1)
    net = load_any(str(model), device="cpu")
    if tuple(net.nn.input) != (1, 1, 120, 0) or net.seg_type != "baselines":
        raise ValueError
    image = Image.frombytes("L", (width, height), pixels)
    if image.getextrema() == (255, 255):
        return ""
    # Match Kraken's transform for an already extracted baseline line. Do not
    # fabricate a page segmentation or run a second baseline normalizer.
    transform = ImageInputTransforms(1, 120, 0, 1, (16, 0), valid_norm=False)
    with torch.inference_mode():
        text, = net.predict_string(transform(image).unsqueeze(0))
    if not isinstance(text, str):
        raise ValueError
    return text


def run(stream, output):
    try:
        line = read_line(stream)
    except ValueError:
        return 2
    try:
        # The guard stages this private copy before starting the read-only worker.
        model = Path.cwd() / MODEL
        verified_weights(model)
        check_runtime()
    except (OSError, ValueError, importlib.metadata.PackageNotFoundError):
        return 3
    try:
        text = recognize(model, *line)
    except ImportError:
        return 3
    data = json.dumps({"version": 1, "text": text}, ensure_ascii=False).encode()
    if len(data) > 65536:
        return 4
    output.write(data)
    return 0


if __name__ == "__main__":
    if sys.argv[1:] != ["--inkroute-worker-v1"]:
        sys.exit(2)
    try:
        # Native dependencies can print diagnostics directly to fd 1. Reserve a
        # separate descriptor for the one protocol response before importing them.
        with os.fdopen(os.dup(1), "wb") as output:
            os.dup2(2, 1)
            status = run(sys.stdin.buffer, output)
    except Exception:
        status = 1
    sys.exit(status)
