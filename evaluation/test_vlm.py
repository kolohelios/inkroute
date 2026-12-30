"""Keyless synthetic integration checks; no model or model download."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from time import monotonic
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import vlm
from evaluation.vlm_local import Qwen


class Fake:
    metadata = {"model": "fake"}

    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []
        self.verified = False

    def predict(self, png, prompt, timeout):
        self.calls.append((png, prompt, timeout))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response

    def predict_text(self, png, prompt, timeout):
        if prompt != vlm.TRANSCRIBE:
            raise AssertionError("unexpected transcription prompt")
        return self.predict(png, prompt, timeout)

    def verify(self):
        self.verified = True


def census(*names):
    return json.dumps(dict(document_type="census", records=[dict(name=n, birth_date=None)
                                                           for n in names])).encode()


class VlmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = Path(os.environ.get("INKROUTE_VLM_VALIDATOR", "tools/inkroute/target/debug/examples/vlm_reply")).absolute()
        cls.page = Image.new("L", (180, 100), 247)

    def test_failed_calls_are_counted_once_and_never_repaired(self):
        for raw, status in [(b"```json\n{}\n```", "invalid_reply"), (TimeoutError(), "timeout"),
                            (b"x" * 16385, "worker_failed"), (OSError(), "worker_failed"),
                            (b'{"document_type":"census","records":[],"records":[]}', "invalid_reply")]:
            with self.subTest(status=status):
                backend = Fake(raw)
                result = vlm._full(backend, self.validator, self.page, "census", [dict(name="Ada", birth_date=None)])
                self.assertEqual(result["status"], status)
                self.assertEqual(result["counts"]["missing"], 1)
                self.assertEqual(len(backend.calls), 1)
                self.assertNotIn("Ada", backend.calls[0][1])

    def test_validator_timeout_keeps_missing_targets(self):
        with patch.object(vlm, "run", side_effect=TimeoutError):
            result = vlm._full(Fake(census("Ada")), self.validator, self.page, "census",
                               [dict(name="Ada", birth_date=None)])
        self.assertEqual(result["status"], "validator_timeout")
        self.assertEqual(result["counts"]["missing"], 1)

    def test_wrong_document_type_never_receives_credit(self):
        result = vlm._full(Fake(census("Ada")), self.validator, self.page, "registration",
                           [dict(name="Ada", birth_date=None, address=None, occupation=None)])
        self.assertFalse(result["type_correct"])
        self.assertEqual(result["counts"]["unsupported"], 1)
        self.assertEqual(result["counts"]["missing"], 1)
        self.assertEqual(result["counts"]["extra_rows"], 1)
        self.assertNotIn("Ada", json.dumps(result))

    def test_missing_and_extra_strip_readings_do_not_move_other_rows(self):
        backend = Fake(census("one", "extra"), b"{}", census("three"))
        report = dict(reason=None, grid=dict(horizontal=[[0, 2], [28, 30], [58, 60], [88, 90]],
                                             vertical=[[4, 6], [65, 67], [170, 172]]))
        targets = [dict(name=n, birth_date=None) for n in ["one", "two", "three"]]
        result = vlm._strips(backend, self.validator, self.page, report, targets, monotonic())
        self.assertEqual(result["counts"]["exact"], 1)
        self.assertEqual(result["counts"]["unsupported"], 2)
        self.assertEqual(result["counts"]["missing"], 2)
        self.assertEqual([m["xyxy"] for m in result["calls"]],
                         [(4, 2, 172, 28), (4, 30, 172, 58), (4, 60, 172, 88)])
        for png, prompt, timeout in backend.calls:
            self.assertEqual(prompt, vlm.STRIP)
            self.assertTrue(0 < timeout <= 90)
            with Image.open(BytesIO(png)) as image:
                self.assertEqual(image.width, 168)
        result = vlm._strips(Fake(census("one"), census("two"), census()), self.validator,
                              self.page, report, targets[:2], monotonic())
        self.assertEqual(result["counts"]["extra_rows"], 0)
        self.assertEqual(result["surplus_bands"], 1)
        for grid in (None, dict(horizontal=[[i, i + 1] for i in range(10)])):
            result = vlm._strips(backend, self.validator, self.page, dict(grid=grid, reason=None),
                                 targets, monotonic())
            self.assertEqual(result["calls"], [])
            self.assertEqual(result["counts"]["missing"], 3)

    def test_local_adapter_uses_fixed_offline_command_and_disposes_image(self):
        backend = Qwen.__new__(Qwen)
        backend.paths, backend.grammar = ["/cli", "/model", "/projector"], "grammar"
        paths = []

        def capture(argv, data, limit, timeout):
            self.assertEqual(argv[0], "/usr/bin/sandbox-exec")
            self.assertIn("(deny network*)", argv[2])
            self.assertIn("--offline", argv)
            self.assertEqual((data, limit, timeout), (b"", 16384, 4))
            paths.append(argv[argv.index("--image") + 1])
            self.assertEqual(paths[0].read_bytes(), b"fixture")
            raise TimeoutError
        with patch("evaluation.vlm_local.invoke", side_effect=capture), self.assertRaises(TimeoutError):
            backend.predict(b"fixture", vlm.PAGE, 4)
        self.assertFalse(paths[0].exists())

    @unittest.skipUnless(os.environ.get("INKROUTE_DRAFT_BIN"), "requires packaged draft")
    def test_independent_drafts_and_failures(self):
        binary = Path(os.environ["INKROUTE_DRAFT_BIN"])
        unknown = b'{"document_type":"unknown","records":[]}'
        lines = b'{"lines":["Printed title","Different reading"]}'
        backend = Fake(census("Invented"), lines, census(), census(), census(),
                       unknown, TimeoutError(), b"{}", lines, unknown, unknown)
        result = vlm.benchmark(binary, self.validator, backend=backend, transcribe=True)
        self.assertEqual(result["protocol"], "synthetic-vlm-v2")
        self.assertTrue(backend.verified)
        self.assertEqual(len(backend.calls), 11)
        for page, index in zip(result["pages"], [0, 5, 7, 9], strict=True):
            structured, transcription = backend.calls[index:index + 2]
            self.assertEqual(structured[0], transcription[0])
            self.assertEqual((structured[1], transcription[1]), (vlm.PAGE, vlm.TRANSCRIBE))
            self.assertNotIn("Invented", transcription[1])
            self.assertEqual(page["full"]["png_sha256"], page["transcription"]["png_sha256"])
        census_page, card, marriage, letter = result["pages"]
        self.assertEqual(census_page["full"]["candidate"]["records"][0]["name"], "Invented")
        self.assertEqual(census_page["transcription"]["plain_text"], "Printed title\nDifferent reading")
        self.assertIsNone(marriage["full"]["candidate"])
        self.assertEqual(marriage["transcription"]["status"], "validated")
        for page, status in [(card, "timeout"), (letter, "invalid_reply")]:
            self.assertEqual(page["full"]["candidate"], json.loads(unknown))
            text = page["transcription"]
            self.assertIsNone(text["plain_text"])
            self.assertEqual(text["status"], status)
            self.assertEqual(text["counts"]["char_edits"], text["counts"]["char_units"])
        dry = vlm.benchmark(binary, self.validator, transcribe=True)
        self.assertTrue(all(p["transcription"]["counts"] is None for p in dry["pages"]))

    @unittest.skipUnless(os.environ.get("INKROUTE_DRAFT_BIN"), "requires packaged draft")
    def test_end_to_end_synthetic_only(self):
        binary = Path(os.environ["INKROUTE_DRAFT_BIN"])
        backend = Fake(*([b'{"document_type":"unknown","records":[]}'] * 7))
        result = vlm.benchmark(binary, self.validator, backend=backend)
        self.assertTrue(backend.verified)
        self.assertEqual(len(backend.calls), 7)
        self.assertEqual(result["protocol"], "synthetic-vlm-v1")
        self.assertTrue(all("candidate" not in p["full"] and "transcription" not in p for p in result["pages"]))
        self.assertEqual([p["full"]["counts"]["missing"] for p in result["pages"]], [6, 3, 4, 0])
        self.assertEqual([p["full"]["type_correct"] for p in result["pages"]], [False] * 3 + [True])
        for item, (png, prompt, _) in zip(result["pages"], [backend.calls[0], *backend.calls[4:]], strict=True):
            self.assertEqual(prompt, vlm.PAGE)
            with Image.open(BytesIO(png)) as image:
                self.assertEqual(sha256(image.tobytes()).hexdigest(), item["page_sha256"])
        dry = vlm.benchmark(binary, self.validator)
        self.assertTrue(all(item["full"]["status"] == "dry_run" for item in dry["pages"]))
        self.assertTrue(all("counts" not in item["full"] for item in dry["pages"]))
