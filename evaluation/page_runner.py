"""Invoke and validate the packaged review-only draft on a synthetic page."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ, EVENT_WRITE
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from PIL import Image, ImageOps

from consumer.document import STATUSES, _worker_digest
from consumer.draft import _planner_bounds, _validate_layout
from consumer.draft_cli import _REPORT_LIMIT
from consumer.host import POLICY, VISION, unique
from consumer.permit import MAX_PIXELS, PADDING

BASELINE = "print-grid-v5"
_TIMEOUT = 200
_TERM_GRACE = 2


def _check(ok):
    if not ok:
        raise ValueError("invalid draft")


def _capture(argv, png, cwd):
    deadline = monotonic() + _TIMEOUT

    def remaining():
        if (seconds := deadline - monotonic()) <= 0:
            raise TimeoutError
        return seconds

    data, report, diagnostic = memoryview(png), bytearray(), bytearray()
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, cwd=cwd, env={}, bufsize=0) as child:
        try:
            with DefaultSelector() as io:
                for pipe in (child.stdin, child.stdout, child.stderr):
                    os.set_blocking(pipe.fileno(), False)
                    io.register(pipe, EVENT_WRITE if pipe is child.stdin else EVENT_READ)
                while io.get_map():
                    for key, _ in io.select(remaining()):
                        try:
                            if key.fileobj is child.stdin:
                                data = data[os.write(key.fd, data[:65536]):]
                                if data:
                                    continue
                            elif key.fileobj is child.stdout:
                                chunk = os.read(key.fd, min(65536, _REPORT_LIMIT + 1 - len(report)))
                                if chunk:
                                    report.extend(chunk)
                                    _check(len(report) <= _REPORT_LIMIT)
                                    continue
                            else:
                                chunk = os.read(key.fd, 128)
                                if chunk:
                                    diagnostic.extend(chunk)
                                    _check(len(diagnostic) <= 128)
                                    continue
                        except BlockingIOError:
                            continue
                        io.unregister(key.fileobj)
                        key.fileobj.close()
            status = child.wait(timeout=remaining())
            if status == 1 and diagnostic == b"inkroute draft: cancelled\n":
                raise RuntimeError("draft cancelled or page budget expired")
            _check(status == 0 and not diagnostic)
        except BaseException:
            if child.returncode is None:
                child.terminate()
                try:
                    child.wait(timeout=_TERM_GRACE)
                except subprocess.TimeoutExpired:
                    child.kill()
            raise
    return report


def _validate(raw, page, pixels, configured, digest):
    _check(raw.endswith(b"\n") and raw.count(b"\n") == 1)
    report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    width, height = page.size
    header = dict(draft_version=1, page=1, width=width, height=height,
                  page_sha256=sha256(pixels).hexdigest(), review_required=True,
                  baseline=BASELINE)
    layout_fields = {"detected", "uncovered", "faint", "gutter", "grid"}
    _check(type(report) is dict and
           report.keys() == header.keys() | layout_fields | {"layout_status", "reason", "lines"})
    _check(all(type(report[k]) is type(v) and report[k] == v for k, v in header.items()))
    layout = dict(status=report["layout_status"], lines=report["detected"],
                  uncovered=report["uncovered"], faint=report["faint"],
                  gutter=report["gutter"], grid=report["grid"])
    status, detected, _, faint, _, columns, _, cells = _validate_layout(
        json.dumps(layout, separators=(",", ":")).encode(), width, height, pixels)
    reason = {"Unsplit": "unsplit", "LimitReached": "layout_limit",
              "UnresolvedColumns": "unresolved_columns", "UnresolvedGrid": "unresolved_grid"}.get(status)
    if status == "Scanned":
        reason = ("no_lines" if not detected else "attempt_limit" if len(detected) > 32 else
                  "crop_limit" if any((w + 2*PADDING) * (h + 2*PADDING) > MAX_PIXELS
                                      for _, _, w, h in detected) else None)
    lines = report["lines"]
    _check(report["reason"] == reason and type(lines) is list and len(lines) == (0 if reason else len(detected)))
    for i, line in enumerate(lines):
        box, key = detected[i], f"line-{i + 1}"
        expected = dict(id=key, region=dict(id=key, kind="print", bbox=_planner_bounds(box, width, height)),
                        pixel_bounds=box, column=columns[i], cell=cells[i],
                        detection="faint" if box in faint else "primary",
                        policy=POLICY, origin="detected", action="manual", engines=[], missing=[VISION],
                        status="manual", text=None, attempts=[])
        if configured:
            status, text = line["status"], line["text"]
            _check(status in STATUSES)
            _check((type(text) is str and bool(text.encode("utf-8"))) if status == "text" else text is None)
            x, y, w, h = box
            crop = ImageOps.expand(page.crop((x, y, x + w, y + h)), PADDING, fill=255)
            expected.update(action="recognize", engines=[VISION], missing=[], status=status, text=text,
                            padding=PADDING, crop_sha256=sha256(crop.tobytes()).hexdigest(),
                            attempts=[dict(engine=VISION, status=status, text=text,
                                           worker_sha256=digest, runtime_sha256=None)])
        _check(json.dumps(line, sort_keys=True) == json.dumps(expected, sort_keys=True))
    return report


def invoke(binary: Path, page: Image.Image, vision: Path | None) -> tuple[dict, int]:
    """Return a validated report and subprocess wall time in ms, or raise RuntimeError."""
    try:
        _check(page.mode == "L" and all(1 <= n <= 10_000 for n in page.size)
               and page.width * page.height <= MAX_PIXELS)
        pixels = page.tobytes()
        page = Image.frombytes("L", page.size, pixels)  # Do not forward image metadata.
        png = BytesIO()
        page.save(png, "PNG")
        argv = [str(binary.absolute()), "draft", "--allow-synthetic-draft", "--page", "1"]
        digest = None
        if vision is not None:
            worker = os.path.abspath(vision)
            argv.extend(("--vision-worker", worker))
            digest = _worker_digest(worker)
            _check(digest is not None)
        with TemporaryDirectory(prefix="inkroute-page-") as cwd:
            start = monotonic()
            raw = _capture(argv, png.getvalue(), cwd)
            elapsed_ms = int((monotonic() - start) * 1000)
        return _validate(raw, page, pixels, vision is not None, digest), elapsed_ms
    except (TimeoutError, subprocess.TimeoutExpired):
        raise RuntimeError("draft timed out") from None
    except (OSError, ValueError, TypeError, KeyError, RecursionError, EOFError):
        raise RuntimeError("draft failed") from None
