"""Portable tests for the synthetic-page benchmark and draft protocol."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import page_runner, pages
from evaluation.page_fixtures import pages as fixtures
from evaluation.page_scores import score_page, summarize

KEYS = ("birth_certificate", "census", "letter", "parish_register", "degraded_print")
LAYOUT_COUNTS = {"pages", "geometry", "cell_localization_proxy", "cell_structure", "layout_statuses",
                 "layout_failures", "attempt_blocked_pages", "reasons", "statuses"}


def report_for(image, **changes):
    defaults = dict(layout_status="Unsplit", detected=[], uncovered=[[0, 0, *image.size]],
                    faint=[], gutter=None, grid=None, reason="unsplit", lines=[])
    return dict(draft_version=1, page=1, width=image.width, height=image.height,
                page_sha256=sha256(image.tobytes()).hexdigest(), review_required=True,
                baseline="print-grid-v6", **(defaults | changes))


def wire(report):
    return (json.dumps(report) + "\n").encode("utf-8")


class PageTests(unittest.TestCase):
    def test_portable_fixture_geometry_is_deterministic(self):
        first, second = (list(fixtures(native=False)) for _ in range(2))
        self.assertEqual(tuple(key for key, _, _ in first), KEYS)
        for (key, image, refs), (again, copy, copy_refs), count in zip(
                first, second, (6, 9, 7, 7, 6), strict=True):
            with self.subTest(fixture=key):
                self.assertEqual((again, copy_refs, copy.tobytes()), (key, refs, image.tobytes()))
                self.assertEqual((image.mode, image.size, len(refs)), ("L", (960, 1120), count))
                previous = []
                for slot in refs:
                    x, y, w, h = slot["box"]
                    self.assertTrue(0 <= x < x + w <= image.width and 0 <= y < y + h <= image.height)
                    self.assertEqual(slot["style"], "print")
                    self.assertTrue(all(x + w <= a or a + c <= x or y + h <= b or b + d <= y
                                        for a, b, c, d in previous))
                    previous.append(slot["box"])

    def test_benchmark_dispatch_and_layout_only_output(self):
        expected = list(fixtures(native=False))
        with TemporaryDirectory() as tmp:
            binary = Path(tmp) / "not-an-executable"
            binary.write_bytes(b"synthetic launcher")
            seen = []

            def capture(argv, png, cwd):
                self.assertEqual(argv, [str(binary.absolute()), "draft", "--allow-synthetic-draft",
                                        "--page", "1"])
                self.assertEqual(list(Path(cwd).iterdir()), [])
                key, source, _ = expected[len(seen)]
                with Image.open(BytesIO(png)) as image:
                    self.assertEqual((image.format, image.mode, image.size), ("PNG", "L", source.size))
                    self.assertEqual(image.info, {})
                    self.assertEqual(image.tobytes(), source.tobytes())
                seen.append(key)
                return wire(report_for(source))

            with patch.object(page_runner, "_capture", side_effect=capture):
                result = pages.benchmark(binary)
        self.assertEqual(tuple(seen), KEYS)
        self.assertEqual(tuple(row["fixture"] for row in result["pages"]), KEYS)
        self.assertEqual(result["mode"], "portable_layout_only")
        self.assertEqual((result["protocol"], result["baseline"], result["draft_version"]),
                         ("synthetic-pages-v2", "print-grid-v6", 1))
        totals = result["totals"]
        self.assertEqual((totals["pages"], totals["layout_failures"], totals["reasons"]),
                         (5, 5, {"unsplit": 5}))
        self.assertEqual((totals["geometry"]["references"], totals["geometry"]["missed"]), (35, 35))
        serialized = json.dumps(result, allow_nan=False)
        self.assertEqual(set(totals), LAYOUT_COUNTS)
        self.assertEqual(totals["cell_structure"], dict(total=6, correct=0, spurious=0))
        for row, (_, _, refs) in zip(result["pages"], expected, strict=True):
            self.assertEqual(set(row["counts"]), LAYOUT_COUNTS)
            self.assertEqual(row["counts"]["geometry"]["missed"], len(refs))
            self.assertEqual(row["counts"]["cell_structure"],
                             dict(total=sum(slot["cell"] is not None for slot in refs), correct=0, spurious=0))
            for slot in refs:
                self.assertNotIn(slot["text"], serialized)

    def test_compare_benchmark_projects_both_workers_and_counts_refusals(self):
        image = Image.new("L", (64, 64), 255)
        box = [3, 4, 20, 6]
        reference = [dict(box=box, style="print", field="name", cell=None, text="Vale")]
        line = dict(pixel_bounds=box, cell=None, text=None, status="comparison", attempts=[
            dict(engine="apple_vision", status="text", text="Vole"),
            dict(engine="revcity", status="text", text="Vale")])
        scanned = report_for(image, layout_status="Scanned", detected=[box], lines=[line], reason=None)
        with TemporaryDirectory() as tmp:
            worker = Path(tmp) / "inkroute-revcity"
            worker.write_bytes(b"worker")
            worker.chmod(0o700)
            vision = Path(tmp) / "vision"
            vision.write_bytes(b"vision")
            vision.chmod(0o700)
            for attempt, path in zip(line["attempts"], (vision, worker), strict=True):
                attempt["worker_sha256"] = sha256(path.read_bytes()).hexdigest()
            with (patch.object(pages, "pages", return_value=[(key, image, reference) for key in KEYS]),
                  patch.object(pages, "invoke", side_effect=[(scanned, 3)] * 4 + [(report_for(image), 2)]) as run):
                result = pages.benchmark(vision, vision, compare_lines=True, revcity=str(worker), revcity_pin="a" * 64)
                run.assert_called_with(vision, image, vision, compare_lines=True, revcity=worker, revcity_pin="a" * 64)
                run.side_effect = [(scanned, 3)]
                line["attempts"][1]["worker_sha256"] = "0" * 64
                with self.assertRaisesRegex(ValueError, "worker changed"):
                    pages.benchmark(vision, vision, compare_lines=True, revcity=worker, revcity_pin="a" * 64)
        self.assertEqual((result["mode"], result["baseline"]), ("comparison", "compare-lines-v2"))
        totals = result["totals"]
        self.assertEqual(totals["pairs"]["revcity_only_exact"], 4)
        self.assertEqual(totals["pairs"]["neither_exact"], 1)
        self.assertEqual(totals["apple_vision"]["char"], dict(edits=8, units=20))
        self.assertEqual(totals["revcity"]["char"], dict(edits=4, units=20))
        self.assertNotIn("Vole", json.dumps(result))

    def test_script_benchmark_counts_all_targets_and_attempts(self):
        image = Image.new("L", (64, 64), 255)
        boxes = [[3, y, 20, 6] for y in (3, 13, 23, 33, 43)]
        reference = [dict(box=box, style=style, field="other", cell=None, text="synthetic truth")
                     for box, style in zip(boxes[:4], ("print", "script", "script", "print"), strict=True)]
        lines = []
        for box, kind, engine in zip((boxes[0], *boxes[2:]),
                                     ("cursive_line", "unknown", "print", "print"),
                                     ("revcity", None, "apple_vision", "apple_vision"), strict=True):
            attempts = [dict(engine=engine, text="synthetic candidate")] if engine else []
            lines.append(dict(pixel_bounds=box, classification=dict(kind=kind), cell=None,
                              status="text" if engine else "manual",
                              text="synthetic candidate" if engine else None, attempts=attempts))
        report = report_for(image, layout_status="Scanned", reason=None,
                            detected=[line["pixel_bounds"] for line in lines], lines=lines)
        report["baseline"] = "script-slant-v2"
        expected = score_page(reference, report)
        routing = dict(print=dict(print=1, cursive_line=1, unknown=0, unmatched=0),
                       script=dict(print=0, cursive_line=0, unknown=1, unmatched=1))
        expected_counts = dict(expected, routing=routing,
                               attempts_by_engine={"revcity": 1, "apple_vision": 2})
        with TemporaryDirectory() as tmp:
            binary, vision, revcity = (Path(tmp) / name for name in ("launcher", "vision", "inkroute-revcity"))
            for path in (binary, vision, revcity):
                path.write_bytes(path.name.encode())
                path.chmod(0o700)
            with (patch.object(pages, "pages", return_value=[(key, image, reference) for key in KEYS]) as render,
                  patch.object(pages, "invoke", return_value=(report, 3)) as invoke):
                result = pages.benchmark(binary, vision, classify_script=True, revcity=revcity,
                                         revcity_pin="A" * 64)
                render.assert_called_once_with(native=True)
                self.assertEqual(invoke.call_count, 5)
                for call in invoke.call_args_list:
                    self.assertEqual(call.args, (binary, image, vision))
                    self.assertEqual(call.kwargs, dict(classify_script=True, revcity=revcity,
                                                      revcity_pin="A" * 64))
                invoke.reset_mock()
                vision_only = pages.benchmark(binary, vision, classify_script=True)
                invoke.assert_called_with(binary, image, vision, classify_script=True,
                                          revcity=None, revcity_pin=None)
                self.assertIsNone(vision_only["revcity_worker_sha256"])
                self.assertIsNone(vision_only["revcity_runtime_sha256"])
                invoke.reset_mock()
                baseline = pages.benchmark(binary, vision)
                self.assertEqual(invoke.call_count, 5)
                for call in invoke.call_args_list:
                    self.assertEqual((call.args, call.kwargs), ((binary, image, vision), {}))
                self.assertEqual(baseline["mode"], "vision")
                self.assertNotIn("revcity_worker_sha256", baseline)
                self.assertEqual(baseline["totals"], summarize([expected] * 5))
            self.assertEqual(result["revcity_worker_sha256"], sha256(revcity.read_bytes()).hexdigest())
            serialized = json.dumps(result, allow_nan=False)
            self.assertNotIn(tmp, serialized)
        self.assertNotIn("synthetic truth", serialized)
        self.assertNotIn("synthetic candidate", serialized)
        self.assertEqual((result["mode"], result["baseline"], result["revcity_runtime_sha256"]),
                         ("script_routing", "script-slant-v2", "a" * 64))
        self.assertEqual(tuple(row["fixture"] for row in result["pages"]), KEYS)
        self.assertEqual([row["counts"] for row in result["pages"]], [expected_counts] * 5)
        self.assertEqual(result["totals"], dict(baseline["totals"],
                         routing={style: {kind: n * 5 for kind, n in row.items()}
                                  for style, row in routing.items()},
                         attempts_by_engine={"revcity": 5, "apple_vision": 10}))

    def test_script_routing_requires_one_to_one_localization_and_an_emitted_line(self):
        reference = [dict(box=[x, 0, 10, 10], style="print", text="", field="other", cell=None)
                     for x in (0, 20, 40, 60, 80)]
        # Split the first target, merge the next two, and barely touch the fourth.
        # The fifth is localized but its line was not emitted.
        detected = [[0, 0, 5, 10], [5, 0, 5, 10], [20, 0, 30, 10], [69, 0, 10, 10], [80, 0, 10, 10]]
        report = dict(detected=detected, layout_status="Scanned", reason="attempt_limit",
                      lines=[dict(pixel_bounds=box, classification=dict(kind="print"), attempts=[],
                                  text=None, status="manual", cell=None) for box in detected[:-1]])
        geometry = score_page(reference, report)["geometry"]
        self.assertEqual([geometry[k] for k in ("split", "merged", "weak_overlap", "matches")], [1] * 4)
        routing = pages._score_routing(reference, report)["routing"]
        self.assertEqual(routing["print"], dict(print=0, cursive_line=0, unknown=0, unmatched=5))

    def test_invalid_script_options_stop_before_rendering(self):
        binary, vision = Path("unused-launcher"), Path("unused-vision")
        worker, pin = Path("/synthetic/inkroute-revcity"), "a" * 64
        invalid = (dict(vision=None), dict(revcity=worker), dict(revcity_pin=pin),
                   dict(compare_lines=True), dict(compare_lines=True, classify_script=False),
                   dict(classify_script=False, revcity=worker, revcity_pin=pin),
                   dict(revcity=Path("relative"), revcity_pin=pin),
                   dict(revcity=worker, revcity_pin="g" * 64),
                   dict(revcity=worker, revcity_pin="a" * 63))
        with patch.object(pages, "pages") as render:
            for change in invalid:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    pages.benchmark(binary, **(dict(vision=vision, classify_script=True) | change))
            render.assert_not_called()

    def test_script_cli_options_and_redacted_errors(self):
        argv = ["/synthetic/launcher", "--vision", "/synthetic/vision", "--classify-script",
                "--revcity-worker", "/synthetic/inkroute-revcity", "--revcity-pin", "b" * 64]
        with patch.object(pages, "benchmark", return_value={"mode": "script_routing"}) as run:
            with redirect_stdout(StringIO()) as output:
                pages.main(argv)
            self.assertEqual(json.loads(output.getvalue()), {"mode": "script_routing"})
            run.assert_called_once_with(Path(argv[0]), Path(argv[2]), classify_script=True, compare_lines=False,
                                        pen=False, revcity=Path(argv[5]), revcity_pin=argv[7])
        for invalid in (argv[:-2], argv[:3] + argv[4:], argv[:1] + argv[3:], argv + ["/synthetic/document"]):
            with (self.subTest(invalid=invalid), redirect_stdout(StringIO()) as output,
                  redirect_stderr(StringIO()) as diagnostic, self.assertRaises(SystemExit)):
                pages.main(invalid)
            self.assertEqual(output.getvalue(), "")
            self.assertNotIn("/synthetic/", diagnostic.getvalue())

    def test_benchmark_raises_on_bad_cli_reply(self):
        _, first, _ = next(fixtures(native=False))
        replies = [wire(report_for(first)), b"bad\n"]
        with patch.object(page_runner, "_capture", side_effect=replies) as capture:
            with self.assertRaisesRegex(RuntimeError, "draft failed"):
                pages.benchmark(Path("unused-launcher"))
        self.assertEqual(capture.call_count, 2)

    def test_validate_requires_grid(self):
        image = Image.new("L", (10, 10), 255)
        report = report_for(image)
        del report["grid"]
        with self.assertRaisesRegex(ValueError, "invalid draft"):
            page_runner._validate(wire(report), image, image.tobytes(), False, None)

    def test_validate_unresolved_grid_reason(self):
        image = Image.new("L", (10, 10), 255)
        pixels = image.tobytes()
        report = report_for(image, layout_status="UnresolvedGrid", reason="unresolved_grid")
        self.assertEqual(page_runner._validate(wire(report), image, pixels, False, None), report)
        with self.assertRaisesRegex(ValueError, "invalid draft"):
            page_runner._validate(wire(dict(report, reason="unsplit")), image, pixels, False, None)

    def test_validate_grid_cell_identity_is_independent_of_page_column(self):
        image = Image.new("L", (10, 10), 255)
        pixels = image.tobytes()
        grid = dict(horizontal=[[1, 2], [8, 9]], vertical=[[0, 1], [3, 4], [9, 10]])
        box = [4, 3, 5, 2]
        uncovered = [[0, 0, 10, 3], [0, 3, 4, 2], [9, 3, 1, 2], [0, 5, 10, 5]]
        line = dict(id="line-1", region=dict(id="line-1", kind="print", bbox=[4000, 3000, 5000, 2000]),
                    pixel_bounds=box, column=1, cell=[1, 2], detection="primary", policy="local-lines-v1",
                    origin="detected", action="manual", engines=[], missing=["apple_vision"],
                    status="manual", text=None, attempts=[])
        report = report_for(image, layout_status="Scanned", detected=[box], uncovered=uncovered,
                            grid=grid, reason=None, lines=[line])
        # Grid geometry and ink validation belong to the consumer; test the handoff.
        with patch.object(page_runner, "_validate_layout", return_value=(
                "Scanned", [box], uncovered, [], None, [1], grid, [[1, 2]])) as validate:
            self.assertEqual(page_runner._validate(wire(report), image, pixels, False, None), report)
            data, width, height, source = validate.call_args.args
            self.assertEqual((width, height, source), (*image.size, pixels))
            self.assertEqual(json.loads(data), dict(status="Scanned", lines=[box], uncovered=uncovered,
                                                    faint=[], gutter=None, grid=grid))
            for change in ({"cell": [1, 1]}, {"cell": [True, 2]}, {"cell": None}, {"column": 2}):
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, "invalid draft"):
                    invalid = dict(report, lines=[line | change])
                    page_runner._validate(wire(invalid), image, pixels, False, None)

    def test_validate_manual_line_rejects_candidate_text(self):
        image = Image.new("L", (10, 10), 255)
        image.paste(0, (0, 2, 10, 4))
        box = [0, 2, 10, 2]
        line = dict(id="line-1", region=dict(id="line-1", kind="print", bbox=[0, 2000, 10000, 2000]),
                    pixel_bounds=box, column=1, cell=None, detection="primary", policy="local-lines-v1",
                    origin="detected", action="manual", engines=[], missing=["apple_vision"],
                    status="manual", text=None, attempts=[])
        report = report_for(image, layout_status="Scanned", detected=[box],
                            uncovered=[[0, 0, 10, 2], [0, 4, 10, 6]], reason=None, lines=[line])
        self.assertEqual(page_runner._validate(wire(report), image, image.tobytes(), False, None), report)
        line["text"] = "unrequested candidate"
        with self.assertRaisesRegex(ValueError, "invalid draft"):
            page_runner._validate(wire(report), image, image.tobytes(), False, None)
