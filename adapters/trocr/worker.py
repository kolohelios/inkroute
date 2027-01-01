"""Offline TrOCR worker for a quiescent, trusted runtime installation.

Tree pin v1: SHA-256 of b'inkroute-trocr-tree-v1\\0' followed by preorder
records, sorting siblings by filesystem name bytes. Each record has type
(D/F), u32be path length, and root-relative path bytes (slash separated).
File records append the raw SHA-256 digest of the contents.
"""

import hashlib
import json
import os
import stat
import struct
import sys


ASSETS = {
    "encoder_model_quantized.onnx": "2f29edbd925f8a49c9c7d1349895f960cf09d2efdc76fe23f957048d476e0d03",
    "decoder_model_quantized.onnx": "40166e4f975b3cecd24bb422db80eb06912777c8e8a56ab44f6bd771ec5df553",
    "tokenizer.json": "68bcb5468c854362a615f3d2ff6a5e4091a85f4c8198993ed9a30afe0b143737",
}
MAX_ENTRIES = 32768
MAX_DEPTH = 32
MAX_FILE_BYTES = 512 * 1024**2
MAX_TREE_BYTES = 2 * 1024**3
MAX_PIXELS = 4194304


class IntegrityError(Exception):
    pass


def file_digest(path, size):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while size:
            chunk = stream.read(min(size, 1024**2))
            if not chunk:
                raise IntegrityError("short runtime file")
            size -= len(chunk)
            digest.update(chunk)
        if stream.read(1):
            raise IntegrityError("oversized runtime file")
    return digest.digest()


def tree_pin(runtime, *, assets=ASSETS, domain=b"inkroute-trocr-tree-v1\0",
             root_file_limits=None):
    digest = hashlib.sha256(domain)
    root_file_limits = root_file_limits or {}
    count = total = 0

    def visit(path, prefix=b"", depth=0):
        nonlocal count, total
        if depth > MAX_DEPTH:
            raise IntegrityError("runtime nesting limit")
        entries = []
        with os.scandir(path) as scan:
            for entry in scan:
                count += 1
                if count > MAX_ENTRIES:
                    raise IntegrityError("runtime entry limit")
                entries.append((os.fsencode(entry.name), entry))
        if not prefix and {entry.name for _, entry in entries} != assets.keys() | {"deps"}:
            raise IntegrityError("unexpected runtime layout")
        for name, entry in sorted(entries):
            info = entry.stat(follow_symlinks=False)
            directory = stat.S_ISDIR(info.st_mode)
            if not prefix and directory != (entry.name == "deps"):
                raise IntegrityError("unexpected runtime entry type")
            relative = prefix + name
            digest.update((b"D" if directory else b"F") + struct.pack(">I", len(relative)) + relative)
            if directory:
                visit(entry.path, relative + b"/", depth + 1)
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise IntegrityError("runtime contains a link or special file")
            total += info.st_size
            limit = MAX_FILE_BYTES if prefix else root_file_limits.get(entry.name, MAX_FILE_BYTES)
            if info.st_size > limit or total > MAX_TREE_BYTES:
                raise IntegrityError("runtime byte limit")
            content = file_digest(entry.path, info.st_size)
            if not prefix and content.hex() != assets[entry.name]:
                raise IntegrityError("asset digest mismatch")
            digest.update(content)

    try:
        if (not runtime.startswith("/") or os.path.realpath(runtime, strict=True) != runtime
                or not stat.S_ISDIR(os.lstat(runtime).st_mode)):
            raise IntegrityError("runtime path must be absolute and physically canonical")
        visit(runtime)
    except (OSError, ValueError) as error:
        raise IntegrityError("cannot read runtime") from error
    return digest.hexdigest()


def verify(runtime, pin, **tree_options):
    if len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin):
        raise IntegrityError("invalid pin")
    if tree_pin(runtime, **tree_options) != pin:
        raise IntegrityError("runtime pin mismatch")


def read_crop(stream, *, require_eof=True, remaining_pixels=None):
    header = stream.read(12)
    if len(header) != 12:
        raise ValueError("short crop header")
    magic, width, height = struct.unpack(">4sII", header)
    size = width * height
    if magic != b"INK1" or not 0 < height <= width <= 16 * height or size > MAX_PIXELS:
        raise ValueError("invalid crop header")
    if remaining_pixels is not None and size > remaining_pixels:
        raise ValueError("crop batch pixel limit")
    pixels = stream.read(size)
    if len(pixels) != size or (require_eof and stream.read(1)):
        raise ValueError("incorrect crop length")
    return width, height, pixels


def decode(decoder, hidden, vocab, np):
    ids = [2]
    pieces = []
    for _ in range(48):
        logits = decoder.run(["logits"], {
            "encoder_hidden_states": hidden,
            "input_ids": np.array([ids], dtype=np.int64),
        })[0][0, -1]
        if logits.ndim != 1 or not logits.size or not np.isfinite(logits).all():
            raise ValueError("invalid decoder logits")
        token = int(logits.argmax())
        if token == 2:
            return "".join(pieces).replace("\u2581", " ").removeprefix(" ")
        if token not in (0, 1):
            entry = vocab[token]
            if not isinstance(entry, list) or not entry or not isinstance(entry[0], str):
                raise ValueError("invalid vocabulary entry")
            pieces.append(entry[0])
        ids.append(token)
    raise ValueError("decoder did not reach EOS")


def recognize(runtime, crop):
    sys.path.append(os.path.join(runtime, "deps"))
    import numpy as np
    import onnxruntime as ort
    from PIL import Image

    if ort.__version__ != "1.22.1":
        raise ValueError("unexpected ONNX Runtime version")
    width, height, pixels = crop
    image = Image.frombytes("L", (width, height), pixels).convert("RGB")
    image = image.resize((384, 384), Image.Resampling.BICUBIC)
    a = (np.asarray(image, dtype=np.float32) / 127.5 - 1).transpose(2, 0, 1)[None]
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1

    def session(name):
        return ort.InferenceSession(os.path.join(runtime, name), sess_options=options,
                                    providers=["CPUExecutionProvider"])

    encoder = session("encoder_model_quantized.onnx")
    h = encoder.run(["last_hidden_state"], {"pixel_values": a})[0]
    decoder = session("decoder_model_quantized.onnx")
    with open(os.path.join(runtime, "tokenizer.json"), encoding="utf-8") as stream:
        vocab = json.load(stream)["model"]["vocab"]
    if not isinstance(vocab, list):
        raise ValueError("invalid vocabulary")
    return decode(decoder, h, vocab, np)


def main(args):
    try:
        if len(args) == 2 and args[0] == "--inspect":
            pin = tree_pin(args[1])
            verify(args[1], pin)
            print(pin)
        elif len(args) == 3 and args[0] == "--verify":
            verify(args[1], args[2])
        elif len(args) == 2 and not args[0].startswith("--"):
            runtime, pin = args
            verify(runtime, pin)
            crop = read_crop(sys.stdin.buffer)
            try:
                text = recognize(runtime, crop)
                reply = json.dumps({"version": 1, "text": text}, separators=(",", ":"))
            except IntegrityError:
                raise
            except Exception:
                # Distinguish failed inference from a compromised installation.
                reply = '{"version":1,"failure":"failed"}'
            verify(runtime, pin)
            print(reply)
        else:
            return 1
    except IntegrityError:
        return 3
    except Exception:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
