import unittest

from metrics import alignment, edits, partitions, replay, score
from run import GROUPS


def attempt(text, status="text"):
    return dict(text=text, status=status, elapsed_ms=12, peak_rss_bytes=900)


class EvaluationTests(unittest.TestCase):
    def test_neither_hand_nor_volume_can_cross_the_split(self):
        self.assertEqual(len(partitions(GROUPS)["held_out"]), 2)
        for key in ("hand", "volume"):
            contaminated = dict(GROUPS[1], **{key: GROUPS[0][key]})
            with self.assertRaises(ValueError):
                partitions([GROUPS[0], contaminated])
        with self.assertRaises(ValueError):
            partitions([GROUPS[0]])

    def test_counts_misses_splits_merges_and_spurious_boxes_separately(self):
        slots = [[0, y, 8, 5] for y in (0, 10, 20, 30)]
        boxes = [[0, 0, 2, 2], [4, 0, 3, 2], [1, 10, 2, 11], [1, 25, 1, 5]]
        result = alignment(slots, boxes)
        for key in ("missed", "split", "merged", "spurious"):
            self.assertEqual(result[key], 1)
        self.assertEqual(result["matches"], [None] * 4)
        self.assertEqual(result["order_pairs"], 0)

    def test_order_counts_only_unambiguous_pairs(self):
        slots = [[0, y, 8, 5] for y in (0, 10, 20, 30)]
        result = alignment(slots, [slots[2], slots[0], slots[3]])
        self.assertEqual(result["matches"], [1, None, 0, 2])
        self.assertEqual(result["inversions"], 1)
        self.assertEqual(result["order_pairs"], 3)

    def test_missing_layout_costs_all_reference_units_even_with_perfect_ocr(self):
        plans = {"automatic": "a", "reviewed": "b"}
        attempts = {"a": attempt("12 May"), "b": attempt("", "Timeout")}
        outcomes = replay(attempts, plans, None)
        rows = [dict(field="date", truth="12 May", outcomes=outcomes)]
        for key in ("reviewed", "layout_gated"):
            result = score(rows, key)
            self.assertEqual(result["normalized_char"]["edits"], 6)
            self.assertEqual(result["raw_word"]["edits"], 2)
            self.assertEqual(result["raw_date"], {"exact": 0, "total": 1})
        self.assertEqual(score(rows, "reviewed")["statuses"], {"Timeout": 1})
        self.assertEqual(score(rows, "automatic")["raw_char"]["rate"], 0)
        self.assertIsNone(score(rows, "layout_gated")["peak_rss_bytes"])
        self.assertEqual(replay(attempts, plans, 0)["layout_gated"], attempts["a"])

    def test_normalization_is_explicit_and_rates_are_micro_averaged(self):
        self.assertEqual(edits("kitten", "sitting"), 3)
        rows = [dict(field="name", truth="Éva Vale", outcomes={"a": attempt("E\u0301VA   VALE")}),
                dict(field="date", truth="9", outcomes={"a": attempt("", "no_text")})]
        result = score(rows, "a")
        self.assertEqual(result["raw_name"]["exact"], 0)
        self.assertEqual(result["normalized_name"]["exact"], 1)
        self.assertEqual(result["normalized_char"]["rate"], 1 / 9)
        self.assertEqual(result["normalized_word"]["rate"], 1 / 3)
        self.assertEqual(result["missing_text"], 1)
        self.assertEqual(result["total_worker_ms"], 24)
        self.assertEqual(result["peak_rss_bytes"], 900)


if __name__ == "__main__":
    unittest.main()
