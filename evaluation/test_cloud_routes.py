import json
import unittest
from decimal import Decimal
from unittest.mock import call, patch

from evaluation.cloud_plan import ROUTES
from evaluation.cloud_routes import LIMIT, catalog, check


def _response(route):
    model, provider, prompt, completion = route
    params = ["temperature", "max_tokens", "response_format"]
    if model.startswith("qwen/qwen4-"):
        params.append("reasoning")
    return {"data": dict(
        id=model,
        architecture=dict(input_modalities=["text", "image"], output_modalities=["text"]),
        endpoints=[dict(
            tag=provider, model_id=model, status=0, supported_parameters=params,
            max_completion_tokens=512, context_length=4608, max_prompt_tokens=4096,
            pricing={key: format(Decimal(rate) / 1_000_000, "f")
                     for key, rate in (("prompt", prompt), ("completion", completion))},
        )],
    )}


class CloudRouteTests(unittest.TestCase):
    def assert_rejected(self, route, response):
        with self.assertRaises(ValueError):
            check(route, json.dumps(response).encode())

    def assert_accepted(self, route, response):
        result = check(route, json.dumps(response).encode())
        self.assertIsInstance(result, dict)
        self.assertEqual((result["model"], result["provider"]), route[:2])

    @patch("evaluation.cloud_routes.HTTPSConnection")
    def test_public_metadata_only(self, connect):
        client = connect.return_value
        reply = client.getresponse.return_value
        reply.status = 200
        reply.read.side_effect = [json.dumps(_response(r)).encode() for r in ROUTES]
        self.assertIs(catalog()["paid_enabled"], False)
        self.assertEqual(connect.call_args_list, [call("openrouter.ai", timeout=10)] * 3)
        self.assertEqual(client.request.call_args_list,
                         [call("GET", f"/api/v1/models/{r[0]}/endpoints") for r in ROUTES])
        self.assertEqual(reply.read.call_args_list, [call(LIMIT + 1)] * 3)

    @patch("evaluation.cloud_routes.HTTPSConnection")
    def test_no_redirect_retry_or_partial_report(self, connect):
        client = connect.return_value
        reply = client.getresponse.return_value
        reply.status = 302
        with self.assertRaises(ValueError):
            catalog()
        client.request.assert_called_once()
        client.close.assert_called_once()
        reply.read.assert_not_called()
        with self.assertRaises(ValueError):
            check(ROUTES[0], json.dumps(_response(ROUTES[0])).encode() + b" " * LIMIT)

    def test_planned_routes_at_limits(self):
        for route in ROUTES:
            with self.subTest(provider=route[1]):
                self.assert_accepted(route, _response(route))

    def test_null_prompt_limit_and_lower_prices(self):
        route = ROUTES[0]
        response = _response(route)
        endpoint = response["data"]["endpoints"][0]
        endpoint["max_prompt_tokens"] = None
        pricing = endpoint["pricing"]
        for key in ("prompt", "completion"):
            pricing[key] = format(Decimal(pricing[key]) / 2, "f")
        pricing.update(input_cache_read="0", input_cache_write=pricing["prompt"], discount=0)
        self.assert_accepted(route, response)

    def test_model_and_modalities(self):
        route = ROUTES[0]
        for field, value in (
            ("id", "wrong/model"), ("architecture", []),
            ("input_modalities", ["text"]), ("input_modalities", ["image"]),
            ("input_modalities", "text,image"), ("output_modalities", ["image"]),
            ("output_modalities", "text"),
        ):
            with self.subTest(field=field, value=value):
                response = _response(route)
                data = response["data"]
                target = data["architecture"] if field.endswith("_modalities") else data
                target[field] = value
                self.assert_rejected(route, response)

    def test_endpoint_tag_selection(self):
        siblings = {"deepinfra/fp8": "deepinfra/bf16", "alibaba": "alibaba/subroute",
                    "alibaba/us-east-1": "alibaba"}
        for route in ROUTES:
            tag = route[1]
            response = _response(route)
            endpoints = response["data"]["endpoints"]
            endpoint = endpoints[0]
            sibling = dict(endpoint, tag=siblings[tag])
            with self.subTest(tag=tag, case="missing"):
                endpoints[:] = [dict(endpoint, tag="other/fp8")]
                self.assert_rejected(route, response)
            with self.subTest(tag=tag, case="duplicate"):
                endpoints[:] = [endpoint, dict(endpoint)]
                self.assert_rejected(route, response)
            with self.subTest(tag=tag, case="sibling"):
                endpoints[:] = [sibling, endpoint]
                if tag == "alibaba":
                    self.assert_rejected(route, response)
                else:
                    self.assert_accepted(route, response)

    def test_endpoint_requirements(self):
        route = ROUTES[1]
        for field, values in {
            "model_id": ("wrong/model",),
            "status": (1, False, 0.0, "0"),
            "max_completion_tokens": (511, 512.0, "512"),
            "context_length": (4607, 4608.0, "4608"),
            "max_prompt_tokens": (4095, 4096.0, "4096"),
            "supported_parameters": ("temperature max_tokens response_format reasoning",),
            "pricing": ([],),
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    response = _response(route)
                    response["data"]["endpoints"][0][field] = value
                    self.assert_rejected(route, response)

    def test_each_required_parameter(self):
        for route in ROUTES:
            required = ["temperature", "max_tokens", "response_format"]
            if route[0].startswith("qwen/qwen4-"):
                required.append("reasoning")
            for param in required:
                with self.subTest(provider=route[1], missing=param):
                    response = _response(route)
                    response["data"]["endpoints"][0]["supported_parameters"].remove(param)
                    self.assert_rejected(route, response)

    def test_alibaba_cache_write_premium(self):
        route = ROUTES[1]
        response = _response(route)
        prices = response["data"]["endpoints"][0]["pricing"]
        prices["input_cache_write"] = "0.000000075"
        self.assert_accepted(route, response)
        prices["input_cache_write"] = "0.000000076"
        self.assert_rejected(route, response)

    def test_rejects_invalid_pricing(self):
        route = ROUTES[0]
        bad_rates = (None, True, 1e-9, "invalid", "NaN", "Infinity", "-0.00000001")
        for key, values in (
            ("prompt", (*bad_rates, "0", "0.000000201")),
            ("completion", (*bad_rates, "0", "0.000000881")),
            ("input_cache_read", (*bad_rates, "0.0000002")),
            ("input_cache_write", (*bad_rates, "0.0000002")),
            ("request", ("0.00000001",)),
        ):
            for value in values:
                with self.subTest(key=key, value=value):
                    response = _response(route)
                    pricing = response["data"]["endpoints"][0]["pricing"]
                    if key.startswith("input_cache_"):
                        pricing["prompt"] = "0.0000001"
                    pricing[key] = value
                    self.assert_rejected(route, response)

    def test_rejects_duplicate_keys_and_nonfinite_json(self):
        route = ROUTES[0]
        raw = json.dumps(_response(route)).encode()
        for old, new in (
            (b'"data":', b'"data": {}, "data":'),
            (b'"prompt":', b'"prompt": "0", "prompt":'),
        ):
            with self.subTest(duplicate=old), self.assertRaises(ValueError):
                check(route, raw.replace(old, new, 1))
        for token in (b"NaN", b"Infinity", b"-Infinity"):
            with self.subTest(nonfinite=token), self.assertRaises(ValueError):
                check(route, b'{"metadata": ' + token + b', ' + raw[1:])
