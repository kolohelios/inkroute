import copy
import json
from pathlib import Path
import unittest

from evaluation.page_evidence import validate


class PageEvidenceTests(unittest.TestCase):
    def setUp(self):
        frozen = json.loads(Path(__file__).with_name("alternatives.json").read_text(encoding="utf-8"))
        self.alternatives = {**frozen["alternatives"], "calibrated": False}
        self.text = frozen["text"]

    def test_frozen_example(self):
        self.assertIsNone(validate(self.alternatives, self.text))
        for data, text in [(None, self.text), ([], self.text), (self.alternatives, None),
                           (self.alternatives, self.text + " "), (self.alternatives, "\ud800")]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate(data, text)

    def test_utf8_offsets_and_rust_whitespace(self):
        text = " é\x1cx\u2003犬"
        data = {
            "decoder": "ctc-prefix-v1", "calibrated": False, "beam_width": 512,
            "nonblank_limit": 1, "steps": len(text), "retained_paths": 1,
            "retained_mass": 1, "incompatible_word_count_mass": 0,
            "lines": [{"text": text, "mass": 1}],
            "characters": [dict(symbol=c, start=i, end=i + 1, peak_step=i,
                                emission=1, blank=0, competitors=[]) for i, c in enumerate(text)],
            "words": [dict(text=t, byte_start=s, byte_end=e, greedy_mass=1,
                           candidates=[dict(text=t, mass=1)], omitted_candidate_count=0,
                           omitted_mass=0) for t, s, e in [("é\x1cx", 1, 5), ("犬", 8, 11)]],
        }
        self.assertIsNone(validate(data, text))
        data["words"][1]["byte_start"] = text.index("犬")
        with self.assertRaises(ValueError):
            validate(data, text)

    def test_blank_line_candidate_is_incompatible(self):
        data = {
            "decoder": "ctc-prefix-v1", "calibrated": False, "beam_width": 512,
            "nonblank_limit": 1, "steps": 1, "retained_paths": 2,
            "retained_mass": 1, "incompatible_word_count_mass": 0.25,
            "lines": [{"text": "é", "mass": 0.75}, {"text": "", "mass": 0.25}],
            "characters": [dict(symbol="é", start=0, end=1, peak_step=0,
                                emission=0.75, blank=0.25, competitors=[])],
            "words": [dict(text="é", byte_start=0, byte_end=2, greedy_mass=0.75,
                           candidates=[dict(text="é", mass=0.75)],
                           omitted_candidate_count=0, omitted_mass=0)],
        }
        self.assertIsNone(validate(data, "é"))
        data["incompatible_word_count_mass"] = 0
        with self.assertRaises(ValueError):
            validate(data, "é")

    def test_mutations(self):
        missing = object()
        mutations = [
            (("calibrated",), missing), (("extra",), 0), (("calibrated",), 0),
            (("calibrated",), True), (("decoder",), "ctc-prefix-v2"),
            (("beam_width",), 512.0), (("steps",), 385), (("nonblank_limit",), 17),
            (("retained_paths",), True), (("retained_paths",), 513),
            (("retained_mass",), float("nan")), (("retained_mass",), float("inf")),
            (("retained_mass",), 1.01), (("retained_mass",), 10**400),
            (("incompatible_word_count_mass",), 0.2),
            (("characters", 0, "symbol"), "X"), (("characters", 1, "start"), 0),
            (("characters", 0, "peak_step"), 1), (("characters", 0, "blank"), True),
            (("characters", 0, "blank"), 1), (("characters", 0, "competitors"), []),
            (("characters", 0, "competitors", 1, "symbol"), "t"),
            (("characters", 0, "competitors", 1, "emission"), 0.01),
            (("words", 0, "byte_start"), False), (("words", 0, "byte_end"), 2),
            (("words", 1, "text"), "river"), (("words", 1, "greedy_mass"), 0.01),
            (("words", 1, "omitted_candidate_count"), 0),
            (("words", 1, "omitted_candidate_count"), 512),
            (("words", 1, "omitted_mass"), 0), (("words", 1, "omitted_mass"), 0.04),
            (("words", 1, "candidates", 1, "text"), "two words"),
            (("words", 1, "candidates", 1, "text"), "niver"),
            (("words", 1, "candidates", 1, "mass"), 0.9),
            (("lines",), []), (("lines", 0, "mass"), 0),
            (("lines", 1, "mass"), 0.9), (("lines", 1, "text"), "river"),
            (("lines", 1, "text"), "The \ud800"), (("lines", 0, "extra"), 0),
        ]
        for path, value in mutations:
            data = copy.deepcopy(self.alternatives)
            parent = data
            for key in path[:-1]:
                parent = parent[key]
            if value is missing:
                del parent[path[-1]]
            else:
                parent[path[-1]] = value
            with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                validate(data, self.text)
