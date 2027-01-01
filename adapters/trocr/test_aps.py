import hashlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import aps


def frame(pixels=b"a", width=1, height=1):
    return struct.pack(">4sII", b"INK1", width, height) + pixels


def batch(*frames, count=None, magic=b"APS1"):
    return struct.pack(">4sI", magic, len(frames) if count is None else count) + b"".join(frames)


class BatchTests(unittest.TestCase):
    def test_count_and_exact_framing(self):
        self.assertEqual(aps.read_batch(io.BytesIO(batch(*[frame()] * 12))), [(1, 1, b"a")] * 12)
        for data in (b"APS1", batch(), batch(frame(), count=13), batch(frame(), count=2),
                     batch(frame(), magic=b"APS2"), batch(frame(b"")),
                     batch(frame(width=17)), batch(frame()) + b"x"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                aps.read_batch(io.BytesIO(data))

    def test_cumulative_pixel_limit(self):
        half = frame(b"a" * (2048 * 1024), 2048, 1024)
        self.assertEqual(len(aps.read_batch(io.BytesIO(batch(half, half)))), 2)
        # Reject on the extra crop's header, before reading its payload.
        stream = io.BytesIO(batch(half, half, frame()))
        with self.assertRaisesRegex(ValueError, "batch pixel limit"):
            aps.read_batch(stream)
        self.assertEqual(stream.read(), b"a")


class WorkerTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp).resolve() / "runtime"
        (self.root / "deps").mkdir(parents=True)
        for name in aps.ASSETS:
            (self.root / name).write_bytes(b"a")
        self.enterContext(patch.dict(aps.ASSETS, dict.fromkeys(aps.ASSETS, hashlib.sha256(b"a").hexdigest())))
        self.runtime = str(self.root)
        self.pin = aps.worker.tree_pin(self.runtime, **aps.tree_options())

    def invoke(self, args, data=b""):
        output = io.StringIO()
        with (patch.object(aps.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(data))),
              patch.object(aps.sys, "stdout", output)):
            status = aps.main(args)
        return status, output.getvalue()

    def test_inspect_verify_and_drift(self):
        self.assertEqual(self.invoke(["--inspect", self.runtime]), (0, self.pin + "\n"))
        self.assertEqual(self.invoke(["--verify", self.runtime, self.pin]), (0, ""))
        self.assertNotEqual(aps.worker.tree_pin(self.runtime, assets=aps.ASSETS), self.pin)
        (self.root / "deps" / "extra").touch()
        self.assertEqual(self.invoke(["--verify", self.runtime, self.pin]), (3, ""))

    def test_only_root_weights_get_higher_file_limit(self):
        payload = b"ab"
        (self.root / "model.safetensors").write_bytes(payload)
        with (patch.object(aps.worker, "MAX_FILE_BYTES", 1), patch.object(aps, "MODEL_BYTES", 2),
              patch.dict(aps.ASSETS, {"model.safetensors": hashlib.sha256(payload).hexdigest()})):
            self.assertEqual(self.invoke(["--inspect", self.runtime])[0], 0)
            with patch.object(aps.worker, "MAX_TREE_BYTES", 6):
                self.assertEqual(self.invoke(["--inspect", self.runtime]), (3, ""))
            (self.root / "deps" / "model.safetensors").write_bytes(payload)
            self.assertEqual(self.invoke(["--inspect", self.runtime]), (3, ""))

    def test_links_rejected(self):
        link = self.root / "deps" / "link"
        target = self.root / "config.json"
        link.symlink_to(target)
        self.assertEqual(self.invoke(["--inspect", self.runtime]), (3, ""))
        link.unlink()
        os.link(target, link)
        self.assertEqual(self.invoke(["--inspect", self.runtime]), (3, ""))

    def test_invalid_input_never_loads(self):
        with patch.object(aps, "load") as load:
            self.assertEqual(self.invoke([self.runtime, "0" * 64], batch(frame())), (3, ""))
            self.assertEqual(self.invoke([self.runtime, self.pin], batch(frame()) + b"x"), (1, ""))
        load.assert_not_called()

    def test_order_group_errors_missing_eos_and_decode_errors(self):
        generate = Mock(side_effect=[[[2, 3, 2], [2, 4], [2, 5, 2], [2, 6, 2]],
                                     ValueError("group failed"), [[2, 7, 2]]])
        tokenizer = Mock()
        tokenizer.decode.side_effect = ["first", ValueError("decode failed"), "fourth", "last"]
        data = batch(*(frame(bytes([i])) for i in range(9)))
        with patch.object(aps, "load", return_value=(generate, tokenizer)) as load:
            status, output = self.invoke([self.runtime, self.pin], data)
        load.assert_called_once_with(self.runtime)
        self.assertEqual([c.args[0] for c in generate.call_args_list],
                         [[(1, 1, bytes([i])) for i in range(start, min(start + 4, 9))]
                          for start in (0, 4, 8)])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output), {"version": 1, "readings": [
            {"text": text} for text in ["first", None, None, "fourth", None, None, None, None, "last"]
        ]})

    def test_inference_failure_only_emitted_if_pin_survives(self):
        args = [self.runtime, self.pin]
        data = batch(frame())
        with patch.object(aps, "load", side_effect=ValueError("failed")):
            self.assertEqual(self.invoke(args, data), (0, '{"version":1,"readings":[{"text":null}]}\n'))

        def drift(_runtime):
            (self.root / "deps" / "modified").touch()
            raise ValueError("failed")

        with patch.object(aps, "load", side_effect=drift):
            self.assertEqual(self.invoke(args, data), (3, ""))


if __name__ == "__main__":
    unittest.main()
