import unittest

from evaluation.popp_scores import score_rows


class PoppScoresTests(unittest.TestCase):
    def test_overlapping_rows_require_reassigning_the_best_proposal(self):
        reference = [[0, 4, 10, 12], [0, 8, 10, 12]]
        detected = [[0, 4, 10, 12], [0, 0, 10, 12]]
        self.assertEqual(score_rows(reference, detected), {
            "references": 2,
            "proposals": 2,
            "matches": 2,
            "unmatched_references": 0,
            "unmatched_proposals": 0,
            "inversions": 1,
            "order_pairs": 1,
        })

    def test_prefer_maximum_total_iou_over_displacing_an_exact_match(self):
        reference = [[0, 0, 10, 15], [0, 2, 10, 15]]
        detected = [[0, 0, 10, 15], [0, 5, 10, 15]]
        self.assertEqual(score_rows(reference, detected)["inversions"], 0)
        self.assertEqual(score_rows(reference, detected[::-1])["inversions"], 1)

    def test_threshold_is_inclusive_and_exact(self):
        width = 2**54
        reference = [[0, 0, width, 1]]
        for overlap, matches in [(width // 2, 1), (width // 2 - 1, 0), (0, 0)]:
            with self.subTest(overlap=overlap):
                detected = [[width - overlap, 0, max(1, overlap), 1]]
                self.assertEqual(score_rows(reference, detected)["matches"], matches)

    def test_order_uses_input_indices_and_only_matched_rows(self):
        rows = [[0, y, 10, 4] for y in (30, 0, 20, 10, 40)]
        result = score_rows(rows[:4], [rows[i] for i in (3, 4, 0, 2)])
        self.assertEqual(result["inversions"], 2)
        self.assertEqual(result["order_pairs"], 3)
        self.assertEqual(result["unmatched_references"], 1)
        self.assertEqual(result["unmatched_proposals"], 1)

    def test_higher_iou_precedes_an_earlier_proposal(self):
        first, second = [0, 0, 10, 4], [0, 20, 10, 4]
        result = score_rows([first, second], [[0, 0, 9, 4], second, first])
        self.assertEqual(result["matches"], 2)
        self.assertEqual(result["inversions"], 1)

    def test_duplicate_proposals_are_distinct_and_ties_use_input_index(self):
        first, second = [0, 0, 10, 4], [0, 20, 10, 4]
        result = score_rows([first, second], [first, second, first])
        self.assertEqual(result["matches"], 2)
        self.assertEqual(result["unmatched_proposals"], 1)
        self.assertEqual(result["inversions"], 0)
        result = score_rows([first, first], [first])
        self.assertEqual(result["matches"], 1)
        self.assertEqual(result["unmatched_references"], 1)

    def test_abstention_keeps_all_references(self):
        rows = [[0, 0, 10, 4], [0, 10, 10, 4]]
        self.assertEqual(score_rows(rows, []), {
            "references": 2,
            "proposals": 0,
            "matches": 0,
            "unmatched_references": 2,
            "unmatched_proposals": 0,
            "inversions": 0,
            "order_pairs": 0,
        })
        self.assertEqual(score_rows([], rows)["unmatched_proposals"], 2)


if __name__ == "__main__":
    unittest.main()
