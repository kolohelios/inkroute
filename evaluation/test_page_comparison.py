"""Synthetic tests for offline whole-page and contextual scoring."""

import unittest

from evaluation.page_comparison import page, paired_lines


def band(text):
    return dict(role="band", attempts=[dict(engine="apple_vision", text=text)])


class PageComparisonTests(unittest.TestCase):
    def test_only_independent_band_readings_in_report_order(self):
        report = dict(items=[band("Red hill"), dict(role="writing"), band(None),
                             dict(role="band", attempts=[]), band("road")])
        counts = page(report, "Red hill hill road", "Red hill hill tree")
        self.assertEqual(counts["words"], 4)
        self.assertEqual((counts["before_edits"], counts["after_edits"]), (1, 1))
        self.assertEqual((counts["gained"], counts["lost"], counts["extra"]), (1, 1, 1))

    def test_abstention_and_failure_do_not_disappear(self):
        for text in (None, "", "   "):
            counts = page(dict(items=[band("Old town")]), "Old town", text)
            self.assertEqual((counts["lost"], counts["after_edits"], counts["worse"]), (2, 2, 1))
            self.assertEqual(counts["after_failed"], int(text is None))
            self.assertEqual(counts["empty"], int(text is not None))

    def test_digit_positions_preserve_repetition_not_entity_identity(self):
        result = page(dict(items=[band("7 town east")]), "7 town 7th", "old town 7th")
        self.assertEqual(result["numbers"], 2)
        self.assertEqual((result["numbers_gained"], result["numbers_lost"]), (1, 1))

    def test_invalid_inputs(self):
        invalid = dict(role="band", attempts=[dict(engine="other", text="Old")])
        for items, ref, text in [([], "Old", ""), ([invalid], "Old", ""),
                                 ([band(None)], "", ""), ([band(None)], "Old", []),
                                 ([band(None)], "Old", "word " * 2049)]:
            with self.assertRaises(ValueError):
                page(dict(items=items), ref, text)

    def test_context_counts_inserted_neighbors_and_unmatched(self):
        counts = paired_lines([(4, "Blue hill"), (7, None)], [(4, "Blue"), (7, "other")],
                              [(4, "Red road Blue hill"), (7, None)])
        self.assertEqual((counts["matched"], counts["unmatched"]), (1, 1))
        self.assertEqual((counts["gained"], counts["lost"], counts["worse"]), (1, 0, 1))
        self.assertEqual((counts["before_edits"], counts["after_edits"]), (1, 2))

    def test_context_requires_the_same_sequence(self):
        sample = [(1, "a"), (2, "b")]
        for other in (sample[:1], sample[::-1], [(1, "a"), (2, 7)]):
            with self.assertRaises(ValueError):
                paired_lines(sample, sample, other)
        with self.assertRaises(ValueError):
            paired_lines(*([sample[:1] * 2] * 3))
