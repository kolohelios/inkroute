"""Launcher entry point for one explicitly authorized synthetic PNG draft."""

from hashlib import sha256
import json
import os
import re
import select
import signal
import struct
import sys
from threading import Event, Thread
from time import monotonic

from consumer.draft import DraftPermit, draft_page
from consumer.host import invoke, unique
from consumer.permit import MAX_PIXELS, _absolute
from consumer.runtime import _absolute_normal


_ALLOW = "--allow-synthetic-draft"
_CLASSIFY = "--classify-script"
_COMPARE = "--compare-lines"
_DESKEW = "--deskew"
_PARAGRAPHS = "--paragraphs"
_USAGE = (f"usage: inkroute draft {_ALLOW} --page N [{_PARAGRAPHS}] "
          "[--vision-worker /absolute/operator/trusted/executable] "
          f"[{_CLASSIFY} [--revcity-worker /canonical/runtime/inkroute-revcity "
          "--revcity-pin 64-hex]]\n"
          f"       inkroute draft {_ALLOW} --page N {_COMPARE} [{_PARAGRAPHS}] "
          "--vision-worker /absolute/operator/trusted/executable "
          "--revcity-worker /canonical/runtime/inkroute-revcity --revcity-pin 64-hex\n"
          f"       inkroute draft {_ALLOW} --page N {_DESKEW} [{_PARAGRAPHS}] "
          "[--vision-worker /absolute/operator/trusted/executable]")
_INPUT_LIMIT = 8 * 1024 * 1024
_REPORT_LIMIT = 16 * 1024 * 1024
_PAGE_SECONDS = 180
_POLL_MS = 50


class _InvalidImage(Exception):
    pass


def _parse(argv):
    values = {}
    args = iter(argv)
    flags = (_ALLOW, _CLASSIFY, _COMPARE, _DESKEW, _PARAGRAPHS)
    for arg in args:
        if arg in values or arg not in (*flags, "--page", "--vision-worker",
                                         "--revcity-worker", "--revcity-pin"):
            raise ValueError
        values[arg] = True if arg in flags else next(args, "")
    page = values.get("--page", "")
    if _ALLOW not in values or not page.isascii() or not page.isdecimal():
        raise ValueError
    page = page.lstrip("0")
    if not 1 <= len(page) <= 10 or (number := int(page)) > 0xFFFF_FFFF:
        raise ValueError
    vision = values.get("--vision-worker")
    if vision is not None and (not _absolute_normal(_absolute(vision)) or vision == "/"):
        raise ValueError
    classify = _CLASSIFY in values
    compare = _COMPARE in values
    revcity = values.get("--revcity-worker")
    pin = values.get("--revcity-pin")
    deskew = _DESKEW in values
    if deskew and (classify or compare or revcity is not None or pin is not None):
        raise ValueError
    if compare and (classify or vision is None):
        raise ValueError
    if compare or revcity is not None or pin is not None:
        # Check syntax only. The runtime verifier checks filesystem canonicality
        # and the pin before RevCity dispatch.
        if (not (classify or compare) or revcity is None or pin is None
                or not _absolute_normal(_absolute(revcity))
                or os.path.basename(revcity) != "inkroute-revcity" or revcity == vision
                or not re.fullmatch(r"[0-9a-fA-F]{64}", pin)):
            raise ValueError
    mode_inputs = {}
    if classify or compare:
        mode_inputs.update(revcity=revcity, revcity_pin=pin)
        mode_inputs["compare_lines" if compare else "classify_script"] = True
    return number, vision, mode_inputs, deskew, _PARAGRAPHS in values


def _error(reason, status):
    print(f"inkroute draft: {reason}", file=sys.stderr)
    return status


def _poller(fd, events):
    # Do not change O_NONBLOCK on an inherited open file description.
    poller = select.poll()  # Also supports regular-file stdin/stdout.
    poller.register(fd, events)
    return poller


def _wait(poller, check):
    while True:
        check()
        if poller.poll(_POLL_MS):
            check()
            return


def _decode_page(layout, data, check, timeout):
    # Only an explicit decoder refusal is a user input error. A failed helper
    # or a malformed frame must not be mistaken for an invalid document.
    frame = invoke([layout, "--decode-png-v1"], data, MAX_PIXELS + 12, timeout=timeout, check=check)
    if frame == b"invalid_image":
        raise _InvalidImage
    if len(frame) < 12 or not frame.startswith(b"PNG1"):
        raise ValueError("invalid decoder reply")
    width, height = struct.unpack_from(">II", frame, 4)
    if not (1 <= width <= 10_000 and 1 <= height <= 10_000 and len(frame) == 12 + width * height):
        raise ValueError("invalid decoder dimensions")
    return width, height, frame[12:]


def _read_page(layout, check, deadline):
    data = bytearray()
    fd = sys.stdin.fileno()
    poller = _poller(fd, select.POLLIN)
    while len(data) <= _INPUT_LIMIT:
        _wait(poller, check)
        try:
            chunk = os.read(fd, min(65536, _INPUT_LIMIT + 1 - len(data)))
        except BlockingIOError:
            continue
        if not chunk:
            break
        data.extend(chunk)
    if len(data) > _INPUT_LIMIT:
        raise _InvalidImage
    check()
    return _decode_page(layout, data, check, deadline - monotonic())


def _write_report(report, check):
    payload = (json.dumps(report, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    if len(payload) > _REPORT_LIMIT:
        raise ValueError
    remaining = memoryview(payload)
    fd = sys.stdout.fileno()
    poller = _poller(fd, select.POLLOUT)
    while remaining:
        _wait(poller, check)
        try:
            # A dedicated writable pipe can accept PIPE_BUF without blocking.
            written = os.write(fd, remaining[:select.PIPE_BUF])
        except BlockingIOError:
            continue
        if not written:
            raise OSError
        remaining = remaining[written:]


def main(argv, *, planner, layout, recognizer) -> int:
    """Run on the launcher main thread; only the initial direct parent is watched.

    The 180s monotonic budget starts after argument validation and covers input
    through report output. Cancellation is cooperative, not a hard deadline on
    platform I/O or helper cleanup. Bytes already written cannot be recalled;
    clients must require both exit 0 and a complete LF-terminated report.
    """
    parent = os.getppid()
    argv = tuple(argv)
    if argv == ("--help",):
        print(_USAGE)
        return 0
    try:
        page, vision, mode_inputs, deskew, paragraphs = _parse(argv)
    except ValueError:
        return _error("usage", 2)

    deadline = monotonic() + _PAGE_SECONDS
    cancelled = False
    done = Event()
    permit = watcher = None
    handlers = {}

    def request_cancel(*_):
        nonlocal cancelled
        cancelled = True  # No locks or permit operations in a signal handler.

    def cancellation_pending():
        if not cancelled and (os.getppid() != parent or monotonic() >= deadline):
            request_cancel()
        return cancelled

    def check():
        if cancellation_pending():
            raise InterruptedError

    def watch():
        while not done.wait(_POLL_MS / 1000):
            if cancellation_pending():
                if permit is not None:
                    permit.revoke()
                return

    error = "failed"
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            handlers[sig] = signal.signal(sig, request_cancel)
        monitor = Thread(target=watch)
        monitor.start()
        watcher = monitor
        width, height, pixels = _read_page(layout, check, deadline)
        check()
        inputs = dict(page=page, width=width, height=height, pixels=pixels,
                      planner=planner, layout=layout, recognizer=recognizer, vision=vision,
                      **mode_inputs)
        if deskew:
            from consumer.deskew import correct, source_bounds

            corrected_pixels, corrected_height, slope, reason = correct(
                layout, pixels, width, height, check, deadline - monotonic())
            inputs.update(pixels=corrected_pixels, height=corrected_height)
        permit = DraftPermit(**inputs)
        check()
        report = draft_page(**inputs, enabled=True, permit=permit)
        check()
        if report is not None:
            report = dict(report, draft_version=1)
            if paragraphs:
                # Only selected line text crosses the private Rust helper boundary.
                lines = [dict(pixel_bounds=line["pixel_bounds"], column=line["column"],
                              cell=line["cell"], text=line["text"] if line["status"] == "text" else None)
                         for line in report["lines"]]
                grid = report["grid"]
                request = dict(lines=lines, grid_top=grid["horizontal"][0][0] if grid else None)
                data = json.dumps(request, ensure_ascii=False).encode("utf-8")
                raw = invoke([layout, "--paragraphs-v1"], data, 4 * 1024 * 1024, permit=permit)
                groups = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
                if (type(groups) is not list or any(not group["line_ids"] for group in groups)
                        or [key for group in groups for key in group["line_ids"]]
                        != [line["id"] for line in report["lines"]]):
                    raise ValueError("paragraph line mismatch")
                report.update(paragraphs_version=1, paragraphs=groups)
                check()
            if deskew:
                report = dict(
                    draft_version=2, baseline="deskew-v1", review_required=True,
                    page=page, width=width, height=height, page_sha256=sha256(pixels).hexdigest(),
                    transform=dict(slope_per_mille=slope, reason=reason),
                    source_detected=source_bounds(layout, report["detected"], width, height,
                                                  slope, permit, deadline - monotonic()),
                    draft=report,
                )
            _write_report(report, check)
            error = None
    except _InvalidImage:
        error = "invalid_image"
    except Exception:
        pass  # Keep infrastructure errors and their arguments off stderr.
    finally:
        done.set()
        if watcher is not None:
            watcher.join()
        try:
            if cancellation_pending():
                if permit is not None:
                    permit.revoke()
                error = "cancelled"
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
    if error is None:
        return 0
    return _error(error, 2 if error == "invalid_image" else 1)
