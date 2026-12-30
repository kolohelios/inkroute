"""Keyless checks for typed decisions, refusal accounting and request isolation."""

from base64 import b64decode
from io import BytesIO
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image

from evaluation import jev


def response(**answers):
    return json.dumps(dict(model=jev.CANONICAL, provider="TypeSafe", answers=answers)).encode()


class JevTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("INKROUTE_JEV_EVALUATOR"), "requires Rust evaluator")
    def test_frozen_comparison(self):
        binary = Path(os.environ["INKROUTE_JEV_EVALUATOR"]).absolute()
        replay = jev.replay(binary)
        self.assertTrue(replay["replay"])
        self.assertEqual(replay["counts"], dict(regions=16, style_correct=16, pages=4,
                                                form_correct=4, localized=4))
        self.assertEqual(replay["routing"], dict(targets=9, char_units=57, vision=0, revcity=21,
                                                 rust=11, jev=1, oracle=0))
        with patch.dict(jev.REGION, {"other": {}}), self.assertRaisesRegex(ValueError, "unrecorded"):
            jev.replay(binary)

    def test_inputs_preserve_pixels_and_exclude_references(self):
        for page, samples in ((False, jev.regions()), (True, jev.pages())):
            for key, image, *_ in samples:
                raw = jev.request(image, page=page)
                obj = json.loads(raw)
                self.assertEqual(set(obj), {"model", "state", "provider", "questions"})
                self.assertEqual(obj["provider"]["only"], ["typesafe/zdr"])
                self.assertIs(obj["provider"]["allow_fallbacks"], False)
                self.assertIs(obj["provider"]["zdr"], True)
                self.assertEqual(obj["questions"], jev.PAGE if page else jev.REGION)
                caption, asset = obj["state"]
                self.assertEqual(caption, "Document image:")
                url = asset["image_url"]["url"]
                with Image.open(BytesIO(b64decode(url.split(",")[1]))) as sent:
                    self.assertEqual(sent.size, image.size if page else (384, 384))
                    pixels = sent if page else sent.crop((0, 148, 384, 236))
                    self.assertEqual(pixels.tobytes(), image.tobytes(), key)

    def test_invalid_or_missing_results(self):
        good = response(style=dict(type="choice", choice="block", confidence=0.75))
        self.assertEqual(jev.decision(good, page=False), dict(style="block", confidence=0.75))
        for raw in (None, b"", b"\xff", b"x" * 65537, b"{}", b"null", b'{"answers":{},"answers":{}}',
                    good.replace(b"TypeSafe", b"Other"), good.replace(b"block", b"other"),
                    good.replace(b"0.75", b"true"), good.replace(b"0.75", b"NaN"),
                    good.replace(b"0.75", b"-1"), good.replace(b"0.75", b"1.1"),
                    good.replace(b"{", b'{"truncated":true,', 1),
                    response(style=dict(type="choice", choice="print", probabilities={})),
                    response(style=dict(type="refusal"))):
            self.assertEqual(jev.decision(raw, page=False), {})

    def test_page_decisions_are_independent(self):
        box = dict(type="box", box=dict(left=0, right=1, top=0.1, bottom=0.9))
        page = response(form=dict(type="refusal"), handwriting=box)
        self.assertEqual(jev.decision(page, page=True)["xyxy"], [0, 0.1, 1, 0.9])
        for x in (True, -1, 0, 1.01, "1"):
            box["box"]["right"] = x
            raw = response(form=dict(type="noul", noul=0.3), handwriting=box)
            self.assertEqual(jev.decision(raw, page=True), dict(form_score=0.3))

    def test_routing_counts_abstentions_and_does_not_choose_winner(self):
        row = dict(id="test", expected="cursive", rust=dict(kind="unknown"),
                   prediction=dict(style="cursive"), request_sha256="abc")
        readings = dict(test=dict(request_sha256="abc", text="June", vision="JUNE", revcity="Jone"))
        self.assertEqual(jev.routing([row, dict(expected="mixed")], readings), dict(
            targets=1, char_units=4, vision=0, revcity=1, rust=4, jev=1, oracle=0))
        row["prediction"] = {}
        self.assertEqual(jev.routing([row], readings)["jev"], 4)
        row["request_sha256"] = "other"
        with self.assertRaises(ValueError):
            jev.routing([row], readings)

    @patch.object(jev, "invoke")
    def test_partial_and_dry_runs(self, invoke):
        invoke.return_value = json.dumps([dict(kind="unknown")] * 16)
        dry = jev.benchmark("evaluate")
        self.assertTrue(dry["dry_run"])
        self.assertNotIn("counts", dry)
        calls = []

        def predict(body):
            calls.append(body)
            if len(calls) == 1:
                return response(style=dict(type="choice", choice="print"))
            if len(calls) == 17:
                return response(form=dict(type="noul", noul=0.5), handwriting=dict(
                    type="box", box=dict(left=.40, top=.31, right=.82, bottom=.38)))
            return None

        measured = jev.benchmark("evaluate", predict)
        self.assertEqual(len(set(calls)), 20)
        self.assertEqual(measured["counts"], dict(regions=16, style_correct=1, pages=4,
                                                  form_correct=1, localized=1))
        self.assertEqual(invoke.call_args.args[0][-1], "--script-slant-v2")
        self.assertEqual(measured["pages"][1]["iou"], 0)
        self.assertFalse(measured["pages"][3]["form_correct"])
