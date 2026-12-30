"""Invoke and validate the packaged review-only draft on a synthetic page."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from selectors import DefaultSelector, EVENT_READ, EVENT_WRITE
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from PIL import Image, ImageOps

from consumer.document import MAX_REVCITY_ASPECT, STATUSES, _worker_digest
from consumer.draft import _planner_bounds, _validate_layout
from consumer.draft_cli import _REPORT_LIMIT
from consumer.host import POLICY, REVCITY, VISION, unique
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


def _validate(raw, page, pixels, configured, digest, *, classify_script=False,
              revcity_digest=None, revcity_pin=None):
    _check(raw.endswith(b"\n") and raw.count(b"\n") == 1)
    report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    width, height = page.size
    header = dict(draft_version=1, page=1, width=width, height=height,
                  page_sha256=sha256(pixels).hexdigest(), review_required=True,
                  baseline="script-slant-v1" if classify_script else BASELINE)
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
    if classify_script and lines:
        from consumer.script import classify

    for i, line in enumerate(lines):
        box, key = detected[i], f"line-{i + 1}"
        kind = "print"
        if classify_script:
            label = classify(pixels, width, box)
            kind = label["kind"]
        region_kind, engine = {"print": ("print", VISION), "cursive_line": ("cursive_line", REVCITY),
                               "unknown": ("mixed", None)}[kind]
        expected = dict(id=key, region=dict(id=key, kind=region_kind, bbox=_planner_bounds(box, width, height)),
                        pixel_bounds=box, column=columns[i], cell=cells[i],
                        detection="faint" if box in faint else "primary",
                        policy=POLICY, origin="detected", action="segment" if engine is None else "manual",
                        engines=[], missing=[] if engine is None else [engine],
                        status="manual", text=None, attempts=[])
        if classify_script:
            expected["classification"] = label
        is_revcity = engine == REVCITY
        if (engine == VISION and configured) or (is_revcity and revcity_digest is not None):
            _check(type(line) is dict)
            status, text = line["status"], line["text"]
            _check(type(status) is str and status in STATUSES)
            _check((type(text) is str and bool(text.encode("utf-8"))) if status == "text" else text is None)
            x, y, w, h = box
            crop = ImageOps.expand(page.crop((x, y, x + w, y + h)), PADDING, fill=255)
            runtime_digest = None
            if is_revcity:
                attempts = line["attempts"]
                _check(type(attempts) is list and len(attempts) == 1 and type(attempts[0]) is dict)
                if max(crop.size) > MAX_REVCITY_ASPECT * min(crop.size):
                    _check(status == "unavailable")  # Over the padded aspect limit: never dispatched.
                elif status != "unavailable" or attempts[0]["runtime_sha256"] is not None:
                    # A worker can also report unavailable after verified dispatch.
                    # Capacity refusal before dispatch has no runtime digest.
                    runtime_digest = revcity_pin.lower()
            expected.update(action="recognize", engines=[engine], missing=[], status=status, text=text,
                            padding=PADDING, crop_sha256=sha256(crop.tobytes()).hexdigest(),
                            attempts=[dict(engine=engine, status=status, text=text,
                                           worker_sha256=revcity_digest if is_revcity else digest,
                                           runtime_sha256=runtime_digest)])
        _check(json.dumps(line, sort_keys=True) == json.dumps(expected, sort_keys=True))
    return report


def invoke(binary: Path, page: Image.Image, vision: Path | None, *, classify_script: bool = False,
           revcity: Path | None = None, revcity_pin: str | None = None) -> tuple[dict, int]:
    """Return a validated report and subprocess wall time in ms, or raise RuntimeError.

    Script routing is opt-in; RevCity requires both a launcher and its runtime pin.
    """
    try:
        _check(type(classify_script) is bool)
        if revcity is not None or revcity_pin is not None:
            _check(classify_script and revcity is not None and type(revcity_pin) is str
                   and re.fullmatch(r"[0-9a-fA-F]{64}", revcity_pin))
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
        script_options = {}
        if classify_script:
            argv.append("--classify-script")
            script_options["classify_script"] = True
            if revcity is not None:
                revcity_worker = os.path.abspath(revcity)
                argv.extend(("--revcity-worker", revcity_worker, "--revcity-pin", revcity_pin))
                revcity_digest = _worker_digest(revcity_worker)
                _check(revcity_digest is not None)
                script_options.update(revcity_digest=revcity_digest, revcity_pin=revcity_pin)
        with TemporaryDirectory(prefix="inkroute-page-") as cwd:
            start = monotonic()
            raw = _capture(argv, png.getvalue(), cwd)
            elapsed_ms = int((monotonic() - start) * 1000)
        return _validate(raw, page, pixels, vision is not None, digest, **script_options), elapsed_ms
    except (TimeoutError, subprocess.TimeoutExpired):
        raise RuntimeError("draft timed out") from None
    except (OSError, ValueError, TypeError, KeyError, RecursionError, EOFError, ImportError):
        raise RuntimeError("draft failed") from None
