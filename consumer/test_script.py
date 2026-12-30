"""Private Rust classifier transport; no OCR workers or external pages."""

import json
import struct
import subprocess
import unittest
from unittest.mock import patch

from consumer.script import classify


PRINT = dict(kind="print", reason="upright_strokes", slant=0)


class ScriptTransportTests(unittest.TestCase):
    def setUp(self):
        self.invoke = self.enterContext(patch("consumer.host.invoke"))
        self.permit = object()

    def classify(self, boxes):
        return classify(bytes(range(96)), 12, boxes, layout="/layout", permit=self.permit)

    def test_batch_is_ordered_unpadded_and_permit_bound(self):
        boxes = [[5, 5, 3, 2], [1, 0, 4, 2]]
        labels = [dict(kind="unknown", reason="uncertain_slant", slant=-125),
                  dict(kind="cursive_line", reason="inclined_strokes", slant=35)]
        self.invoke.return_value = json.dumps(labels).encode()
        self.assertEqual(self.classify(boxes), labels)
        frames = (struct.pack(">II", 3, 2) + b"ABCMNO" + struct.pack(">II", 4, 2)
                  + bytes([1, 2, 3, 4, 13, 14, 15, 16]))
        self.invoke.assert_called_once_with(["/layout", "--script-slant-v2"], frames, 4096,
                                            permit=self.permit)

    def test_invalid_dimensions_or_counts_never_dispatch(self):
        for boxes in ([], [[0, 0, 1, 1]] * 33, [[-1, 0, 1, 1]], [[0, 1, 13, 1]],
                      [[0, 1, 1, 0]], [[0, 7, 2, 2]]):
            with self.subTest(boxes=boxes), self.assertRaises(ValueError):
                self.classify(boxes)
        self.invoke.assert_not_called()

    def test_malformed_replies_are_not_abstentions(self):
        cases = [None, PRINT, [], [PRINT, PRINT], [None], [dict(PRINT, extra=1)]]
        cases.extend([dict(PRINT, **change)] for change in (
            dict(slant=False), dict(slant=0.0), dict(slant=1), dict(slant=10), dict(slant=None),
            dict(kind="cursive_line"), dict(reason="weak_strokes"), dict(kind="mixed"),
            dict(kind="unknown", reason="weak_strokes"),
            dict(kind="cursive_line", reason="inclined_strokes", slant=125)))
        for raw in [json.dumps(case).encode() for case in cases] + [
                b'[{"kind":"print","reason":"upright_strokes","slant":0,"slant":0}]',
                b"[" * 4000, b"\xff"]:
            self.invoke.return_value = raw
            with self.subTest(raw=raw[:96]), self.assertRaises(ValueError):
                self.classify([[0, 0, 10, 3]])

    def test_dispatch_failures_propagate_as_invalid_classification(self):
        for failure in (PermissionError(), FileNotFoundError(), subprocess.TimeoutExpired([], 5)):
            self.invoke.side_effect = failure
            with self.subTest(failure=failure), self.assertRaises(ValueError):
                self.classify([[0, 0, 10, 3]])
