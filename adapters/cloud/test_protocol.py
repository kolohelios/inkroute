"""Offline tests only. No credential lookup, service requests or real images."""

from base64 import b64decode
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import unittest

from PIL import Image

from . import protocol as p
from .accounting import BUDGET, Ledger, MAX_COST


class ProtocolTests(unittest.TestCase):
    rgb = bytes(range(18))
    header = dict(version=1, model=p.MODEL, provider=p.PROVIDER, max_cost_nanousd=MAX_COST,
                  max_tokens=4096, prompt=p.PROMPT, width=3, height=2,
                  rgb_sha256=sha256(rgb).hexdigest())

    def test_pixels_and_exact_binding(self):
        raw = p.encode(self.header) + b"\n" + self.rgb
        binding, im = p.read_frame(BytesIO(raw))
        self.assertEqual(binding, sha256(raw).hexdigest())
        im.info["icc_profile"] = b"do not export"
        body = p.decode(p.payload(im))
        self.assertEqual(body["model"], p.MODEL)
        policy = body["provider"]
        self.assertEqual(policy["only"], [p.PROVIDER])
        self.assertEqual(policy["order"], [p.PROVIDER])
        self.assertIs(policy["allow_fallbacks"], False)
        self.assertIs(policy["require_parameters"], True)
        self.assertEqual(policy["data_collection"], "deny")
        self.assertEqual(policy["max_price"], dict(prompt="1.50", completion="4.50", image="0", request="0"))
        message, = body["messages"]
        pic, prompt = message["content"]
        self.assertEqual(prompt["text"], p.PROMPT)
        image = Image.open(BytesIO(b64decode(pic["image_url"]["url"].split(",")[1], validate=True)))
        self.assertEqual(image.tobytes(), self.rgb)
        self.assertEqual(image.info, {})

    def test_strict_frame_and_no_prompt_injection(self):
        for patch in [dict(model="other"), dict(provider="alibaba"), dict(version=True),
                      dict(prompt="different"), dict(max_cost_nanousd=MAX_COST + 1),
                      dict(max_tokens=8192), dict(width=3.0), dict(height=0),
                      dict(height=10001), dict(width=4096, height=4096),
                      dict(rgb_sha256="bad"), dict(filename="ignored")]:
            with self.assertRaises(ValueError):
                p.read_frame(BytesIO(p.encode(self.header | patch) + b"\n" + self.rgb))
        for data in [self.rgb[:-1], self.rgb + b"\n", bytes(18)]:
            with self.assertRaises(ValueError):
                p.read_frame(BytesIO(p.encode(self.header) + b"\n" + data))
        for raw in (b'{"x":1,"x":2}', b'NaN', b'Infinity', b'{}{}', b'\xff'):
            with self.assertRaises(ValueError):
                p.decode(raw)

    def test_price_route_and_policy_drift(self):
        e = dict(model_id=p.MODEL, tag=p.PROVIDER, provider_name="Alibaba", status=0,
                 supported_parameters=["max_tokens", "reasoning", "response_format", "temperature"],
                 max_prompt_tokens=32768, max_completion_tokens=4096, context_length=40000,
                 pricing=dict(prompt="0.0000015", completion="0.0000045", input_cache_write="0.000001875"))
        data = dict(id=p.MODEL, architecture=dict(input_modalities=["text", "image"],
                                                 output_modalities=["text"]))

        def check(*entries):
            p.check_catalog(p.encode(dict(data=data | dict(endpoints=entries))))

        check(e)
        for patch in [dict(status=False), dict(status=-2), dict(model_id="other"),
                      dict(provider_name="Other"), dict(tag="alibaba"), dict(supported_parameters=[]),
                      dict(max_prompt_tokens=1024), dict(max_completion_tokens=2048)]:
            with self.assertRaises(ValueError):
                check(e | patch)
        with self.assertRaises(ValueError):
            check(e, e | dict(tag=p.PROVIDER + "/other"))
        for k, v in [("image", "0.01"), ("request", "0.01"), ("discount", True),
                     ("prompt", "1e-9"), ("prompt", "0.00000151"), ("completion", "0.0000046"),
                     ("input_cache_write", "0.000001876"), ("input_cache_read", "0.000002")]:
            with self.assertRaises(ValueError):
                check(e | dict(pricing=e["pricing"] | {k: v}))

    def test_account_limits(self):
        data = dict(limit=0.1, limit_remaining=0.09, usage=0.01, is_management_key=False,
                    is_provisioning_key=False, include_byok_in_limit=True, limit_reset=None)
        self.assertEqual(p.available(p.encode(dict(data=data))), 90_000_000)
        for patch in [dict(limit=0.11), dict(limit_reset="monthly"), dict(limit_remaining=None),
                      dict(usage=0.02), dict(limit_remaining=0), dict(is_management_key=True),
                      dict(is_provisioning_key=True), dict(include_byok_in_limit=False)]:
            with self.assertRaises(ValueError):
                p.available(p.encode(dict(data=data | patch)))
        for value in [True, -1, 0.01, Decimal('0.0000000001'), Decimal('0.010000000000000000000000000000001')]:
            with self.assertRaises(ValueError):
                p.nanousd(value)

    def test_settle_even_if_the_reading_is_bad(self):
        msg = dict(content='{"text":"Line"}')
        choice = dict(message=msg, finish_reason="stop")
        result = dict(provider="Alibaba", model=p.MODEL, id="gen-synthetic", usage=dict(cost=0.000123456))
        metadata = dict(provider_name="Alibaba", model=p.CANONICAL, id=result["id"],
                        total_cost=0.000123456, is_byok=False)
        raw = p.encode(result | dict(choices=[choice]))
        identity = p.generation(raw)
        self.assertEqual(identity, ("gen-synthetic", 123456))
        p.check_charge(p.encode(dict(data=metadata)), *identity)
        for patch in [dict(provider_name="Other"), dict(model="different"), dict(id="gen-other"),
                      dict(total_cost=0.000123457), dict(is_byok=True)]:
            with self.assertRaises(ValueError):
                p.check_charge(p.encode(dict(data=metadata | patch)), *identity)
        self.assertEqual(p.reading(raw), "Line")
        for patch in [dict(finish_reason="length"), dict(message=msg | dict(refusal="no")),
                      dict(message=dict(content='{"text":"","other":0}')),
                      dict(message=dict(content='{"text":"a","text":"b"}')),
                      dict(message=dict(content='{"text":"\\u0000"}'))]:
            bad = p.encode(result | dict(choices=[choice | patch]))
            self.assertEqual(p.generation(bad), identity)
            with self.assertRaises(ValueError):
                p.reading(bad)
        receipt = p.decode(p.receipt("a" * 64, "live", 123456, "Line"))
        self.assertEqual(receipt["cost_nanousd"], 123456)
        self.assertNotIn("id", receipt)
        with self.assertRaises(ValueError):
            p.receipt("a" * 64, "declined", 0, "Line")


class AccountingTests(unittest.TestCase):
    def test_reserve_before_launch_metadata_before_release(self):
        ledger = Ledger()
        binding = "f" * 64
        with self.assertRaises(ValueError):
            ledger.reserve(binding, BUDGET - MAX_COST + 1)
        reservation = ledger.reserve(binding, BUDGET - MAX_COST)
        self.assertEqual(ledger.committed(BUDGET - MAX_COST), BUDGET)
        event = dict(event="observed", binding=binding, nanousd=2345)
        billed = event | dict(event="billed")
        with self.assertRaises(ValueError):
            ledger.apply(billed)
        ledger.apply(event)
        for patch in [dict(nanousd=2346), dict(binding="c" * 64), dict(event="timeout"),
                      dict(event="observed"), dict(unknown=1)]:
            with self.assertRaises(ValueError):
                ledger.apply(billed | patch)
        with self.assertRaises(ValueError):
            ledger.reserve("c" * 64, 0)
        self.assertEqual(ledger.committed(0), MAX_COST)
        ledger.apply(billed)
        self.assertEqual(ledger.committed(123), 2468)
        with self.assertRaises(ValueError):
            ledger.apply(reservation)
        restored = Ledger()
        for record in [reservation, event, billed]:
            restored.apply(deepcopy(record))
        self.assertEqual(ledger, restored)
