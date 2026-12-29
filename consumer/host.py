"""Synthetic acceptance fixture, not a general request builder or an OCR host."""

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


def invoke(argv, data, limit, timeout=5):
    """Drain while writing. Bound output before parsing, not after communicate()."""
    deadline = time.monotonic() + timeout
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env={}, cwd="/", start_new_session=True,
                          bufsize=0) as child:
        try:
            result = bytearray()
            with selectors.DefaultSelector() as io:
                io.register(child.stdout, selectors.EVENT_READ)
                if data:
                    os.set_blocking(child.stdin.fileno(), False)
                    io.register(child.stdin, selectors.EVENT_WRITE)
                else:
                    child.stdin.close()
                while io.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    for key, _ in io.select(remaining):
                        if key.fileobj is child.stdin:
                            try:
                                data = data[os.write(key.fd, data):]
                            except BlockingIOError:
                                continue
                            if not data:
                                io.unregister(key.fd)
                                child.stdin.close()
                        else:
                            chunk = os.read(key.fd, min(8192, limit + 1 - len(result)))
                            if not chunk:
                                io.unregister(key.fd)
                            result.extend(chunk)
                            if len(result) > limit:
                                raise ValueError("oversized response")
            status = child.wait(timeout=max(0, deadline - time.monotonic()))
        except BaseException:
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


def preview(binary, request, *, enabled=False):
    """Use only prevalidated synthetic requests. None keeps the manual UI available."""
    if enabled is not True:
        return None
    try:
        data = json.dumps(request, separators=(",", ":")).encode()
        if len(data) > 256 * 1024 or not os.path.isabs(binary):
            return None
        if invoke([binary, "--version"], b"", 128) != VERSION:
            return None
        response = invoke([binary, "plan"], data, 256 * 1024)
        if json.dumps(request, separators=(",", ":")).encode() != data:
            return None
        return validate(response, json.loads(data))
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        return None
