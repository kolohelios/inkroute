"""Private Rust deskew transport: fail closed on malformed or cancelled work."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from consumer import deskew


class DeskewTransportTest(unittest.TestCase):
    def test_header_and_raster_must_agree(self):
        pixels = bytes(101 * 8)
        raster = bytes(range(101)) * 18  # Contains embedded LF bytes.
        with patch.object(deskew, "invoke") as invoke:
            def run(raw):
                invoke.return_value = raw
                return deskew.correct("/layout", pixels, 101, 8, lambda: None, 42)

            header = b'{"slope":-100,"reason":"corrected"}\n'
            self.assertEqual(run(header + raster), (raster, 18, -100, "corrected"))
            self.assertEqual(invoke.call_args.kwargs["timeout"], 42)
            unchanged = b'{"slope":0,"reason":"no_skew"}\n'
            self.assertIs(run(unchanged)[0], pixels)
            for bad in (b"", unchanged[:-1], unchanged + b"x", header + raster[:-1],
                        header + raster + b"x", b'{"slope":false,"reason":"no_skew"}\n',
                        b'{"slope":0,"slope":0,"reason":"no_skew"}\n',
                        b'{"slope":0,"reason":"corrected"}\n',
                        b'{"slope":121,"reason":"corrected"}\n' + bytes(101 * 20),
                        b'{"slope":100,"reason":"no_skew"}\n' + raster):
                with self.subTest(header=bad[:48]), self.assertRaises(ValueError):
                    run(bad)

    def test_source_mapping_is_batched_and_bounded(self):
        boxes = [[5, 4, 18, 3]]
        permit = object()
        with patch.object(deskew, "invoke") as invoke:
            def mapped(slope):
                return deskew.source_bounds("/layout", boxes, 101, 8, slope, permit, 29)

            self.assertEqual(mapped(0), boxes)
            invoke.assert_not_called()
            invoke.return_value = b"[[5,3,18,4]]"
            self.assertEqual(mapped(-100), [[5, 3, 18, 4]])
            self.assertIs(invoke.call_args.kwargs["permit"], permit)
            self.assertEqual(json.loads(invoke.call_args.args[1]),
                             dict(width=101, height=8, boxes=boxes, slope=-100))
            for bad in ([], [None], [[4, 1, 18, 2]], [[5, 3, 18, 6]], [[5, 1, 4, True]]):
                invoke.return_value = json.dumps(bad).encode()
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    mapped(-100)

    def test_cancellation_before_and_during_preprocessing(self):
        with TemporaryDirectory() as root:
            helper = Path(root) / "layout"
            marker = Path(root) / "started"
            helper.write_text(f'#!/bin/sh\n: > "{marker}"\nexec /bin/sleep 30\n')
            helper.chmod(0o700)
            for before in (True, False):
                def check():
                    if before or marker.exists():
                        raise InterruptedError

                start = time.monotonic()
                with self.assertRaises(InterruptedError):
                    deskew.correct(helper, bytes(100), 10, 10, check, 5)
                self.assertEqual(marker.exists(), not before)
                self.assertLess(time.monotonic() - start, 5)
