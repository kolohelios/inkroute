import unittest

from evaluation.vlm_scores import score_records


class VlmScoresTest(unittest.TestCase):
    def assert_scores(self, expected, actual, **counts):
        want = dict.fromkeys(("targets", "exact", "verbatim", "wrong", "missing", "unsupported",
                              "extra_rows", "exact_rows", "reference_rows",
                              "char_edits", "char_units"), 0)
        want.update(counts)
        score = score_records(expected, actual)
        self.assertEqual(score, want)
        self.assertTrue(all(type(value) is int for value in score.values()))
        self.assertEqual(score["targets"], score["exact"] + score["wrong"] + score["missing"])

    def test_normalized_fields_by_key(self):
        self.assert_scores(
            [{"left": "Ａ  BB", "right": "\t"}],
            [{"right": None, "left": " a\tbb "}],
            targets=1, exact=1, exact_rows=1, reference_rows=1, char_units=4,
        )

    def test_edits_do_not_cross_field_boundaries(self):
        self.assert_scores(
            [{"left": "ab", "right": "c"}], [{"left": "a", "right": "bc"}],
            targets=2, wrong=2, reference_rows=1, char_edits=2, char_units=3,
        )

    def test_dropped_row_shifts_later_rows(self):
        rows = [{"value": value} for value in ("aa", "bb", "cc", "dd")]
        self.assert_scores(
            rows, rows[:1] + rows[2:], targets=4, exact=1, verbatim=1, wrong=2, missing=1,
            exact_rows=1, reference_rows=4, char_edits=6, char_units=8,
        )

    def test_shifted_and_repeated_rows_are_not_rematched(self):
        a, b, c = ({"value": value} for value in ("aa", "bb", "cc"))
        self.assert_scores(
            [a, b, c], [b, c, a, a], targets=3, wrong=3, unsupported=1,
            extra_rows=1, reference_rows=3, char_edits=8, char_units=6,
        )

    def test_abstentions_and_unsupported_values(self):
        self.assert_scores(
            [{"left": "aa", "right": None}, {"left": "bb", "right": "cc"},
             {"left": None, "right": " "}],
            [{"left": None, "right": " Ｘ "}, {"left": "\t", "right": ""},
             {"left": "", "right": None}],
            targets=3, missing=3, unsupported=1, exact_rows=1,
            reference_rows=3, char_edits=7, char_units=6,
        )

    def test_unpaired_blank_rows_still_count_as_rows(self):
        self.assert_scores([{"value": None}], [], reference_rows=1)
        self.assert_scores([], [{"value": " "}, {"value": " xx "}],
                           extra_rows=2, unsupported=1, char_edits=2, char_units=0)
        self.assert_scores([], [])
