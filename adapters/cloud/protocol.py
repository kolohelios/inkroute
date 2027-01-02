"""Keyless Qwen4 Max broker codec. No HTTP, credential, ledger or CLI access."""

from base64 import b64encode
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import re

from PIL import Image


MODEL = "qwen/qwen4-max"
CANONICAL = "qwen/qwen4-max-20261115"
PROVIDER = "alibaba/us-east-1"
MAX_COST = 100_000_000  # billionths of one USD
MAX_TOKENS = 4096
MAX_PIXELS = 4_194_304
PROMPT = (
    'Transcribe all visible text on this page in reading order. Preserve spelling, case, '
    'punctuation and line breaks. Never complete missing words. Return only JSON with '
    'one string field "text", empty if no text is legible. Keep each table row on a '
    'separate line, preserving columns with |. Mark illegible text [unclear] and '
    'obscured content [obscured]. Never infer hidden text. Do not expand abbreviations '
    'or ditto marks. No commentary.'
)


def require(condition):
    if not condition:
        raise ValueError("broker validation failed")


def _unique(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result))
    return result


def _invalid(_):
    raise ValueError("not a JSON number")


def decode(raw):
    require(0 < len(raw) <= 524288)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                      parse_float=Decimal, parse_constant=_invalid)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def read_frame(stream):
    """Return the digest of exact stdin, and an RGB image with no file metadata."""
    line = stream.readline(4097)
    require(len(line) <= 4096 and line.endswith(b"\n"))
    header = decode(line)
    width, height = header["width"], header["height"]
    require(all(type(n) is int and 1 <= n <= 10000 for n in (width, height)))
    require(width * height <= MAX_PIXELS)
    fixed = dict(version=1, model=MODEL, provider=PROVIDER, max_cost_nanousd=MAX_COST,
                 max_tokens=MAX_TOKENS, prompt=PROMPT)
    require(set(header) == set(fixed) | {"width", "height", "rgb_sha256"})
    for key, value in fixed.items():
        require(type(header[key]) is type(value) and header[key] == value)
    size = width * height * 3
    pixels = stream.read(size + 1)
    require(len(pixels) == size and sha256(pixels).hexdigest() == header["rgb_sha256"])
    digest = sha256(line)
    digest.update(pixels)
    return digest.hexdigest(), Image.frombytes("RGB", (width, height), pixels)


def payload(image):
    """Serialize fresh pixel data, never source file bytes or attached image info."""
    require(image.mode == "RGB" and 0 < image.width * image.height <= MAX_PIXELS)
    require(max(image.size) <= 10000)
    png = BytesIO()
    Image.frombytes("RGB", image.size, image.tobytes()).save(png, format="PNG")
    require(png.tell() <= 8 * 1024 * 1024)
    url = "data:image/png;base64," + b64encode(png.getvalue()).decode("ascii")
    content = [dict(type="image_url", image_url=dict(url=url)), dict(type="text", text=PROMPT)]
    provider = dict(only=[PROVIDER], order=[PROVIDER], require_parameters=True,
                    allow_fallbacks=False, data_collection="deny",
                    max_price=dict(prompt="1.50", completion="4.50", image="0", request="0"))
    return encode(dict(model=MODEL, provider=provider, temperature=0, max_tokens=MAX_TOKENS,
                       response_format=dict(type="json_object"), reasoning=dict(enabled=False),
                       messages=[dict(role="user", content=content)]))


def check_catalog(raw):
    data = decode(raw)["data"]
    require(data["id"] == MODEL)
    arch = data["architecture"]
    require({"text", "image"} <= set(arch["input_modalities"]) and "text" in arch["output_modalities"])
    endpoint, = (e for e in data["endpoints"] if e["tag"] == PROVIDER
                 or e["tag"].startswith(PROVIDER + "/"))
    require(endpoint["tag"] == PROVIDER and endpoint["provider_name"] == "Alibaba"
            and endpoint["model_id"] == MODEL and type(endpoint["status"]) is int
            and endpoint["status"] == 0)
    require({"temperature", "reasoning", "max_tokens", "response_format"}
            <= set(endpoint["supported_parameters"]))
    for key, limit in (("max_prompt_tokens", 32768), ("max_completion_tokens", MAX_TOKENS),
                       ("context_length", 32768 + MAX_TOKENS)):
        require(type(endpoint[key]) is int and endpoint[key] >= limit)
    prices = dict(endpoint["pricing"])
    discount = prices.pop("discount", 0)
    require(type(discount) in (int, Decimal) and 0 <= discount < 1)
    require(set(prices) <= {"prompt", "completion", "input_cache_read", "input_cache_write"})
    require(all(re.fullmatch(r"0\.\d{1,18}|0", v) for v in prices.values()))
    rates = {k: Decimal(v) * 1_000_000 for k, v in prices.items()}
    require(0 < rates["prompt"] <= Decimal("1.50") and 0 < rates["completion"] <= Decimal("4.50"))
    require(rates.get("input_cache_read", 0) <= rates["prompt"])
    require(rates.get("input_cache_write", 0) <= rates["prompt"] * Decimal("1.25"))


def nanousd(value):
    require(type(value) in (int, Decimal) and 0 <= value <= Decimal("0.10"))
    # Never round sub-nanodollar charges into a valid receipt.
    amount = value * 1_000_000_000
    require(amount == int(amount) and Decimal(int(amount)).scaleb(-9) == value)
    return int(amount)


def available(raw):
    """A separate non-resetting account key, never a management credential."""
    data = decode(raw)["data"]
    require(data["is_management_key"] is False and data["is_provisioning_key"] is False)
    require(data["limit_reset"] is None and data["include_byok_in_limit"] is True)
    limit, remaining, usage = (nanousd(data[k]) for k in ("limit", "limit_remaining", "usage"))
    require(0 < remaining <= limit <= MAX_COST and usage + remaining <= limit)
    return remaining


def generation(raw):
    result = decode(raw)
    require(result["provider"] == "Alibaba" and result["model"] == MODEL)
    require(re.fullmatch(r"gen-[a-zA-Z0-9_-]{1,192}", result["id"]))
    cost = nanousd(result["usage"]["cost"])
    require(cost > 0)
    return result["id"], cost


def check_charge(raw, identifier, expected):
    data = decode(raw)["data"]
    require(data["id"] == identifier and data["provider_name"] == "Alibaba"
            and data["model"] in (MODEL, CANONICAL) and data["is_byok"] is False)
    require(0 < expected == nanousd(data["total_cost"]) <= MAX_COST)


def reading(raw):
    """Parse only after settlement; invalid text never cancels a charge."""
    result = decode(raw)
    require("error" not in result)
    choice, = result["choices"]
    msg = choice["message"]
    require(choice["finish_reason"] == "stop" and not choice.get("error") and not msg.get("refusal"))
    require(not msg.get("tool_calls") and not msg.get("function_call"))
    obj = decode(msg["content"].encode())
    require(isinstance(obj, dict) and set(obj) == {"text"})
    text = obj["text"]
    require(isinstance(text, str) and len(text.encode()) <= 65536)
    require(not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", text))
    return text


def receipt(binding, mode, cost, text):
    require(re.fullmatch("[0-9a-f]{64}", binding) and type(cost) is int)
    require((mode == "live" and 0 < cost <= MAX_COST)
            or (mode == "declined" and not text and cost == 0))
    raw = encode(dict(version=1, model=MODEL, provider=PROVIDER, request_sha256=binding,
                      mode=mode, cost_nanousd=cost, text=text))
    require(len(raw) + 1 <= 128 * 1024)
    return raw + b"\n"
