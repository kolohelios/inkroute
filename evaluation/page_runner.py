"""Validate packaged synthetic drafts or worker-free public benchmark layouts."""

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

BASELINE = "print-grid-v6"
SCRIPT_BASELINE = "script-slant-v2"
COMPARE_BASELINE = "compare-lines-v2"
_TIMEOUT = 200
_TERM_GRACE = 2
_PARAGRAPH_REASONS = {
    "page_start", "column_change", "cell_change", "grid_break", "y_overlap", "size_jump",
    "horizontal_separation", "vertical_gap", "first_line_indent", "left_shift", "short_lead",
}
# Rust str::trim uses Unicode White_Space; Python's default strip also removes U+001C–U+001F.
_RUST_WHITESPACE = (
    "\t\n\v\f\r \x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)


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


def _valid_pin(pin):
    return type(pin) is str and re.fullmatch(r"[0-9a-fA-F]{64}", pin)


def _expected_attempt(attempt, engine, crop_size, digest, pin, evidence=False):
    _check(type(attempt) is dict)
    status, text = attempt["status"], attempt["text"]
    _check(type(status) is str and status in STATUSES)
    _check((type(text) is str and bool(text.encode("utf-8"))) if status == "text" else text is None)
    runtime_digest = None
    if engine == REVCITY:
        if max(crop_size) > MAX_REVCITY_ASPECT * min(crop_size):
            _check(status == "unavailable")  # Over the padded aspect limit: never dispatched.
        elif status != "unavailable" or attempt["runtime_sha256"] is not None:
            # A dispatched worker can report unavailable; predispatch refusal has no runtime digest.
            runtime_digest = pin.lower()
    expected = dict(engine=engine, status=status, text=text, worker_sha256=digest,
                    runtime_sha256=runtime_digest)
    if evidence and engine == REVCITY:
        from evaluation.page_evidence import validate

        alternatives = attempt["alternatives"]
        if alternatives is not None:
            _check(status == "text")
            validate(alternatives, text)
        expected["alternatives"] = alternatives
    return expected


def _validate_paragraphs(paragraphs, lines, grid=None):
    """Validate the reported partition of trusted lines, not the choice of boundaries."""
    _check(type(paragraphs) is list and len(paragraphs) <= len(lines))
    offset = 0
    for number, paragraph in enumerate(paragraphs, 1):
        _check(type(paragraph) is dict)
        ids, reason = paragraph.get("line_ids"), paragraph.get("start_reason")
        _check(type(ids) is list and 0 < len(ids) <= len(lines) - offset)
        _check(type(reason) is str and reason in _PARAGRAPH_REASONS
               and (reason == "page_start") == (number == 1))
        members = lines[offset:offset + len(ids)]
        offset += len(ids)
        column, cell = members[0]["column"], members[0]["cell"]
        _check(all(line["column"] == column and line["cell"] == cell for line in members))
        boxes = [line["pixel_bounds"] for line in members]
        _check(all(a[1] + a[3] <= b[1] for a, b in zip(boxes, boxes[1:])))
        left, top = min(x for x, _, _, _ in boxes), boxes[0][1]
        right, bottom = max(x + w for x, _, w, _ in boxes), boxes[-1][1] + boxes[-1][3]
        if grid:
            _check(not top < grid["horizontal"][0][0] < bottom)
        resolved = all(line["status"] == "text" and line["text"].strip(_RUST_WHITESPACE)
                       for line in members)
        expected = dict(id=f"paragraph-{number}", line_ids=[line["id"] for line in members],
                        pixel_bounds=[left, top, right - left, bottom - top], column=column, cell=cell,
                        start_reason=reason, text=" ".join(line["text"] for line in members) if resolved else None)
        _check(json.dumps(paragraph, sort_keys=True) == json.dumps(expected, sort_keys=True))
    _check(offset == len(lines))


def _validate_field_pairs(field_pairs, lines, grid=None):
    """Validate references and geometry, not the heuristic that selected the pairs."""
    _check(type(field_pairs) is list and len(field_pairs) <= len(lines) // 2)
    _check(grid is None or not field_pairs)
    indices = {line["id"]: index for index, line in enumerate(lines)}
    last_value, starts = -1, {}
    for number, pair in enumerate(field_pairs, 1):
        _check(type(pair) is dict)
        label_id = pair.get("label_line_id")
        _check(type(label_id) is str and label_id in indices)
        index = indices[label_id]
        _check(last_value < index < len(lines) - 1)
        last_value = index + 1
        label, value = lines[index], lines[last_value]
        column = label["column"]
        _check(value["column"] == column)
        x, y, w, h = label["pixel_bounds"]
        a, b, c, d = value["pixel_bounds"]
        _check(x < a < x + w and y + h <= b)
        # Both member boxes are already validated against the page.
        bounds = [x, y, max(x + w, a + c) - x, b + d - y]
        expected = dict(id=f"field-{number}", label_line_id=label_id, value_line_id=value["id"],
                        column=column, pixel_bounds=bounds, reason="repeated_indent")
        _check(json.dumps(pair, sort_keys=True) == json.dumps(expected, sort_keys=True))
        starts[index] = column
    # A pair needs an immediate supporting pair, not merely a second
    # indentation somewhere else on the page. Do not rerun the detector.
    for index, column in starts.items():
        _check(starts.get(index - 2) == column or starts.get(index + 2) == column)


def _validate_side_fields(side_fields, lines, gutter=None, grid=None, *, unpaired_label_line_id=None):
    """Validate an ordered pairing of trusted lines, not detector heuristics."""
    _check(type(side_fields) is list)
    recovery = unpaired_label_line_id is not None
    _check(not recovery or (type(unpaired_label_line_id) is str and bool(side_fields)))
    if not side_fields:
        return
    _check(gutter is not None and grid is None and len(lines) == 2 * len(side_fields) + recovery)
    columns = {1: [], 2: []}
    for line in lines:
        column = line["column"]
        _check(column in columns and line["cell"] is None)
        members = columns[column]
        if members:
            _, y, _, h = members[-1]["pixel_bounds"]
            _check(y + h <= line["pixel_bounds"][1])
        members.append(line)
    labels, values = columns[1], columns[2]
    _check(len(values) == len(side_fields) >= 3 and len(labels) == len(values) + recovery)
    if recovery:
        _check(any(label["id"] == unpaired_label_line_id for label in labels[1:-1]))
    previous_bottom = 0
    pairs = enumerate(zip(side_fields, values), 1)
    for label in labels:
        x, y, w, h = label["pixel_bounds"]
        if recovery and label["id"] == unpaired_label_line_id:
            # Treat the unpaired label as its own row. Disjoint ordered rows
            # also rule out any vertical overlap with any value.
            _check(x + w <= gutter[0] and y >= previous_bottom)
            previous_bottom = y + h
            continue
        number, (pair, value) = next(pairs)
        _check(type(pair) is dict)
        a, b, c, d = value["pixel_bounds"]
        _check(x + w <= gutter[0] < gutter[1] <= a)
        overlap = min(y + h, b + d) - max(y, b)
        _check(2 * overlap >= min(h, d))
        top, bottom = min(y, b), max(y + h, b + d)
        _check(top >= previous_bottom)
        previous_bottom = bottom
        expected = dict(id=f"side-{number}", label_line_id=label["id"], value_line_id=value["id"],
                        pixel_bounds=[x, top, a + c - x, bottom - top], reason="aligned_columns")
        _check(json.dumps(pair, sort_keys=True) == json.dumps(expected, sort_keys=True))


def _validate(raw, page, pixels, configured, digest, *, classify_script=False,
              revcity_digest=None, revcity_pin=None, compare_lines=False, paragraphs=False,
              field_pairs=False, side_fields=False, allow_missing_value=False, revcity_evidence=False):
    _check(all(type(flag) is bool for flag in
               (compare_lines, paragraphs, field_pairs, side_fields, allow_missing_value, revcity_evidence)))
    if revcity_evidence:
        _check((classify_script or compare_lines) and revcity_digest is not None and _valid_pin(revcity_pin))
    _check(not allow_missing_value or side_fields)
    if compare_lines:
        _check(not classify_script and configured and digest is not None
               and revcity_digest is not None and _valid_pin(revcity_pin))
    _check(raw.endswith(b"\n") and raw.count(b"\n") == 1)
    report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    width, height = page.size
    header = dict(draft_version=1, page=1, width=width, height=height,
                  page_sha256=sha256(pixels).hexdigest(), review_required=True,
                  baseline=(COMPARE_BASELINE if compare_lines else
                            SCRIPT_BASELINE if classify_script else BASELINE))
    fields = {"detected", "uncovered", "faint", "gutter", "grid", "layout_status", "reason", "lines"}
    if revcity_evidence:
        header["revcity_evidence_version"] = 1
    if paragraphs:
        header["paragraphs_version"] = 1
        fields.add("paragraphs")
    if field_pairs:
        header["field_pairs_version"] = 1
        fields.add("field_pairs")
    if side_fields:
        header["side_fields_version"] = 2 if allow_missing_value else 1
        fields.add("side_fields")
    if allow_missing_value:
        fields.add("unpaired_label_line_id")
    _check(type(report) is dict and report.keys() == header.keys() | fields)
    _check(all(type(report[k]) is type(v) and report[k] == v for k, v in header.items()))
    layout = dict(status=report["layout_status"], lines=report["detected"],
                  uncovered=report["uncovered"], faint=report["faint"],
                  gutter=report["gutter"], grid=report["grid"])
    status, detected, _, faint, gutter, columns, grid, cells = _validate_layout(
        json.dumps(layout, separators=(",", ":")).encode(), width, height, pixels)
    reason = {"Unsplit": "unsplit", "LimitReached": "layout_limit",
              "UnresolvedColumns": "unresolved_columns", "UnresolvedGrid": "unresolved_grid"}.get(status)
    if status == "Scanned":
        attempt_limit = 16 if compare_lines else 32
        reason = ("no_lines" if not detected else "attempt_limit" if len(detected) > attempt_limit else
                  "crop_limit" if any((w + 2*PADDING) * (h + 2*PADDING) > MAX_PIXELS
                                      for _, _, w, h in detected) else None)
    lines = report["lines"]
    _check(report["reason"] == reason and type(lines) is list and len(lines) == (0 if reason else len(detected)))
    if classify_script and lines:
        from evaluation.script_reference import classify

    for i, line in enumerate(lines):
        box, key = detected[i], f"line-{i + 1}"
        kind = "print"
        if classify_script:
            label = classify(pixels, width, box)
            kind = label["kind"]
        region_kind, engine = (("unknown_line", None) if compare_lines else
                               {"print": ("print", VISION), "cursive_line": ("cursive_line", REVCITY),
                                "unknown": ("mixed", None)}[kind])
        expected = dict(id=key, region=dict(id=key, kind=region_kind, bbox=_planner_bounds(box, width, height)),
                        pixel_bounds=box, column=columns[i], cell=cells[i],
                        detection="faint" if box in faint else "primary",
                        policy=POLICY, origin="detected", action="segment" if engine is None else "manual",
                        engines=[], missing=[] if engine is None else [engine],
                        status="manual", text=None, attempts=[])
        if classify_script:
            expected["classification"] = label
        engines = []
        if compare_lines:
            engines = [VISION, REVCITY]
        elif (engine == VISION and configured) or (engine == REVCITY and revcity_digest is not None):
            engines = [engine]
        if engines:
            _check(type(line) is dict)
            attempts = line["attempts"]
            _check(type(attempts) is list and len(attempts) == len(engines))
            x, y, w, h = box
            crop = ImageOps.expand(page.crop((x, y, x + w, y + h)), PADDING, fill=255)
            attempts = [_expected_attempt(attempt, engine, crop.size,
                                          revcity_digest if engine == REVCITY else digest, revcity_pin,
                                          revcity_evidence)
                        for engine, attempt in zip(engines, attempts)]
            status, text = (("comparison", None) if compare_lines else
                            (attempts[0]["status"], attempts[0]["text"]))
            expected.update(action="compare" if compare_lines else "recognize", engines=engines,
                            missing=[], status=status, text=text, attempts=attempts,
                            padding=PADDING, crop_sha256=sha256(crop.tobytes()).hexdigest())
        _check(json.dumps(line, sort_keys=True) == json.dumps(expected, sort_keys=True))
    if paragraphs:
        _validate_paragraphs(report["paragraphs"], lines, report["grid"])
    if field_pairs:
        _validate_field_pairs(report["field_pairs"], lines, report["grid"])
    if side_fields:
        _validate_side_fields(report["side_fields"], lines, gutter, grid,
                              unpaired_label_line_id=report.get("unpaired_label_line_id"))
    return report


def _validate_deskew(raw, page, pixels, configured, digest, *, paragraphs=False, field_pairs=False,
                     side_fields=False, allow_missing_value=False):
    from evaluation.deskew_reference import correct

    _check(raw.endswith(b"\n") and raw.count(b"\n") == 1)
    report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    _check(type(report) is dict)
    width, height = page.size
    raster, rows, slope, reason = correct(pixels, width, height, lambda: None)
    # Reconstruct the mapping independently. Every corrected column must
    # contain exactly the original samples surrounded by white fill.
    offsets = [(slope * x + 500) // 1000 for x in range(width)]
    shifts = [max(offsets[-1], 0) - offset for offset in offsets]
    _check(rows == height + max(shifts))
    for x, dy in enumerate(shifts):
        _check(raster[x::width] == b"\xff" * dy + pixels[x::width] + b"\xff" * (rows - height - dy))

    def envelope(box):
        x, y, w, h = box
        # A source column contributes iff its shifted interval intersects the box.
        columns = [i for i in range(x, x + w) if shifts[i] < y + h and shifts[i] + height > y]
        _check(bool(columns))
        left, right = columns[0], columns[-1]
        bounds = shifts[left], shifts[right]  # Monotone offsets, either sign.
        top, bottom = max(0, y - max(bounds)), min(height, y + h - min(bounds))
        return [left, top, right - left + 1, bottom - top]

    inner = json.dumps(report["draft"], separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    corrected = Image.frombytes("L", (width, rows), raster)
    draft = _validate((inner + "\n").encode(), corrected, raster, configured, digest,
                      paragraphs=paragraphs, field_pairs=field_pairs, side_fields=side_fields,
                      allow_missing_value=allow_missing_value)
    expected = dict(draft_version=2, baseline="deskew-v1", review_required=True, page=1,
                    width=width, height=height, page_sha256=sha256(pixels).hexdigest(),
                    transform=dict(slope_per_mille=slope, reason=reason),
                    source_detected=[envelope(box) for box in draft["detected"]],
                    draft=draft)
    _check(json.dumps(report, sort_keys=True) == json.dumps(expected, sort_keys=True))
    return report


def invoke(binary: Path, page: Image.Image, vision: Path | None, *, classify_script: bool = False,
           revcity: Path | None = None, revcity_pin: str | None = None,
           compare_lines: bool = False, deskew: bool = False, paragraphs: bool = False,
           field_pairs: bool = False, side_fields: bool = False,
           allow_missing_value: bool = False, public_layout: bool = False,
           revcity_evidence: bool = False) -> tuple[dict, int]:
    """Return a validated report and subprocess wall time in ms, or raise RuntimeError.

    Comparison requires both workers and excludes script routing. RevCity requires a runtime pin.
    Paragraphs, field pairs, and side fields are opt-in and appear only in the v1 draft.
    Missing-value recovery requires side fields and opts in to side-fields version 2.
    """
    try:
        _check(all(type(flag) is bool for flag in
                   (classify_script, compare_lines, deskew, paragraphs, field_pairs, side_fields,
                    allow_missing_value, public_layout, revcity_evidence)))
        _check(not revcity_evidence or revcity is not None)
        if public_layout:
            _check(vision is None and revcity is None and revcity_pin is None
                   and not any((classify_script, compare_lines, deskew, paragraphs,
                                field_pairs, side_fields, allow_missing_value)))
        _check(not allow_missing_value or side_fields)
        _check(not deskew or not (compare_lines or classify_script))
        if compare_lines:
            _check(not classify_script and vision is not None and isinstance(revcity, Path))
        if revcity is not None or revcity_pin is not None:
            _check((classify_script or compare_lines) and revcity is not None and _valid_pin(revcity_pin))
        _check(page.mode == "L" and all(1 <= n <= 10_000 for n in page.size)
               and page.width * page.height <= MAX_PIXELS)
        pixels = page.tobytes()
        page = Image.frombytes("L", page.size, pixels)  # Do not forward image metadata.
        png = BytesIO()
        page.save(png, "PNG")
        grant = "--allow-public-layout" if public_layout else "--allow-synthetic-draft"
        argv = [str(binary.absolute()), "draft", grant, "--page", "1"]
        digest = None
        if vision is not None:
            worker = os.path.abspath(vision)
            argv.extend(("--vision-worker", worker))
            digest = _worker_digest(worker)
            _check(digest is not None)
        options = {}
        if deskew:
            argv.append("--deskew")
        elif classify_script:
            argv.append("--classify-script")
            options["classify_script"] = True
        elif compare_lines:
            argv.append("--compare-lines")
            options["compare_lines"] = True
        if revcity is not None:
            revcity_worker = os.path.abspath(revcity)
            argv.extend(("--revcity-worker", revcity_worker, "--revcity-pin", revcity_pin))
            revcity_digest = _worker_digest(revcity_worker)
            _check(revcity_digest is not None)
            options.update(revcity_digest=revcity_digest, revcity_pin=revcity_pin)
        if revcity_evidence:
            argv.append("--revcity-evidence")
            options["revcity_evidence"] = True
        if paragraphs:
            argv.append("--paragraphs")
            options["paragraphs"] = True
        if field_pairs:
            argv.append("--field-pairs")
            options["field_pairs"] = True
        if side_fields:
            argv.append("--side-fields")
            options["side_fields"] = True
        if allow_missing_value:
            argv.append("--allow-missing-value")
            options["allow_missing_value"] = True
        with TemporaryDirectory(prefix="inkroute-page-") as cwd:
            start = monotonic()
            raw = _capture(argv, png.getvalue(), cwd)
            elapsed_ms = int((monotonic() - start) * 1000)
        if deskew:
            return _validate_deskew(raw, page, pixels, vision is not None, digest, **options), elapsed_ms
        return _validate(raw, page, pixels, vision is not None, digest, **options), elapsed_ms
    except (TimeoutError, subprocess.TimeoutExpired):
        raise RuntimeError("draft timed out") from None
    except (OSError, ValueError, TypeError, KeyError, RecursionError, EOFError, ImportError):
        raise RuntimeError("draft failed") from None
