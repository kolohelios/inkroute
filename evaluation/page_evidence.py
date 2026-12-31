"""Validate uncalibrated Rust CTC evidence without changing the greedy reading."""

import math
import re


# Rust str::split_whitespace uses Unicode White_Space (not Python's isspace).
_TOKEN = re.compile(r"[^\x09-\x0d\x20\x85\xa0\u1680\u2000-\u200a"
                    r"\u2028\u2029\u202f\u205f\u3000]+")
_DISPLAY = 5
_FRAME_TOL = 2e-6  # Float32 worker emissions, before beam normalization.
_MASS_TOL = 1e-12  # Float64 sums taken in different orders.


def _require(condition, field):
    if not condition:
        raise ValueError(f"invalid alternatives: {field}")


def _fields(value, fields, field):
    _require(type(value) is dict and value.keys() == set(fields.split()), field)


def _integer(value, low, high, field):
    _require(type(value) is int and low <= value <= high, field)
    return value


def _score(value, field, *, mass=False):
    _require(type(value) in (int, float) and 0 <= value <= 1 + (mass * _MASS_TOL), field)
    return value


def _utf8(value, field):
    _require(type(value) is str and "\0" not in value, field)
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"invalid alternatives: {field}") from exc


def _close(a, b):
    return math.isclose(a, b, rel_tol=_MASS_TOL)


def _at_most(a, b):
    return a <= b or _close(a, b)


def _characters(items, text, steps, labels):
    _require(type(items) is list and len(items) == len(text), "characters")
    previous_end, previous_symbol = -1, None
    for item, symbol in zip(items, text):
        _fields(item, "symbol start end peak_step emission blank competitors", "character")
        _require(type(item["symbol"]) is str and item["symbol"] == symbol, "character.symbol")
        start = _integer(item["start"], 0, steps - 1, "character.start")
        end = _integer(item["end"], start + 1, steps, "character.end")
        _integer(item["peak_step"], start, end - 1, "character.peak_step")
        _require(start >= previous_end + (symbol == previous_symbol), "character spans")
        previous_end, previous_symbol = end, symbol
        emission = _score(item["emission"], "character.emission")
        blank = _score(item["blank"], "character.blank")
        _require(blank < emission, "character blank must trail greedy emission")
        competitors = item["competitors"]
        _require(type(competitors) is list and len(competitors) == min(_DISPLAY, labels - 1),
                 "character.competitors")
        seen, last, total = {symbol}, emission, blank + emission
        for competitor in competitors:
            _fields(competitor, "symbol emission", "competitor")
            other = competitor["symbol"]
            _utf8(other, "competitor.symbol")
            _require(len(other) == 1 and other not in seen, "competitor.symbol")
            seen.add(other)
            score = _score(competitor["emission"], "competitor.emission")
            _require(score <= last, "competitor order")
            last = score
            total += score
        _require(total <= 1 + _FRAME_TOL and (labels > _DISPLAY + 1 or total >= 1 - _FRAME_TOL),
                 "character peak mass")


def _candidates(items, limit, steps, field):
    _require(type(items) is list and len(items) <= limit, field)
    result = {}
    previous = None
    for item in items:
        _fields(item, "text mass", field)
        text = item["text"]
        _utf8(text, field)
        mass = _score(item["mass"], field, mass=True)
        _require(len(text) + sum(a == b for a, b in zip(text, text[1:])) <= steps, field)
        rank = (-mass, text)
        _require(mass > 0 and text not in result and (previous is None or previous < rank), field)
        result[text] = mass
        previous = rank
    return result


def validate(alternatives, text):
    """Return None for valid evidence for exact greedy text; otherwise raise ValueError."""
    _fields(alternatives, "decoder beam_width nonblank_limit steps retained_paths retained_mass "
            "incompatible_word_count_mass characters words lines calibrated", "fields")
    a = alternatives
    _require(type(a["decoder"]) is str and a["decoder"] == "ctc-prefix-v1", "decoder")
    _require(a["calibrated"] is False, "calibrated")
    _integer(a["beam_width"], 512, 512, "beam_width")
    steps = _integer(a["steps"], 1, 384, "steps")
    labels = _integer(a["nonblank_limit"], 1, 16, "nonblank_limit")
    paths = _integer(a["retained_paths"], 1, 512, "retained_paths")
    retained = _score(a["retained_mass"], "retained_mass", mass=True)
    incompatible = _score(a["incompatible_word_count_mass"], "incompatible mass", mass=True)
    _require(retained > 0 and _at_most(incompatible, retained), "retained/incompatible mass")
    _utf8(text, "greedy text")
    _require(0 < len(text) <= steps, "greedy text length")
    _characters(a["characters"], text, steps, labels)

    tokens = list(_TOKEN.finditer(text))
    words = a["words"]
    _require(type(words) is list and len(words) == len(tokens), "words")
    lines = _candidates(a["lines"], min(paths, _DISPLAY), steps, "lines")
    _require(len(lines) == min(paths, _DISPLAY), "line count")
    undisplayed = paths - len(lines)
    line_mass = math.fsum(lines.values())
    last_line = next(reversed(lines.values()))
    _require(_at_most(line_mass, retained)
             and _at_most(retained, line_mass + undisplayed * last_line), "line mass")
    compatible_lines, incompatible_lines = [], []
    for line, mass in lines.items():
        split = _TOKEN.findall(line)
        if len(split) == len(tokens):
            compatible_lines.append((split, mass))
        else:
            incompatible_lines.append(mass)
    shown_incompatible = math.fsum(incompatible_lines)
    _require(_at_most(shown_incompatible, incompatible)
             and _at_most(incompatible, shown_incompatible + undisplayed * last_line)
             and _at_most(incompatible + math.fsum(m for _, m in compatible_lines), retained),
             "line compatibility mass")

    for index, (word, match) in enumerate(zip(words, tokens)):
        _fields(word, "text byte_start byte_end greedy_mass candidates omitted_candidate_count omitted_mass",
                "word")
        token = match.group()
        _require(type(word["text"]) is str and word["text"] == token, "word.text")
        start = len(text[:match.start()].encode("utf-8"))
        end = start + len(token.encode("utf-8"))
        _integer(word["byte_start"], start, start, "word.byte_start")
        _integer(word["byte_end"], end, end, "word.byte_end")
        picked = _candidates(word["candidates"], min(paths - len(incompatible_lines), _DISPLAY),
                             steps, "word candidates")
        _require(all(_TOKEN.fullmatch(t) for t in picked), "word candidate token")
        omitted = _integer(word["omitted_candidate_count"], 0,
                           paths - len(incompatible_lines) - len(picked), "omitted count")
        omitted_mass = _score(word["omitted_mass"], "omitted mass", mass=True)
        if omitted:
            _require(len(picked) == _DISPLAY and omitted_mass > 0
                     and _at_most(omitted_mass, omitted * next(reversed(picked.values()))), "omitted mass")
        else:
            _require(omitted_mass == 0, "omitted mass without candidates")
        _require(_close(math.fsum([*picked.values(), omitted_mass, incompatible]), retained),
                 "word compatible mass")
        greedy = _score(word["greedy_mass"], "greedy mass", mass=True)
        if token in picked:
            _require(greedy == picked[token], "displayed greedy mass")
        else:
            _require(_at_most(greedy, omitted_mass)
                     and (not omitted or greedy <= next(reversed(picked.values()))), "omitted greedy mass")

        # Displayed complete readings give lower bounds, not the full marginals.
        observed = {}
        for split, mass in compatible_lines:
            observed[split[index]] = observed.get(split[index], 0) + mass
        hidden = observed.keys() - picked.keys()
        _require(len(hidden) <= omitted and _at_most(sum(observed[t] for t in hidden), omitted_mass)
                 and all(_at_most(observed.get(t, 0), m) for t, m in picked.items())
                 and _at_most(observed.get(token, 0), greedy), "word/line mass")
