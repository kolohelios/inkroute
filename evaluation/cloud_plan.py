"""Offline rehearsal only: no credentials, HTTP client or paid execution path."""

from base64 import b64encode
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import sys

from evaluation.vlm import PAGE, TRANSCRIBE, _fixtures


# Exact native-font PNG images compared with the local 2B run, not names or paths.
PINS = {
    "census": "fe7252265ae0d2a848b55c27bd4e37f0b71030b35bc4997e533f0e59759e3d04",
    "registration": "24375ed7d6efb2894ff0748cc794c4013cad13c0e340af070dfa0aa982a13111",
    "marriage": "e12976a9eeb9451a1e3b5d1a1b8515b34ad315f4498fc18e7e65fc5e9af80516",
    "unknown": "c86ee4f203737fbd7b35b4e26480d14d6cd1d808568278f321c2d454e911b367",
}
PROMPTS = {
    "fields": (PAGE, "f3b51d6bea8f9ae5ee83cfce43ed3e0fe51969ad042ac4b2d5065617c7153231"),
    "text": (TRANSCRIBE, "beeab1395a2ffaeea60c7157b0df5ac1cecf7b780465d960698b1ae2807c4ac7"),
}
# Provider-specific planning rates in USD per million tokens, before discounts.
ROUTES = (
    ("qwen/qwen3-vl-235b-a22b-instruct", "deepinfra/fp8", "0.20", "0.88"),
    ("qwen/qwen4-35b-a3b", "alibaba", "0.06", "0.36"),
    ("qwen/qwen4-max", "alibaba/us-east-1", "1.50", "4.50"),
)
ASSUMED_INPUT = 4096
OUTPUT = 512


def cache_write_factor(provider):
    # Alibaba quotes cache writes separately at 125% of the normal input rate.
    return Decimal("1.25") if provider.split("/")[0] == "alibaba" else Decimal(1)


def _pages():
    for name, image, _, _ in _fixtures(native=True):
        buf = BytesIO()
        image.save(buf, format="PNG")
        yield name, buf.getvalue()


def body(model, provider, task, png):
    rates = {(m, p): (i, o) for m, p, i, o in ROUTES}
    rate_in, rate_out = rates[model, provider]
    prompt, pin = PROMPTS[task]
    if sha256(prompt.encode()).hexdigest() != pin:
        raise ValueError("prompt mismatch")
    url = "data:image/png;base64," + b64encode(png).decode("ascii")
    content = [dict(type="image_url", image_url=dict(url=url)), dict(type="text", text=prompt)]
    # These cap unit prices, NOT total spend or the provider's image token count.
    limits = dict(prompt=rate_in, completion=rate_out, image="0", request="0")
    payload = dict(model=model, messages=[dict(role="user", content=content)],
                   provider=dict(only=[provider], order=[provider], allow_fallbacks=False,
                                 require_parameters=True, max_price=limits),
                   temperature=0, max_tokens=OUTPUT, response_format=dict(type="json_object"))
    if model.startswith("qwen/qwen4-"):
        payload["reasoning"] = dict(enabled=False)
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()


def plan():
    pages = list(_pages())
    for (name, png), (expected, pin) in zip(pages, PINS.items(), strict=True):
        if name != expected or len(png) > 96 * 1024 or sha256(png).hexdigest() != pin:
            raise ValueError("fixture mismatch")
    requests, costs = [], {}
    for model, provider, rate_in, rate_out in ROUTES:
        for name, png in pages:
            for task in PROMPTS:
                data = body(model, provider, task, png)
                if len(data) > 128 * 1024:
                    raise ValueError("request too large")
                requests.append(dict(model=model, provider=provider, task=task, png_sha256=PINS[name],
                                     body_sha256=sha256(data).hexdigest(), bytes=len(data)))
        # Scenario, NOT a bound: PNG sizes cannot determine provider image tokens.
        calls = len(pages) * len(PROMPTS)
        input_rate = Decimal(rate_in) * cache_write_factor(provider)
        costs[model] = calls * (ASSUMED_INPUT * input_rate + OUTPUT * Decimal(rate_out)) / 1_000_000
    return dict(paid_enabled=False, assumed_input_tokens_per_call=ASSUMED_INPUT, max_tokens=OUTPUT,
                estimated_usd=str(sum(costs.values())), model_usd={k: str(v) for k, v in costs.items()},
                requests=requests)


if __name__ == "__main__":
    if len(sys.argv) != 1:
        sys.exit("usage: python3 -m evaluation.cloud_plan")
    try:
        print(json.dumps(plan(), indent=2))
    except (OSError, RuntimeError, ValueError):
        sys.exit("No plan: check pinned native fonts, fixtures and prompts.")
