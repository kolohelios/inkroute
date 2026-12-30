import base64
import hashlib
import json
import unittest
from itertools import product
from unittest.mock import patch

from evaluation import cloud_plan


def sha256(data):
    return hashlib.sha256(data).hexdigest()


PAGES = [
    (name, f"sentinel-png-{i}".encode())
    for i, name in enumerate(("census", "registration", "marriage", "cursive_letter"))
]
PINS = {name: sha256(png) for name, png in PAGES}


class CloudPlanTests(unittest.TestCase):
    def plan(self, pages):
        with patch.object(cloud_plan, "PINS", PINS), patch.object(
            cloud_plan, "_pages", return_value=iter(pages)
        ):
            return cloud_plan.plan()

    def test_plan_reports_only_request_metadata(self):
        report = self.plan(PAGES)
        self.assertIs(type(report), dict)
        self.assertEqual(set(report), {"requests", "estimated_usd", "paid_enabled", "model_usd",
                                       "assumed_input_tokens_per_call", "max_tokens"})
        self.assertEqual(report["estimated_usd"], "0.09396224")
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertIsInstance(report["estimated_usd"], str)
        self.assertIs(report["paid_enabled"], False)
        rows = report["requests"]
        self.assertIsInstance(rows, list)
        self.assertEqual(len(rows), 24)
        pngs = {sha256(png): png for _, png in PAGES}
        routes = {(row["model"], row["provider"]) for row in rows}
        self.assertEqual(
            {(row["model"], row["provider"], row["task"], row["png_sha256"]) for row in rows},
            {(*route, task, digest) for route, task, digest in product(routes, ("fields", "text"), pngs)},
        )
        self.assertEqual(len({row["body_sha256"] for row in rows}), 24)
        for row in rows:
            self.assertEqual(set(row), {"model", "provider", "task", "png_sha256", "body_sha256", "bytes"})
            body = cloud_plan.body(row["model"], row["provider"], row["task"], pngs[row["png_sha256"]])
            self.assertEqual((row["body_sha256"], row["bytes"]), (sha256(body), len(body)))
        serialized = json.dumps(report)
        self.assertNotIn("data:image/", serialized)
        for png in pngs.values():
            self.assertNotIn(png.decode(), serialized)
            self.assertNotIn(base64.b64encode(png).decode(), serialized)

    def test_rejects_fixture_drift(self):
        cases = {
            "mutated": [(PAGES[0][0], PAGES[0][1] + b"!")] + PAGES[1:],
            "reordered": [PAGES[1], PAGES[0], *PAGES[2:]],
            "missing": PAGES[:-1],
            "extra": PAGES + [("extra", b"extra-png")],
        }
        for name, pages in cases.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.plan(pages)

    def test_rejects_prompt_drift(self):
        with patch.dict(cloud_plan.PROMPTS, {"fields": ("changed", "bad")}), self.assertRaises(ValueError):
            self.plan(PAGES)

    def test_body_contains_only_image_and_task_prompt(self):
        row = self.plan(PAGES)["requests"][0]
        model, provider = row["model"], row["provider"]
        png = PAGES[0][1]
        url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        prompts = {}
        for task in ("fields", "text"):
            with self.subTest(task=task):
                raw = cloud_plan.body(model, provider, task, png)
                self.assertIsInstance(raw, bytes)
                payload = json.loads(raw.decode("utf-8"))
                self.assertEqual(payload["model"], model)
                self.assertEqual(payload["provider"]["only"], [provider])
                self.assertIs(payload["provider"]["allow_fallbacks"], False)
                self.assertEqual(payload["provider"]["order"], [provider])
                self.assertEqual(payload["provider"]["max_price"],
                                 dict(prompt="0.20", completion="0.88", image="0", request="0"))
                self.assertEqual(payload["max_tokens"], 512)
                message, = payload["messages"]
                self.assertEqual(message["role"], "user")
                content = message["content"]
                self.assertCountEqual([part["type"] for part in content], ["image_url", "text"])
                parts = {part["type"]: part for part in content}
                self.assertEqual(parts["image_url"]["image_url"]["url"], url)
                prompts[task] = parts["text"]["text"]
                self.assertTrue(prompts[task].strip())
                for label in ("Elvra Reedmantle", "Corin Sedgevale", "Vessa Larkmere"):
                    self.assertNotIn(label, prompts[task])
        self.assertNotEqual(prompts["fields"], prompts["text"])
