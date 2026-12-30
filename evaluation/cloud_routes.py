"""Opt-in public catalog check. No credentials, inference, image or prompt traffic."""

from decimal import Decimal
from http.client import HTTPException, HTTPSConnection
import json
import re
import sys

from consumer.host import unique
from evaluation.cloud_plan import ASSUMED_INPUT, OUTPUT, ROUTES, cache_write_factor


LIMIT = 512 * 1024


def _require(condition):
    if not condition:
        raise ValueError("incompatible endpoint")


def _strings(values):
    _require(isinstance(values, list) and all(isinstance(x, str) for x in values))
    return set(values)


def _price(value):
    # Per-token decimal strings, converted to the plan's per-million USD units.
    _require(isinstance(value, str) and re.fullmatch(r"0(?:\.[0-9]{1,18})?", value))
    return Decimal(value) * 1_000_000


def _validate(route, data):
    model, provider, rate_in, rate_out = route
    _require(data["id"] == model)
    arch = data["architecture"]
    _require({"image", "text"} <= _strings(arch["input_modalities"]))
    _require("text" in _strings(arch["output_modalities"]))
    # Base provider slugs can select regional or quantization variants too.
    endpoint, = (e for e in data["endpoints"] if e["tag"] == provider
                 or e["tag"].startswith(provider + "/"))
    _require(endpoint["tag"] == provider and endpoint["model_id"] == model)
    _require(type(endpoint["status"]) is int and endpoint["status"] == 0)
    required = {"temperature", "max_tokens", "response_format"}
    if model.startswith("qwen/qwen4-"):
        required.add("reasoning")
    _require(required <= _strings(endpoint["supported_parameters"]))
    for key, minimum in (("context_length", ASSUMED_INPUT + OUTPUT), ("max_completion_tokens", OUTPUT),
                         ("max_prompt_tokens", ASSUMED_INPUT)):
        n = endpoint[key]
        if key == "max_prompt_tokens" and n is None:
            continue
        _require(type(n) is int and n >= minimum)
    prices = endpoint["pricing"]
    _require(set(prices) <= {"prompt", "completion", "discount", "input_cache_read", "input_cache_write"})
    discount = prices.get("discount", 0)
    _require(type(discount) in (int, Decimal) and 0 <= discount < 1)
    prompt, completion = _price(prices["prompt"]), _price(prices["completion"])
    _require(0 < prompt <= Decimal(rate_in) and 0 < completion <= Decimal(rate_out))
    _require(_price(prices.get("input_cache_read", "0")) <= prompt)
    write = _price(prices.get("input_cache_write", "0"))
    _require(write <= prompt * cache_write_factor(provider))
    return dict(model=model, provider=provider, prompt_per_million_usd=str(prompt),
                cache_write_per_million_usd=str(write) if "input_cache_write" in prices else None,
                completion_per_million_usd=str(completion))


def _invalid(_):
    raise ValueError("invalid number")


def check(route, raw):
    _require(len(raw) <= LIMIT)
    try:
        info = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_float=Decimal,
                          parse_constant=_invalid)
        return _validate(route, info["data"])
    except (AttributeError, KeyError, TypeError, RecursionError, ArithmeticError) as exc:
        raise ValueError("malformed catalog") from exc


def catalog():
    rows = []
    for route in ROUTES:
        conn = HTTPSConnection("openrouter.ai", timeout=10)
        try:
            conn.request("GET", f"/api/v1/models/{route[0]}/endpoints")
            response = conn.getresponse()
            _require(response.status == 200)
            rows.append(check(route, response.read(LIMIT + 1)))
        finally:
            conn.close()
    return dict(paid_enabled=False, advertised_routes=rows)


if __name__ == "__main__":
    if sys.argv[1:] != ["--public-catalog"]:
        sys.exit("usage: python3 -m evaluation.cloud_routes --public-catalog")
    try:
        print(json.dumps(catalog(), indent=2))
    except (OSError, HTTPException, ValueError):
        sys.exit("No comparison: unavailable or incompatible public catalog.")
