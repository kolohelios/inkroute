"""Opt-in reference host for one reviewed synthetic page, not a sandbox."""

import hashlib
import json
import os
import stat
import subprocess
import threading

from consumer import host
from consumer.permit import PagePermit, PADDING, _preflight, _reviewed_regions, _worker_pins
from consumer.runtime import verify_revcity


MAX_LAUNCHER_BYTES = 64 * 1024 * 1024
MAX_REVCITY_ASPECT = 16
_REVCITY_GATE = threading.Lock()
WORKER_TIMEOUT_MS = 90_000
HOST_TIMEOUT = 100  # Includes CLI crop input and worker cleanup.
REPLY_LIMIT = 64 * 1024 + 128  # Bounded worker reply plus the CLI envelope.
STATUSES = {"text", "no_text", "unavailable", "timeout", "malformed", "truncated",
            "failed", "cancelled"}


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
        # Check the opened file; a path replaced with a FIFO must not block open.
        with open(path, "rb", buffering=0,
                  opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as worker:
            info = os.fstat(worker.fileno())
            remaining = MAX_LAUNCHER_BYTES
            if (not stat.S_ISREG(info.st_mode) or not info.st_mode & 0o111
                    or info.st_size > remaining):
                return None
            digest = hashlib.sha256()
            while chunk := worker.read(min(64 * 1024, remaining + 1)):
                if len(chunk) > remaining:
                    return None
                remaining -= len(chunk)
                digest.update(chunk)
            after = os.fstat(worker.fileno())
            if (after.st_size != info.st_size or after.st_ctime_ns != info.st_ctime_ns
                    or after.st_mtime_ns != info.st_mtime_ns or after.st_mode != info.st_mode
                    or info.st_size != MAX_LAUNCHER_BYTES - remaining):
                return None
            return digest.hexdigest()
    except OSError:
        return None


def _recognize(binary, worker, width, height, crop, *, permit):
    # host.invoke launches this argv directly, with this process as the parent.
    argv = [binary, "--worker", worker, "--width", str(width), "--height", str(height),
            "--timeout-ms", str(WORKER_TIMEOUT_MS), "--parent-pid", str(os.getpid()),
            "--cancel-on-disconnect"]
    try:
        data = host.invoke(argv, crop, REPLY_LIMIT, timeout=HOST_TIMEOUT,
                           permit=permit, disconnect=True)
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


def run_page(*, planner, recognizer, workers, page, width, height, pixels, regions,
             enabled=False, revcity_pin=None, permit=None):
    """Return a review-only report for the explicitly permitted snapshot, or None.

    A rejected plan runs no workers. Revocation, input changes, or integrity
    failures discard the report; recognition failures are per attempt, with no
    partial text or retries. RevCity checks measure integrity, not protection
    against replacement between checks. The caller must keep trusted executables
    stable and contain descendants.
    """
    if enabled is not True or type(permit) is not PagePermit:
        return None
    prepared = _preflight(page=page, width=width, height=height, pixels=pixels,
                          regions=regions, workers=workers, planner=planner,
                          recognizer=recognizer, revcity_pin=revcity_pin)
    if prepared is None:
        return None
    review, (pins, reviewed, bounds, active, revcity_pin) = prepared
    # Authorize the same copies dispatch will use, without revalidating them.
    if not permit._claim_review(review):
        return None

    def review_matches():
        try:
            return (not permit.revoked() and _reviewed_regions(regions) == reviewed
                    and _worker_pins(workers) == pins and not permit.revoked())
        except ValueError:
            return False

    # Establish the page baseline before any process runs.
    if not review_matches():
        return None
    digests = {}
    for engine, worker in pins.items():
        if engine in active:
            digest = digests[engine] = _worker_digest(worker)
            if not review_matches() or (engine == host.REVCITY and digest is None):
                return None

    def snapshot_matches():
        # At most two active launchers. An engine not currently running can
        # still have supplied an earlier candidate in this page's report.
        for engine, digest in digests.items():
            if permit.revoked() or _worker_digest(pins[engine]) != digest:
                return False
        return review_matches()

    request = dict(version=1, page=page, available=list(pins),
                   regions=[region for region, _ in reviewed])
    plan = host.preview(review.planner, request, enabled=True, permit=permit)
    if plan is None or not review_matches():
        return None

    for step, (_, origin), box in zip(plan["steps"], reviewed, bounds):
        if permit.revoked():
            return None
        step.update(origin=origin, attempts=[])
        if step["action"] not in ("recognize", "compare"):
            continue
        w, h, crop = _padded_crop(pixels, width, box)
        step.update(pixel_bounds=box, padding=PADDING,
                    crop_sha256=hashlib.sha256(crop).hexdigest())
        for engine in step["engines"]:
            if not review_matches():
                return None
            worker, digest = pins[engine], digests[engine]
            revcity = engine == host.REVCITY
            runtime_sha256 = None
            if digest is None or (revcity and (
                    max(w, h) > MAX_REVCITY_ASPECT * min(w, h)
                    or not _REVCITY_GATE.acquire(blocking=False))):
                status, text = "unavailable", None
            else:
                try:
                    if permit.revoked():
                        return None
                    if revcity and verify_revcity(worker, revcity_pin, permit=permit) is not True:
                        return None
                    if not snapshot_matches():
                        return None
                    status, text = _recognize(review.recognizer, worker, w, h, crop, permit=permit)
                    current = review_matches()
                    # Even a failed OCR attempt must not start postverification after revoke.
                    if permit.revoked():
                        return None
                    if revcity and verify_revcity(worker, revcity_pin, permit=permit) is not True:
                        return None
                    if not current or not snapshot_matches():
                        return None
                    runtime_sha256 = revcity_pin if revcity else None
                finally:
                    if revcity:
                        _REVCITY_GATE.release()
            step["attempts"].append(dict(engine=engine, status=status, text=text,
                                         worker_sha256=digest, runtime_sha256=runtime_sha256))
    if not snapshot_matches():
        return None
    return dict(plan, width=width, height=height, page_sha256=review.page_sha256)
