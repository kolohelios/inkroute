"""Synthetic cases for ordered, paired word accounting."""

from collections import Counter
import unittest

from evaluation.preparation_scores import paired, score


class PreparationScoresTests(unittest.TestCase):
    def test_unselected_proposal_can_win_the_geometry_match(self):
        report = {"items": [dict(id=1, role="text", bounds=[0, 0, 30, 10]),
                            dict(id=2, role="writing", bounds=[0, 1, 30, 10]),
                            dict(id=3, role="writing", bounds=[0, 20, 30, 10],
                                 attempts=[dict(engine="apple_vision", text="away")])]}
        lines = [dict(text="near", coords=[(0, 0), (29, 9)]),
                 dict(text="far away", coords=[(0, 20), (29, 29)])]
        result = paired(report, lines, [2, 3], [(2, None), (3, "far")],
                        [(2, "near"), (3, "far away")])
        self.assertEqual(result["localized"], 2)
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["unmatched_before_failed"], 1)
        self.assertEqual(result["gained"], 1)
        self.assertEqual(result["words"], 2)
        self.assertEqual(result["newly_available"], 0)
        self.assertEqual(result["before_available"], 2)
        self.assertEqual(result["better"], 1)
        self.assertEqual(paired(report, lines, [], [], [])["selected"], 0)
        for keys, arm in [([2], []), ([2], [(3, None)]), ([2], [(2, 0)]),
                          ([2, 2], [(2, None), (2, None)]), ([1], [(1, None)])]:
            with self.assertRaises(ValueError):
                paired(report, lines, keys, arm, arm)

    def test_count_only_changes_not_already_covered_by_vision(self):
        result = score("a b c d", "a b", "c d", vision="a d")
        self.assertEqual((result["gained"], result["lost"]), (2, 2))
        self.assertEqual((result["newly_available"], result["no_longer_available"]), (1, 1))
        self.assertEqual((result["before_available"], result["after_available"]), (3, 3))

    def test_shift_does_not_credit_words_out_of_order(self):
        result = score("a b c d", "b c d a", "a b c d")
        self.assertIsInstance(result, Counter)
        self.assertEqual(dict(result), dict(
            words=4, before_edits=2, after_edits=0, before_correct=3,
            after_correct=4, gained=1, lost=0, before_exact=0, after_exact=1,
            before_failed=0, after_failed=0,
        ))

    def test_repeated_word_can_be_both_gained_and_lost(self):
        result = score("red blue red", "red blue", "blue red")
        self.assertEqual((result["before_edits"], result["after_edits"]), (1, 1))
        self.assertEqual((result["before_correct"], result["after_correct"]), (2, 2))
        self.assertEqual((result["gained"], result["lost"]), (1, 1))

    def test_tied_repeat_prefers_matching_at_the_start(self):
        result = score("red red", "red", "wrong red")
        self.assertEqual((result["before_correct"], result["after_correct"]), (1, 1))
        self.assertEqual((result["gained"], result["lost"]), (1, 1))

    def test_maximizes_matches_at_equal_cost_then_prefers_deletion(self):
        result = score("a b", "b", "b a")
        self.assertEqual((result["after_edits"], result["after_correct"]), (2, 1))
        self.assertEqual((result["gained"], result["lost"]), (0, 0))

    def test_does_not_take_extra_edits_to_match_more_words(self):
        result = score("a b c", "x y a", "")
        self.assertEqual((result["before_edits"], result["before_correct"]), (3, 0))

    def test_failure_is_all_deletions_but_normalized_match_is_not_literal(self):
        result = score("Blue hill!", None, "ＢＬＵＥ, HILL")
        self.assertEqual((result["before_edits"], result["after_edits"]), (2, 0))
        self.assertEqual((result["before_correct"], result["after_correct"]), (0, 2))
        self.assertEqual((result["gained"], result["lost"]), (2, 0))
        self.assertEqual((result["before_failed"], result["after_failed"]), (1, 0))
        self.assertEqual((result["before_exact"], result["after_exact"]), (0, 0))

    def test_empty_reference_distinguishes_empty_reading_and_failure(self):
        result = score("", "", None)
        self.assertEqual((result["before_edits"], result["after_edits"]), (0, 0))
        self.assertEqual((result["before_failed"], result["after_failed"]), (0, 1))
        self.assertEqual((result["before_exact"], result["after_exact"]), (1, 0))
        self.assertEqual(score("", "extra words", "")["before_edits"], 2)
