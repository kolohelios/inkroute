import hashlib
import io
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import worker


def crop(width, height, pixels, magic=b"INK1"):
    return struct.pack(">4sII", magic, width, height) + pixels


class CropTests(unittest.TestCase):
    def test_exact_crop(self):
        self.assertEqual(worker.read_crop(io.BytesIO(crop(2, 1, b"\0\xff"))), (2, 1, b"\0\xff"))

    def test_bad_crops(self):
        for data in (b"INK1", crop(1, 1, b""), crop(1, 1, b"ab"), crop(0, 0, b""),
                     crop(1, 2, b""), crop(17, 1, b""), crop(4096, 1025, b""),
                     crop(1, 1, b"a", b"INK2")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                worker.read_crop(io.BytesIO(data))


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp).resolve() / "runtime"
        (self.root / "deps").mkdir(parents=True)
        assets = {}
        for name in worker.ASSETS:
            data = name.encode("ascii")
            (self.root / name).write_bytes(data)
            assets[name] = hashlib.sha256(data).hexdigest()
        self.enterContext(patch.dict(worker.ASSETS, assets))
        self.runtime = str(self.root)

    def test_pin_includes_dep_names_contents_and_empty_dirs(self):
        before = worker.tree_pin(self.runtime)
        (self.root / "deps" / "empty").mkdir()
        dep = self.root / "deps" / "dep"
        dep.write_bytes(b"a")
        installed = worker.tree_pin(self.runtime)
        self.assertNotEqual(installed, before)
        self.assertEqual(installed, worker.tree_pin(self.runtime))
        dep.write_bytes(b"b")
        self.assertNotEqual(installed, worker.tree_pin(self.runtime))
        dep.write_bytes(b"a")
        dep.rename(dep.with_name("renamed"))
        self.assertNotEqual(installed, worker.tree_pin(self.runtime))

    def test_rejects_noncanonical_paths_and_links(self):
        alias = self.root.with_name("alias")
        alias.symlink_to(self.root, target_is_directory=True)
        for path in (str(alias), self.runtime + "/", self.runtime + "/deps/..", "runtime"):
            with self.subTest(path=path), self.assertRaises(worker.IntegrityError):
                worker.tree_pin(path)
        dep = self.root / "deps" / "link"
        target = self.root / "tokenizer.json"
        dep.symlink_to(target)
        with self.assertRaises(worker.IntegrityError):
            worker.tree_pin(self.runtime)
        dep.unlink()
        os.link(target, dep)
        with self.assertRaises(worker.IntegrityError):
            worker.tree_pin(self.runtime)

    def test_rejects_asset_changes_and_entry_limit(self):
        with patch.object(worker, "MAX_ENTRIES", 3), self.assertRaises(worker.IntegrityError):
            worker.tree_pin(self.runtime)
        (self.root / "tokenizer.json").write_bytes(b"changed")
        with self.assertRaises(worker.IntegrityError):
            worker.tree_pin(self.runtime)

    def test_inspect_and_verify(self):
        pin = worker.tree_pin(self.runtime)
        output = io.StringIO()
        with patch.object(worker.sys, "stdout", output), patch.object(worker, "recognize") as run:
            self.assertEqual(worker.main(["--inspect", self.runtime]), 0)
            self.assertEqual(worker.main(["--verify", self.runtime, pin]), 0)
            self.assertEqual(worker.main(["--verify", self.runtime, "G" * 64]), 3)
            self.assertEqual(worker.main(["--verify", self.runtime, "0" * 64]), 3)
        self.assertEqual(output.getvalue(), pin + "\n")
        run.assert_not_called()

    def test_failed_inference_requires_an_intact_installation(self):
        pin = worker.tree_pin(self.runtime)
        output = io.StringIO()
        with (patch.object(worker.sys, "stdout", output),
              patch.object(worker.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(crop(1, 1, b"a")))),
              patch.object(worker, "recognize", side_effect=ValueError("missing EOS")) as run):
            self.assertEqual(worker.main([self.runtime, "0" * 64]), 3)
            run.assert_not_called()
            self.assertEqual(worker.main([self.runtime, pin]), 0)
        self.assertEqual(output.getvalue(), '{"version":1,"failure":"failed"}\n')

    def test_recognition_rechecks_before_reply(self):
        pin = worker.tree_pin(self.runtime)
        output = io.StringIO()

        def recognize(runtime, image):
            (self.root / "deps" / "modified").touch()
            return "not emitted"

        with (patch.object(worker.sys, "stdout", output),
              patch.object(worker.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(crop(1, 1, b"a")))),
              patch.object(worker, "recognize", side_effect=recognize) as run):
            self.assertEqual(worker.main([self.runtime, pin]), 3)
        self.assertEqual(output.getvalue(), "")
        run.assert_called_once_with(self.runtime, (1, 1, b"a"))


class DecodeTests(unittest.TestCase):
    def test_greedy_tokens_and_eos(self):
        logits = Mock(ndim=1, size=5)
        logits.argmax.side_effect = [0, 3, 1, 4, 2]
        decoder = Mock()
        decoder.run.return_value = [{(0, -1): logits}]
        np = Mock()
        np.isfinite.return_value.all.return_value = True
        np.array.side_effect = lambda rows, dtype: [row.copy() for row in rows]
        vocab = [["ignored"]] * 3 + [["\u2581\u2581hello"], ["\u2581world"]]
        self.assertEqual(worker.decode(decoder, "hidden", vocab, np), " hello world")
        self.assertEqual(decoder.run.call_args.args, (
            ["logits"], {"encoder_hidden_states": "hidden", "input_ids": [[2, 0, 3, 1, 4]]},
        ))
        logits.argmax.side_effect = None
        logits.argmax.return_value = 3
        decoder.run.reset_mock()
        with self.assertRaises(ValueError):
            worker.decode(decoder, "hidden", vocab, np)
        self.assertEqual(decoder.run.call_count, 48)


if __name__ == "__main__":
    unittest.main()
