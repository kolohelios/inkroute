"""Portable protocol tests: no Kraken, network or weights."""

import hashlib
import io
import json
from pathlib import Path
import struct
from types import SimpleNamespace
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
        scratch = Path.cwd() / "private-scratch"
        model = scratch / worker.MODEL
        with (
            patch.object(Path, "cwd", return_value=scratch),
            patch.object(Path, "open", autospec=True) as open_model,
            patch.object(worker, "SIZE", 4),
            patch.object(worker, "SHA256", hashlib.sha256(b"test").hexdigest()),
            patch.object(worker, "check_runtime"),
            patch.object(worker, "recognize", return_value="") as recognize,
        ):
            for data in (None, b"tes", b"Test", b"tests"):
                open_model.side_effect = FileNotFoundError if data is None else None
                open_model.return_value = io.BytesIO(data or b"")
                output = io.BytesIO()
                self.assertEqual(worker.run(io.BytesIO(frame()), output), 3)
                self.assertEqual(output.getvalue(), b"")
            recognize.assert_not_called()
            open_model.reset_mock()
            open_model.return_value = io.BytesIO(b"test")
            self.assertEqual(worker.run(io.BytesIO(frame()), io.BytesIO()), 0)
            open_model.assert_called_once_with(model, "rb")
            recognize.assert_called_once_with(model, 2, 1, b"\x00\xff")

    def test_runtime_mismatch_is_unavailable(self):
        with (
            patch.object(worker, "verified_weights"),
            patch.object(worker, "check_runtime", side_effect=ValueError),
            patch.object(worker, "recognize") as recognize,
        ):
            self.assertEqual(worker.run(io.BytesIO(frame()), io.BytesIO()), 3)
            recognize.assert_not_called()

    def test_one_raw_candidate_or_no_partial_reply(self):
        with (
            patch.object(worker, "verified_weights") as verify,
            patch.object(worker, "check_runtime"),
            patch.object(worker, "recognize") as recognize,
        ):
            recognize.return_value = "  É\n"
            output = io.BytesIO()
            self.assertEqual(worker.run(io.BytesIO(frame()), output), 0)
            model = Path.cwd() / worker.MODEL
            verify.assert_called_once_with(model)
            recognize.assert_called_once_with(model, 2, 1, b"\x00\xff")
            self.assertEqual(json.loads(output.getvalue()), {"version": 1, "text": "  É\n"})
            recognize.return_value = "é" * 32768
            output = io.BytesIO()
            self.assertEqual(worker.run(io.BytesIO(frame()), output), 4)
            self.assertEqual(output.getvalue(), b"")


def fake_net(rows, labels, *, shape=None, **codec_fields):
    class Rows(list):
        pass

    emissions = Rows(rows)
    emissions.shape = shape if shape is not None else (len(rows), len(rows[0]))
    return SimpleNamespace(
        outputs=[SimpleNamespace(T=emissions)],
        codec=SimpleNamespace(l2c_single=labels, **codec_fields),
    )


class EvidenceTests(unittest.TestCase):
    def reply(self, text, net):
        output = io.BytesIO()
        with (
            patch.object(worker, "verified_weights"),
            patch.object(worker, "check_runtime"),
            patch.object(worker, "recognize_evidence", return_value=(text, net)),
            patch.object(worker, "recognize") as legacy,
        ):
            status = worker.run_evidence(io.BytesIO(frame()), output)
            legacy.assert_not_called()
        return status, output.getvalue()

    def test_binary_layout_blank_top_sixteen_and_class_id_ties(self):
        # Use descending scalar order so it cannot accidentally break ties.
        labels = {label: chr(100 - label) for label in range(1, 20)}
        labels[17] = "\U0001f642"
        first = [4 / 32] + [1 / 32] * 16 + [8 / 32, 3 / 32, 1 / 32]
        second = [1.0] + [0.0] * 19
        net = fake_net([first, second], labels,
                       c2l={char: [label] for label, char in labels.items()})
        status, data = self.reply("\U0001f642", net)
        self.assertEqual(status, 0)
        prefix = b"CTC1\x00\x04" + "\U0001f642".encode() + b"\x00\x02\x11"
        self.assertEqual(data[:len(prefix)], prefix)
        pairs = list(struct.iter_unpack(">If", data[len(prefix):]))
        self.assertEqual(pairs, [(0, first[0])] + [
            (ord(labels[i]), first[i]) for i in [17, 18, *range(1, 15)]
        ] + [(0, second[0])] + [(ord(labels[i]), 0.0) for i in range(1, 17)])

    def test_no_evidence_preserves_greedy(self):
        self.assertEqual(self.reply("", None), (0, b"CTC1\x00\x00\x00\x00\x00"))
        unsupported = (
            fake_net([[0.5, 0.5]], {1: "ab"}),
            fake_net([[0.5, 0.5]], {1: "\x00"}),
            fake_net([[0.5, 0.5]], {1: "\ud800"}),
            fake_net([[0.5, 0.25, 0.25]], {1: "a", 2: "a"}),
            fake_net([[0.5, 0.5]], {1: "a"}, c2l={"a": [1], "b": [1, 2]}),
            fake_net([[0.5, 0.5]] * 385, {1: "a"}),
        )
        for net in unsupported:
            self.assertEqual(self.reply("é", net), (0, b"CTC1\x00\x02\xc3\xa9\x00\x00\x00"))

    def test_malformed_outputs_fail_without_a_reply(self):
        for net in (
            fake_net([[0.5, 0.5]], {1: "a"}, shape=(2,)),
            fake_net([[0.5, 0.5]], {1: "a"}, shape=(2, 2)),
            fake_net([[0.5, 0.5], [1.0]], {1: "a"}),
            fake_net([[0.5, 0.5]], {2: "a"}),
            fake_net([[float("nan"), 0.5]], {1: "a"}),
            fake_net([[1.25, -0.25]], {1: "a"}),
            fake_net([[0.25, 0.25]], {1: "a"}),
        ):
            self.assertEqual(self.reply("a", net), (1, b""))

    def test_total_reply_cap_includes_evidence(self):
        net = fake_net([[0.25, 0.75]], {1: "a"})
        status, data = self.reply("a" * (65536 - 9 - 16), net)
        self.assertEqual(status, 0)
        self.assertEqual(len(data), 65536)
        self.assertEqual(data[-19:], struct.pack(">HBIfIf", 1, 2, 0, 0.25, 97, 0.75))
        self.assertEqual(self.reply("a" * (65537 - 9 - 16), net), (4, b""))
        self.assertEqual(self.reply("é" * 32768, net), (4, b""))


if __name__ == "__main__":
    unittest.main()
