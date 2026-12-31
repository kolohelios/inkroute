"""Synthetic checks for the offline dense-grid detector protocol."""

from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import dense_grid


_SIZE = (101, 200)
_REPLY = dict(version=1, width=101, height=200, drift=-5, lean=1,
              horizontal=list(range(10, 111, 20)), vertical=[5, 50, 95],
              rows=[[5, y, 90, 25] for y in range(5, 105, 20)],
              writing=[[5, y, 90, 30] for y in range(10, 110, 20)])
_EMPTY = dict(_REPLY, horizontal=[], vertical=[], rows=[], writing=[], drift=0, lean=0)


def _encode(report):
    return json.dumps(report).encode("utf-8")


class DenseGridTests(unittest.TestCase):
    def test_detector_receives_only_grayscale_png(self):
        image = Image.new("RGB", _SIZE, (20, 80, 140))
        image.info["comment"] = "synthetic metadata"
        detector = Path("/synthetic/detector")
        with patch.object(dense_grid.subprocess, "run") as run:
            run.return_value.stdout = _encode(_REPLY)
            self.assertEqual(dense_grid.invoke(detector, image), _REPLY)
        run.assert_called_once()
        self.assertEqual(run.call_args.args, ([str(detector.resolve())],))
        options = run.call_args.kwargs
        self.assertGreater(options["timeout"], 0)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertTrue(options["check"])
        with Image.open(BytesIO(options["input"])) as sent:
            self.assertEqual((sent.format, sent.mode, sent.size, sent.info), ("PNG", "L", _SIZE, {}))
            self.assertEqual(sent.tobytes(), image.convert("L").tobytes())

    def test_rejects_invalid_replies(self):
        for changes in (
            dict(extra=0), dict(version=True), dict(version=2), dict(width=101.0),
            dict(height=199), dict(drift=-6), dict(drift=6), dict(drift=False),
            dict(horizontal=[10, 10]), dict(horizontal=[20, 10]), dict(horizontal=[10, 200]),
            dict(horizontal=list(range(130))), dict(vertical=[5, 101]), dict(vertical=[-1, 95]),
            dict(vertical=[False, 95]), dict(vertical=[5]), dict(rows=[]), dict(rows=None),
            dict(rows=[[5, 5, 0, 15]]), dict(rows=[[5, 5, 97, 15]]),
            dict(rows=[[5, -1, 90, 15]]), dict(rows=[[5, 199, 90, 2]]),
            dict(rows=[[5, 5, 90, True]]), dict(lean=11), dict(lean=True),
            dict(writing=_REPLY["rows"]), dict(rows=_REPLY["writing"]), dict(rows=_REPLY["rows"][::-1]),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                dense_grid._validate(_encode(dict(_REPLY, **changes)), _SIZE)
        for raw in (b"{}", b"[]", b"\xff", b'{"version":1,' + _encode(_REPLY)[1:],
                    _encode(_REPLY) + b"{}"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                dense_grid._validate(raw, _SIZE)

    def test_empty_and_maximum_rule_lists(self):
        self.assertEqual(dense_grid._validate(_encode(_EMPTY), _SIZE), _EMPTY)
        maximum = dict(_REPLY, width=129, vertical=list(range(129)),
                       rows=[[0, y, 128, 25] for y in range(5, 105, 20)],
                       writing=[[0, y, 128, 30] for y in range(10, 110, 20)])
        self.assertEqual(dense_grid._validate(_encode(maximum), (129, 200)), maximum)
        self.assertRaises(ValueError, dense_grid._validate,
                          _encode(dict(maximum, width=130, vertical=list(range(130)))), (130, 200))

    def test_counts_in_source_coordinates_without_exporting_geometry(self):
        image = Image.new("L", _SIZE)
        reference = [_REPLY["rows"][0]] + [[0, y, 1, 1] for y in range(30, 59)]
        fixtures = [(f"synthetic-{i}", image, reference if i else reference[:-1]) for i in range(10)]
        with (patch.object(dense_grid, "training_pages", return_value=fixtures),
              patch.object(dense_grid, "_worker_digest", return_value="a" * 64),
              patch.object(dense_grid, "invoke", side_effect=[_REPLY] + [_EMPTY] * 9)):
            result = dense_grid.benchmark(Path("/detector"), Path("/cache"))
        self.assertEqual(len(result["pages"]), 10)
        self.assertEqual(result["pages"][0]["counts"]["rows"], dict(
            references=29, proposals=5, matches=1, unmatched_references=28,
            unmatched_proposals=4, inversions=0, order_pairs=0))
        self.assertEqual(result["totals"]["rows"]["unmatched_references"], 298)
        self.assertEqual(result["totals"]["writing"]["proposals"], 5)
        self.assertNotIn(b"[[", _encode(result))

    def test_timeout_produces_no_report_or_raw_diagnostics(self):
        failure = subprocess.TimeoutExpired("synthetic-path", 30, output=b"synthetic-output")
        with (patch.object(dense_grid, "cache_dir", return_value=Path("/cache")),
              patch.object(dense_grid, "benchmark", side_effect=failure),
              redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as err,
              self.assertRaises(SystemExit) as exit_):
            dense_grid.main(["--detector", "/detector"])
        self.assertEqual(exit_.exception.code, 1)
        self.assertEqual(output.getvalue(), "")
        self.assertNotIn("synthetic", err.getvalue())
