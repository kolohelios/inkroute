"""Portable tests for the synthetic-page benchmark and draft protocol."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import page_runner, pages
from evaluation.page_fixtures import pages as fixtures

KEYS = ("birth_certificate", "census", "letter", "parish_register", "degraded_print")
LAYOUT_COUNTS = {"pages", "geometry", "cell_localization_proxy", "cell_structure", "layout_statuses",
                 "layout_failures", "attempt_blocked_pages", "reasons", "statuses"}


def report_for(image, **changes):
    defaults = dict(layout_status="Unsplit", detected=[], uncovered=[[0, 0, *image.size]],
                    faint=[], gutter=None, grid=None, reason="unsplit", lines=[])
    return dict(draft_version=1, page=1, width=image.width, height=image.height,
                page_sha256=sha256(image.tobytes()).hexdigest(), review_required=True,
                baseline="print-grid-v5", **(defaults | changes))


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
                         ("synthetic-pages-v2", "print-grid-v5", 1))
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
