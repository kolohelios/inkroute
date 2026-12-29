"""Portable protocol tests: no Kraken, network or weights."""

import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import worker


def frame(width=2, height=1, pixels=b"\x00\xff"):
    return struct.pack(">4sII", b"INK1", width, height) + pixels


class WorkerTests(unittest.TestCase):
    def test_invalid_frames_never_open_weights(self):
        with patch.object(worker, "verified_weights") as load:
            for bad in (b"", b"BAD!" + frame()[4:], frame()[:-1], frame() + b"x",
                        frame(0, 1, b""), frame(65, 1, bytes(65)), frame(2048, 2049)):
                self.assertEqual(worker.run(io.BytesIO(bad), io.BytesIO()), 2)
            load.assert_not_called()

    def test_missing_short_changed_and_oversized_weights_are_unavailable(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(worker, "ROOT", Path(directory)),
            patch.object(worker, "SIZE", 4),
            patch.object(worker, "SHA256", hashlib.sha256(b"test").hexdigest()),
            patch.object(worker, "recognize") as recognize,
        ):
            model = Path(directory) / worker.MODEL
            for data in (None, b"tes", b"Test", b"tests"):
                if data is not None:
                    model.write_bytes(data)
                output = io.BytesIO()
                self.assertEqual(worker.run(io.BytesIO(frame()), output), 3)
                self.assertEqual(output.getvalue(), b"")
            recognize.assert_not_called()
            model.write_bytes(b"test")
            self.assertEqual(worker.verified_weights(model), b"test")

    def test_runtime_mismatch_is_unavailable(self):
        with (
            patch.object(worker, "verified_weights", return_value=b"verified"),
            patch.object(worker, "check_runtime", side_effect=ValueError),
            patch.object(worker, "recognize") as recognize,
        ):
            self.assertEqual(worker.run(io.BytesIO(frame()), io.BytesIO()), 3)
            recognize.assert_not_called()

    def test_one_raw_candidate_or_no_partial_reply(self):
        with (
            patch.object(worker, "verified_weights", return_value=b"verified"),
            patch.object(worker, "check_runtime"),
            patch.object(worker, "recognize") as recognize,
        ):
            recognize.return_value = "  É\n"
            output = io.BytesIO()
            self.assertEqual(worker.run(io.BytesIO(frame()), output), 0)
            recognize.assert_called_once_with(b"verified", 2, 1, b"\x00\xff")
            self.assertEqual(json.loads(output.getvalue()), {"version": 1, "text": "  É\n"})
            recognize.return_value = "é" * 32768
            output = io.BytesIO()
            self.assertEqual(worker.run(io.BytesIO(frame()), output), 4)
            self.assertEqual(output.getvalue(), b"")


if __name__ == "__main__":
    unittest.main()
