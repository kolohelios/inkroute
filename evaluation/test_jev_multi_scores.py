import unittest

from evaluation.jev_multi_scores import score


LEFT = (0, 0, 10, 10)
RIGHT = (10, 0, 20, 10)


class JevMultiScoresTest(unittest.TestCase):
    def test_normalized_match_and_absent_proposal(self):
        self.assertEqual(
            score([(LEFT, "Ａ B"), (RIGHT, " Lost ")], [(LEFT, " a\tb ")]),
            dict(targets=2, proposals=1, matches=1, missed=1, extra=0,
                 exact=1, units=7, char_edits=4, pairs=[[0, 0, 1.0]]),
        )

    def test_duplicate_proposal_breaks_tie_by_index_not_text(self):
        self.assertEqual(
            score([(LEFT, "cat")], [(LEFT, "bat"), (LEFT, " CAT ")]),
            dict(targets=1, proposals=2, matches=1, missed=0, extra=1,
                 exact=0, units=3, char_edits=4, pairs=[[0, 0, 1.0]]),
        )

    def test_swapped_readings_are_not_realigned(self):
        self.assertEqual(
            score([(LEFT, "a"), (RIGHT, "b")], [(RIGHT, "a"), (LEFT, "b")]),
            dict(targets=2, proposals=2, matches=2, missed=0, extra=0,
                 exact=0, units=2, char_edits=2, pairs=[[0, 1, 1.0], [1, 0, 1.0]]),
        )

    def test_perfect_text_at_wrong_geometry_is_both_missed_and_extra(self):
        for proposal in (RIGHT, (4, 0, 14, 10)):
            with self.subTest(proposal=proposal):
                self.assertEqual(
                    score([(LEFT, "cat")], [(proposal, "cat")]),
                    dict(targets=1, proposals=1, matches=0, missed=1, extra=1,
                         exact=0, units=3, char_edits=6, pairs=[]),
                )

    def test_cardinality_beats_iou_and_accepts_half_overlap(self):
        shifted = (5, 0, 15, 10)
        wide = (0, 0, 15, 10)
        half = (0, 0, 5, 10)
        result = score([(LEFT, "a"), (shifted, "b")], [(wide, "b"), (half, "a")])
        self.assertEqual(result["pairs"], [[0, 1, 0.5], [1, 0, 2 / 3]])
        self.assertEqual(result["exact"], 2)

    def test_iou_beats_index_order(self):
        shifted = (2, 0, 12, 10)
        result = score([(LEFT, "a"), (shifted, "b")], [(shifted, "a"), (LEFT, "b")])
        self.assertEqual(result["pairs"], [[0, 1, 1.0], [1, 0, 1.0]])
        self.assertEqual(result["exact"], 0)

    def test_failed_ocr_keeps_geometry_but_is_not_exact(self):
        self.assertEqual(
            score([(LEFT, "cat"), (RIGHT, "")], [(LEFT, None), (RIGHT, None)]),
            dict(targets=2, proposals=2, matches=2, missed=0, extra=0,
                 exact=0, units=3, char_edits=3, pairs=[[0, 0, 1.0], [1, 1, 1.0]]),
        )

    def test_empty_inputs(self):
        self.assertEqual(
            score([], []),
            dict(targets=0, proposals=0, matches=0, missed=0, extra=0,
                 exact=0, units=0, char_edits=0, pairs=[]),
        )
        self.assertEqual(score([(LEFT, "cat")], [])["char_edits"], 3)
        self.assertEqual(score([], [(LEFT, "cat"), (RIGHT, None)])["char_edits"], 3)
