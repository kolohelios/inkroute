"""Synthetic checks only; no public corpus or network required."""

from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import page_runner, popp


class PoppTests(unittest.TestCase):
    def test_complete_page_without_annotations_or_workers(self):
        page = Image.new("L", (100, 300), 247)
        page.info["comment"] = "reference"
        binary = Path("/trusted/draft")
        with (patch.object(page_runner, "_capture", return_value=b"report") as capture,
              patch.object(page_runner, "_validate") as validate):
            page_runner.invoke(binary, page, None, public_layout=True)
            argv, png, _ = capture.call_args.args
            self.assertEqual(argv, [str(binary), "draft", "--allow-public-layout", "--page", "1"])
            with Image.open(BytesIO(png)) as sent:
                self.assertEqual((sent.size, sent.tobytes(), sent.info), (page.size, page.tobytes(), {}))
            validate.assert_called_once()
            raw, raster, pixels, configured, digest = validate.call_args.args
            self.assertEqual((raw, configured, digest), (b"report", False, None))
            self.assertEqual(raster.tobytes(), page.tobytes())
            self.assertEqual(pixels, page.tobytes())
            for worker, opts in ((Path("/worker"), {}), (None, dict(deskew=True))):
                with self.assertRaises(RuntimeError):
                    page_runner.invoke(binary, page, worker, public_layout=True, **opts)
            capture.assert_called_once()

    def test_refusals_and_blocked_detections_remain_in_totals(self):
        image = Image.new("L", (100, 300), 255)
        rows = [[0, i * 10, 100, 10] for i in range(30)]
        fixtures = [(str(i), image, rows if i else rows[:-1]) for i in range(10)]
        empty = dict(reason="unsplit", layout_status="Unsplit", detected=[], page_sha256="a" * 64)
        blocked = dict(empty, reason="attempt_limit", layout_status="Scanned",
                       detected=rows + [[0, 0, 1, 1]] * 3)
        with (patch.object(popp, "training_pages", return_value=fixtures),
              patch.object(popp, "_worker_digest", return_value="b" * 64),
              patch.object(popp, "invoke", side_effect=[(empty, 1)] * 9 + [(blocked, 1)]) as invoke):
            result = popp.benchmark(Path("/draft"), Path("/cache"))
        self.assertEqual(invoke.call_count, 10)
        for call in invoke.call_args_list:
            self.assertEqual(call.args, (Path("/draft"), image, None))
            self.assertEqual(call.kwargs, {"public_layout": True})
        self.assertEqual(result["reasons"], {"unsplit": 9, "attempt_limit": 1})
        self.assertEqual(result["totals"]["matches"], 30)
        self.assertEqual(result["totals"]["unmatched_references"], 269)
        self.assertEqual(result["unboxed_slots"], 1)

    def test_no_implicit_download_or_partial_report(self):
        with (patch.object(popp, "fetch") as fetch,
              patch.object(popp, "benchmark", side_effect=ValueError("sensitive detail")),
              redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as err,
              self.assertRaises(SystemExit) as failure):
            popp.main(["--draft", "/fake"])
        self.assertEqual(failure.exception.code, 1)
        self.assertNotIn("sensitive detail", err.getvalue())
        self.assertEqual(output.getvalue(), "")
        fetch.assert_not_called()
