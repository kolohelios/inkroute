"""One already-localized, upright line. No segmentation or model discovery."""

from collections.abc import Mapping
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
MAX_REPLY = 65536
MAX_EVIDENCE_STEPS = 384
MAX_NONBLANK = 16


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
    return _recognize(model, width, height, pixels, evidence=False)


def recognize_evidence(model, width, height, pixels):
    return _recognize(model, width, height, pixels, evidence=True)


def _recognize(model, width, height, pixels, *, evidence):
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
        return ("", None) if evidence else ""
    # Match Kraken's transform for an already extracted baseline line. Do not
    # fabricate a page segmentation or run a second baseline normalizer.
    transform = ImageInputTransforms(1, 120, 0, 1, (16, 0), valid_norm=False)
    with torch.inference_mode():
        text, = net.predict_string(transform(image).unsqueeze(0))
    if not isinstance(text, str):
        raise ValueError
    return (text, net) if evidence else text


def _scalar_labels(codec):
    labels = getattr(codec, "l2c_single", None)
    if not isinstance(labels, Mapping):
        return None
    scalars = {}
    for label, char in labels.items():
        if type(label) is not int or label <= 0 or not isinstance(char, str) or len(char) != 1:
            return None
        scalar = ord(char)
        if scalar == 0 or 0xD800 <= scalar <= 0xDFFF:
            return None
        scalars[label] = scalar
    if len(set(scalars.values())) != len(scalars):
        return None
    # The single-label view can omit multi-label entries or hide collisions.
    full = getattr(codec, "c2l", None)
    if full is not None and (not isinstance(full, Mapping) or len(full) != len(labels)
                             or any(full.get(char) not in ([label], (label,))
                                    for label, char in labels.items())):
        return None
    return scalars


def _encode_evidence(text, net):
    greedy = text.encode("utf-8")
    # Account for the entire header before packing the u16 string length.
    if len(greedy) + 9 > MAX_REPLY:
        return None
    prefix = struct.pack(">4sH", b"CTC1", len(greedy)) + greedy
    no_evidence = b"\x00\x00\x00"
    if not text:
        return prefix + no_evidence
    labels = _scalar_labels(net.codec)
    if labels is None:
        return prefix + no_evidence

    # Kraken stores the softmax emissions from predict_string as classes x steps.
    rows = net.outputs[0].T
    steps, classes = rows.shape
    if steps <= 0 or classes <= 0:
        raise ValueError
    if steps > MAX_EVIDENCE_STEPS:
        return prefix + no_evidence
    if len(labels) != classes - 1 or any(label >= classes for label in labels):
        raise ValueError
    count = 1 + min(MAX_NONBLANK, classes - 1)
    if len(prefix) + 3 + steps * count * 8 > MAX_REPLY:
        return None

    data = bytearray(prefix)
    data.extend(struct.pack(">HB", steps, count))
    if len(rows) != steps:
        raise ValueError
    for row in rows:
        if len(row) != classes or not all(0.0 <= score <= 1.0 for score in row):
            raise ValueError
        scores = [float(score) for score in row]
        if abs(sum(scores) - 1.0) > 1e-4:
            raise ValueError
        top = sorted(range(1, classes), key=lambda label: (-scores[label], label))
        data.extend(struct.pack(">If", 0, scores[0]))
        for label in top[:MAX_NONBLANK]:
            data.extend(struct.pack(">If", labels[label], scores[label]))
    return data


def run(stream, output):
    return _run(stream, output, evidence=False)


def run_evidence(stream, output):
    return _run(stream, output, evidence=True)


def _run(stream, output, *, evidence):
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
        if evidence:
            text, net = recognize_evidence(model, *line)
        else:
            text = recognize(model, *line)
    except ImportError:
        return 3
    if evidence:
        try:
            data = _encode_evidence(text, net)
        except (AttributeError, IndexError, TypeError, ValueError, OverflowError):
            return 1
    else:
        data = json.dumps({"version": 1, "text": text}, ensure_ascii=False).encode()
    if data is None or len(data) > MAX_REPLY:
        return 4
    output.write(data)
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--inkroute-worker-v1"]:
        entry = run
    elif sys.argv[1:] == ["--inkroute-revcity-evidence-v1"]:
        entry = run_evidence
    else:
        sys.exit(2)
    try:
        # Native dependencies can print diagnostics directly to fd 1. Reserve a
        # separate descriptor for the one protocol response before importing them.
        with os.fdopen(os.dup(1), "wb") as output:
            os.dup2(2, 1)
            status = entry(sys.stdin.buffer, output)
    except Exception:
        status = 1
    sys.exit(status)
