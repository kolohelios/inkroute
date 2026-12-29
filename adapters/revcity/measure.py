"""Opt-in, synthetic-only measurement on native arm64 macOS.

Run: python3.11 -IB adapters/revcity/measure.py /absolute/provisioned/runtime
Set INKROUTE_REVCITY_PIN to a separately obtained SHA-256 runtime pin.
The checkout, path ancestors and runtime must stay trusted through launch;
verification is not a filesystem snapshot.
Each row is a fresh launch, with no warmup or retry. Darwin wait4 reports
ru_maxrss in bytes for the reaped child; this is not a process-tree total,
physical footprint, or enforcement mechanism. Elapsed time includes launcher
setup, pipe I/O, inference and exit, but not frame creation or scratch cleanup.
"""

import json
import os
from pathlib import Path
import re
import selectors
import signal
import struct
import subprocess
import sys
import tempfile
import time


SIZES = ((128, 32), (2048, 2048), (8192, 512), (16384, 256))
PIN_TIMEOUT_SECONDS = 30
WALL_SECONDS = 90
MAX_REPLY = 64 * 1024
SCRATCH_PARENT = Path("/private/tmp")


class RssRefusal(Exception):
    """The guard observed excessive resident memory; discard any reply."""


class SampleFailure(Exception):
    """An error safe to report without exposing paths or pipe contents."""


def frame(width, height):
    # Grayscale blocks, not text or an image from disk. Scale the pattern
    # with height so contrast survives the worker's resize on all crops.
    step = height // 8
    white = b"\xff" * width
    blocks = ((b"\x20" * step + b"\xff" * step) * (width // (2 * step) + 1))[:width]
    return (struct.pack(">4sII", b"INK1", width, height)
            + white * (height // 4) + blocks * (height // 2) + white * (height // 4))


def exchange(child, request, deadline):
    remaining = memoryview(request)
    reply = bytearray()
    with selectors.DefaultSelector() as pipes:
        for pipe, event in ((child.stdin, selectors.EVENT_WRITE),
                            (child.stdout, selectors.EVENT_READ)):
            os.set_blocking(pipe.fileno(), False)
            pipes.register(pipe, event)
        while True:
            budget = deadline - time.monotonic()
            if budget <= 0:
                raise SampleFailure("wall timeout")
            if not pipes.get_map():
                # Popen.poll()/wait() would consume the status without rusage.
                pid, status, usage = os.wait4(child.pid, os.WNOHANG)
                if pid:
                    child.returncode = os.waitstatus_to_exitcode(status)
                    if time.monotonic() >= deadline:
                        raise SampleFailure("wall timeout")
                    if child.returncode == 5:
                        raise RssRefusal
                    if child.returncode != 0:
                        raise SampleFailure(f"launcher exit {child.returncode}")
                    if remaining:
                        raise SampleFailure("incomplete request")
                    return usage.ru_maxrss, reply
                time.sleep(min(0.002, budget))
                continue
            for key, event in pipes.select(budget):
                pipe = key.fileobj
                try:
                    if event == selectors.EVENT_WRITE:
                        remaining = remaining[os.write(key.fd, remaining[:65536]):]
                        if remaining:
                            continue
                    else:
                        data = os.read(key.fd, min(8192, MAX_REPLY + 1 - len(reply)))
                        if data:
                            reply.extend(data)
                            if len(reply) > MAX_REPLY:
                                raise SampleFailure("reply too large")
                            continue
                except BlockingIOError:
                    continue
                except BrokenPipeError:
                    # Preserve the unsent length but read the worker's status.
                    pass
                pipes.unregister(pipe)
                pipe.close()


def measure(launcher, request):
    with tempfile.TemporaryDirectory(prefix="inkroute-measure-", dir=SCRATCH_PARENT) as scratch:
        os.chmod(scratch, 0o700)
        start = time.monotonic()
        child = subprocess.Popen(
            [launcher, "--inkroute-worker-v1"], cwd="/", process_group=0,
            env={"INKROUTE_SCRATCH": scratch, "INKROUTE_HOST_PID": str(os.getpid())},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        try:
            peak, reply = exchange(child, request, start + WALL_SECONDS)
            elapsed = time.monotonic() - start
        finally:
            try:
                if child.returncode is None:
                    # Kill before reaping so the group ID still belongs to us.
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.wait()
            finally:
                child.stdin.close()
                child.stdout.close()
        result = json.loads(reply.decode("utf-8"))
        if (not isinstance(result, dict) or result.keys() != {"version", "text"}
                or type(result["version"]) is not int or result["version"] != 1
                or not isinstance(result["text"], str)):
            raise SampleFailure("invalid reply")
        if peak <= 0:
            raise SampleFailure("peak RSS unavailable")
        return peak, elapsed


def main():
    if (sys.platform != "darwin" or os.uname().machine != "arm64"
            or sys.version_info[:2] != (3, 11) or not sys.flags.isolated
            or not sys.flags.dont_write_bytecode):
        print("Requires native arm64 macOS and Python 3.11 -IB.", file=sys.stderr)
        return 2
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        print("Pass one absolute provisioned runtime directory.", file=sys.stderr)
        return 2
    try:
        runtime = Path(sys.argv[1]).resolve(strict=True)
        if not runtime.is_dir() or SCRATCH_PARENT.is_relative_to(runtime):
            raise ValueError
    except (OSError, ValueError, RuntimeError):
        print("Invalid runtime directory.", file=sys.stderr)
        return 2
    pin = os.environ.get("INKROUTE_REVCITY_PIN", "")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", pin):
        print("Set INKROUTE_REVCITY_PIN to a separately obtained SHA-256 pin.", file=sys.stderr)
        return 2
    try:
        verifier = Path(__file__).resolve(strict=True).with_name("runtime_pin.py")
        subprocess.run(
            [sys.executable, "-IB", verifier, "verify", runtime, pin],
            cwd="/", env={}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=PIN_TIMEOUT_SECONDS, check=True,
        )
    except (OSError, RuntimeError, subprocess.SubprocessError):
        print("Runtime pin verification failed.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Runtime pin verification interrupted.", file=sys.stderr)
        return 130

    launcher = runtime / "inkroute-revcity"
    for width, height in SIZES:
        try:
            peak, elapsed = measure(launcher, frame(width, height))
        except RssRefusal:
            print(f"{width}x{height} guard=rss_refusal", flush=True)
            # Only the final stress case is outside the reviewed-page policy.
            return 0 if width == 64 * height else 1
        except SampleFailure as error:
            print(f"{width}x{height}: {error}", file=sys.stderr)
            return 1
        except (OSError, ValueError, RecursionError):
            print(f"{width}x{height}: setup, pipe, reply or cleanup failure", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            print(f"{width}x{height}: interrupted", file=sys.stderr)
            return 130
        print(f"{width}x{height} peak_rss_bytes={peak} elapsed_s={elapsed:.3f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
