"""Opt-in reference host for one reviewed synthetic page, not a sandbox."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import threading

from consumer import host


MAX_PIXELS = 4_194_304
MAX_LAUNCHER_BYTES = 64 * 1024 * 1024
PADDING = 12
MAX_REVCITY_ASPECT = 16
_REVCITY_GATE = threading.Lock()
WORKER_TIMEOUT_MS = 90_000
HOST_TIMEOUT = 100  # Includes CLI crop input and worker cleanup.
REPLY_LIMIT = 64 * 1024 + 128  # Bounded worker reply plus the CLI envelope.
STATUSES = {"text", "no_text", "unavailable", "timeout", "malformed", "truncated",
            "failed", "cancelled"}


def _absolute(value):
    if not isinstance(value, (str, Path)):
        raise ValueError("expected an absolute path")
    path = os.fspath(value)
    if not os.path.isabs(path) or b"\0" in os.fsencode(path):
        raise ValueError("invalid absolute path")
    return path


def _worker_pins(workers):
    if type(workers) is not dict or len(workers) > 2:
        raise ValueError("invalid worker mapping")
    pins = workers.copy()
    if any(type(engine) is not str or engine not in (host.VISION, host.REVCITY)
           for engine in pins):
        raise ValueError("invalid worker engine")
    return {engine: _absolute(path) for engine, path in pins.items()}


def _reviewed_regions(regions):
    if type(regions) is not list or not 1 <= len(regions) <= 512:
        raise ValueError("invalid regions")
    rows = regions.copy()
    ids, reviewed = set(), []
    for row in rows:
        if type(row) is not dict or len(row) != 4:
            raise ValueError("invalid region")
        row = row.copy()
        if row.keys() != {"id", "kind", "bbox", "origin"}:
            raise ValueError("invalid region fields")
        key, kind, box, origin = (row[k] for k in ("id", "kind", "bbox", "origin"))
        if (type(key) is not str or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key)
                or key in ids or type(kind) is not str or kind not in host.RULES
                or type(origin) is not str or origin not in ("detected", "manual")
                or type(box) is not list or len(box) != 4):
            raise ValueError("invalid reviewed region")
        box = box.copy()
        if len(box) != 4 or any(type(v) is not int for v in box):
            raise ValueError("invalid bbox")
        x, y, w, h = box
        if not (0 <= x < x + w <= 10_000 and 0 <= y < y + h <= 10_000):
            raise ValueError("bbox outside page or empty")
        ids.add(key)
        reviewed.append((dict(id=key, kind=kind, bbox=box), origin))
    return reviewed


def _pixel_bounds(box, width, height):
    x, y, w, h = box
    left = (x * width + 9_999) // 10_000
    top = (y * height + 9_999) // 10_000
    w = (x + w) * width // 10_000 - left
    h = (y + h) * height // 10_000 - top
    if w <= 0 or h <= 0 or (w + 2 * PADDING) * (h + 2 * PADDING) > MAX_PIXELS:
        raise ValueError("empty or oversized crop")
    return [left, top, w, h]


def _padded_crop(pixels, stride, bounds):
    left, top, w, h = bounds
    width, height = w + 2 * PADDING, h + 2 * PADDING
    padded = bytearray(b"\xff") * (width * height)
    for row in range(h):
        src = (top + row) * stride + left
        dst = (PADDING + row) * width + PADDING
        padded[dst:dst + w] = pixels[src:src + w]
    return width, height, bytes(padded)


def _worker_digest(path):
    try:
        if Path(path).is_file():
            digest = hashlib.sha256()
            with open(path, "rb", buffering=0) as worker:
                remaining = MAX_LAUNCHER_BYTES
                if os.fstat(worker.fileno()).st_size > remaining:
                    return None
                while chunk := worker.read(min(64 * 1024, remaining + 1)):
                    if len(chunk) > remaining:
                        return None
                    remaining -= len(chunk)
                    digest.update(chunk)
            return digest.hexdigest()
    except OSError:
        pass
    return None


def _recognize(binary, worker, width, height, crop):
    # host.invoke launches this argv directly, with this process as the parent.
    argv = [binary, "--worker", worker, "--width", str(width), "--height", str(height),
            "--timeout-ms", str(WORKER_TIMEOUT_MS), "--parent-pid", str(os.getpid())]
    try:
        data = host.invoke(argv, crop, REPLY_LIMIT, timeout=HOST_TIMEOUT)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return "failed", None
    try:
        reply = json.loads(data.decode("utf-8"), object_pairs_hook=host.unique)
        if (type(reply) is not dict or reply.keys() != {"version", "status", "text"}
                or type(reply["version"]) is not int or reply["version"] != 1):
            return "malformed", None
        status, text = reply["status"], reply["text"]
        if type(status) is not str or status not in STATUSES:
            return "malformed", None
        if status == "text" and type(text) is str and text:
            text.encode("utf-8")  # Reject lone surrogates accepted by Python's JSON decoder.
            return status, text
        if status != "text" and text is None:
            return status, None
    except (ValueError, RecursionError):
        pass
    return "malformed", None


def _attempt(engine, binary, worker, width, height, crop):
    if engine != host.REVCITY:
        return _recognize(binary, worker, width, height, crop)
    if max(width, height) > MAX_REVCITY_ASPECT * min(width, height):
        return "unavailable", None
    if not _REVCITY_GATE.acquire(blocking=False):
        return "unavailable", None
    try:
        return _recognize(binary, worker, width, height, crop)
    finally:
        _REVCITY_GATE.release()


def run_page(*, planner, recognizer, workers, page, width, height, pixels, regions,
             enabled=False):
    """Return a review-only report for the input snapshot, or None on refusal.

    A rejected plan runs no workers. An observed input change stops further
    attempts and discards the report. Otherwise failures are per attempt, with
    no partial text or retries. The caller must keep trusted executables stable
    and contain descendants.
    """
    if enabled is not True:
        return None
    try:
        if (type(page) is not int or not 1 <= page <= 0xFFFF_FFFF
                or type(width) is not int or type(height) is not int
                or width <= 0 or height <= 0 or width * height > MAX_PIXELS
                or type(pixels) is not bytes or len(pixels) != width * height):
            return None
        planner, recognizer = _absolute(planner), _absolute(recognizer)
        pins = _worker_pins(workers)
        reviewed = _reviewed_regions(regions)

        # Use the shared policy to preflight all potential crops before even
        # probing the planner. Only its validated response authorizes attempts.
        bounds = []
        attempts = 0
        for region, _ in reviewed:
            _, required = host.RULES[region["kind"]]
            if required and all(engine in pins for engine in required):
                attempts += len(required)
                if attempts > 32:
                    return None
                bounds.append(_pixel_bounds(region["bbox"], width, height))
            else:
                bounds.append(None)
    except ValueError:
        return None

    def review_matches():
        try:
            return _reviewed_regions(regions) == reviewed and _worker_pins(workers) == pins
        except ValueError:
            return False

    request = dict(version=1, page=page, available=list(pins),
                   regions=[region for region, _ in reviewed])
    plan = host.preview(planner, request, enabled=True)
    if plan is None or not review_matches():
        return None

    page_sha256 = hashlib.sha256(pixels).hexdigest()
    digests = {}
    for step, (_, origin), box in zip(plan["steps"], reviewed, bounds):
        step.update(origin=origin, attempts=[])
        if step["action"] not in ("recognize", "compare"):
            continue
        w, h, crop = _padded_crop(pixels, width, box)
        step.update(pixel_bounds=box, padding=PADDING,
                    crop_sha256=hashlib.sha256(crop).hexdigest())
        for engine in step["engines"]:
            if not review_matches():
                return None
            if engine not in digests:
                digests[engine] = _worker_digest(pins[engine])
                if not review_matches():
                    return None
            digest = digests[engine]
            status, text = ("unavailable", None) if digest is None else _attempt(
                engine, recognizer, pins[engine], w, h, crop)
            step["attempts"].append(dict(engine=engine, status=status, text=text,
                                         worker_sha256=digest))
    if not review_matches():
        return None
    return dict(plan, width=width, height=height, page_sha256=page_sha256)
