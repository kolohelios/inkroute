"""Synthetic acceptance fixture, not a general request builder or an OCR host."""

from contextlib import nullcontext
import json
import os
import selectors
import signal
import subprocess
import time


VERSION = b"inkroute 0.1.0\n"
POLICY = "local-lines-v1"
VISION, REVCITY = "apple_vision", "revcity"
RULES = {
    "print": ("recognize", [VISION]),
    "cursive_line": ("recognize", [REVCITY]),
    "unknown_line": ("compare", [VISION, REVCITY]),
    "mixed": ("segment", []),
    "table": ("segment", []),
    "non_text": ("skip", []),
}


def _check_revoked(permit):
    if permit is not None and permit.revoked():
        raise PermissionError("page permit revoked")


def invoke(argv, data, limit, timeout=5, *, permit=None, disconnect=False, check=None):
    """Drain while writing, bound output, and discard replies on revocation."""
    deadline = time.monotonic() + timeout
    authorize = nullcontext if permit is None else permit.authorized

    def poll_timeout():
        if check is not None:
            check()
        _check_revoked(permit)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return min(0.02, remaining)

    if check is not None:
        check()
    with authorize():
        child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, env={}, cwd="/", start_new_session=True,
                                 bufsize=0)
    with child:
        try:
            result = bytearray()
            with selectors.DefaultSelector() as io:
                os.set_blocking(child.stdout.fileno(), False)
                io.register(child.stdout, selectors.EVENT_READ)
                if data:
                    data = memoryview(data).cast("B")
                    os.set_blocking(child.stdin.fileno(), False)
                    io.register(child.stdin, selectors.EVENT_WRITE)
                else:
                    child.stdin.close()
                while io.get_map():
                    for key, _ in io.select(poll_timeout()):
                        if key.fileobj is child.stdin:
                            chunk = data[:65536]
                            try:
                                with authorize():
                                    written = os.write(key.fd, chunk)
                            except BlockingIOError:
                                continue
                            data = data[written:]
                            if not data:
                                io.unregister(key.fd)
                                child.stdin.close()
                        else:
                            try:
                                chunk = os.read(key.fd, min(8192, limit + 1 - len(result)))
                            except BlockingIOError:
                                continue
                            if not chunk:
                                io.unregister(key.fd)
                            result.extend(chunk)
                            if len(result) > limit:
                                raise ValueError("oversized response")
            while True:
                try:
                    status = child.wait(timeout=poll_timeout())
                    break
                except subprocess.TimeoutExpired:
                    continue
            _check_revoked(permit)
            if check is not None:
                check()
        except BaseException:
            try:
                if disconnect:
                    # Closing the sole reader lets the CLI clean up its own
                    # worker group and scratch space before we fall back to SIGKILL.
                    child.stdout.close()
                    child.stdin.close()
                    try:
                        child.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                # Don't signal a PID/PGID after reaping its session leader.
                if child.returncode is None:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            raise
    if status != 0:
        raise ValueError("unsuccessful planner")
    return bytes(result)


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def validate(data, request):
    plan = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    steps = []
    for region in request["regions"]:
        action, required = RULES[region["kind"]]
        missing = [engine for engine in required if engine not in request["available"]]
        steps.append(dict(region=region, action="manual" if missing else action,
                          engines=[] if missing else required, missing=missing))
    expected = dict(version=1, policy=POLICY, page=request["page"], review_required=True, steps=steps)
    # Plain Python equality conflates True, 1 and 1.0. Compare typed JSON values
    # without depending on whitespace, escaping or member order.
    if json.dumps(plan, sort_keys=True, allow_nan=False) != json.dumps(expected, sort_keys=True):
        raise ValueError("plan does not match request and policy")
    return plan


def preview(binary, request, *, enabled=False, permit=None):
    """Use only prevalidated synthetic requests. None keeps the manual UI available."""
    if enabled is not True:
        return None
    options = {} if permit is None else {"permit": permit}
    try:
        _check_revoked(permit)
        data = json.dumps(request, separators=(",", ":")).encode()
        if len(data) > 256 * 1024 or not os.path.isabs(binary):
            return None
        if invoke([binary, "--version"], b"", 128, **options) != VERSION:
            return None
        _check_revoked(permit)
        response = invoke([binary, "plan"], data, 256 * 1024, **options)
        _check_revoked(permit)
        if json.dumps(request, separators=(",", ":")).encode() != data:
            return None
        plan = validate(response, json.loads(data))
        _check_revoked(permit)
        return plan
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        return None
