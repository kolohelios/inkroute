from copy import deepcopy
import json
import unittest

from evaluation.compare_scores import score_comparison, summarize_comparisons


NAME, DATE, EXTRA = [0, 0, 8, 4], [0, 8, 8, 4], [0, 16, 8, 4]
REFERENCE = [dict(text="Ada", box=NAME, field="name", style="script", cell=[1, 1]),
             dict(text="1900", box=DATE, field="date", style="print", cell=[1, 2])]
ENGINES = ("apple_vision", "revcity")


def line(box, vision, revcity, *, statuses=("text", "text"), cell=None):
    attempts = [dict(engine=engine, text=text, status=status, runtime_sha256=None)
                for engine, text, status in zip(ENGINES, (vision, revcity), statuses, strict=True)]
    return dict(pixel_bounds=box, cell=cell, text=None, status="comparison", attempts=attempts)


def draft(*lines, detected=None, reason=None, layout_status="Scanned"):
    return dict(lines=list(lines), reason=reason, layout_status=layout_status,
                detected=[row["pixel_bounds"] for row in lines] if detected is None else detected)


class CompareScoresTest(unittest.TestCase):
    def test_normalized_agreement_and_independent_disagreements(self):
        ref = [*REFERENCE, dict(text="Filed", box=EXTRA, field="other", style="print", cell=None)]
        report = draft(line(NAME, " ＡＤＡ\t", "ada", cell=[1, 1]),
                       line(DATE, "1900", "1901", cell=[1, 2]),
                       line(EXTRA, "Field", "Filed"))
        original = deepcopy(report)
        score = score_comparison(ref, report)
        self.assertEqual(report, original)
        self.assertEqual(score["pairs"], dict(agreement=1, disagreement=2, single_text=0, neither=0,
                                             revcity_not_dispatched=0,
                                             both_exact=1, vision_only_exact=1, revcity_only_exact=1,
                                             neither_exact=0))
        self.assertEqual(score["apple_vision"]["fields"]["date"], dict(exact=1, total=1))
        self.assertEqual(score["revcity"]["fields"]["date"], dict(exact=0, total=1))
        for engine in ENGINES:
            self.assertEqual(score[engine]["word"], dict(edits=1, units=3))
            self.assertEqual(score[engine]["cell_structure"]["correct"], 2)
            self.assertEqual(score[engine]["statuses"], dict(text=3))
        self.assertNotIn("filed", json.dumps(score).lower())

    def test_extra_missing_and_weak_overlap(self):
        score = score_comparison(REFERENCE, draft(line([7, 0, 8, 4], "Ada", "Ada"),
                                                  line(EXTRA, "1900", "\t")))
        self.assertEqual(score["pairs"], dict(agreement=1, disagreement=0, single_text=1, neither=0,
                                             revcity_not_dispatched=0,
                                             both_exact=0, vision_only_exact=0, revcity_only_exact=0,
                                             neither_exact=2))
        geometry = score["apple_vision"]["geometry"]
        self.assertEqual(geometry, score["revcity"]["geometry"])
        self.assertEqual((geometry["spurious"], geometry["missed"], geometry["weak_overlap"]),
                         (1, 1, 1))
        self.assertEqual(score["apple_vision"]["char"]["edits"], 0)

    def test_split_prevents_exact_even_at_iou_threshold(self):
        score = score_comparison(REFERENCE[:1], draft(line([0, 0, 8, 2], "Ada", "Ada"),
                                                      line([0, 2, 8, 2], None, None,
                                                           statuses=("no_text", "no_text"))))
        self.assertEqual(score["pairs"]["agreement"], 1)
        self.assertEqual(score["pairs"]["neither"], 1)
        self.assertEqual(score["pairs"]["neither_exact"], 1)

    def test_failures_and_empty_pages(self):
        failed = score_comparison(REFERENCE, draft(line(NAME, None, "Ada", statuses=("timeout", "text")),
                                                   line(DATE, None, None, statuses=("no_text", "unavailable"))))
        self.assertEqual(failed["pairs"], dict(agreement=0, disagreement=0, single_text=1, neither=1,
                                              revcity_not_dispatched=1,
                                              both_exact=0, vision_only_exact=0, revcity_only_exact=1,
                                              neither_exact=1))
        self.assertEqual(failed["apple_vision"]["statuses"], dict(timeout=1, no_text=1))
        self.assertEqual(failed["revcity"]["statuses"], dict(text=1, unavailable=1))
        for engine in ENGINES:
            self.assertEqual(failed[engine]["attempt_failures"], 1)

        empty = score_comparison(REFERENCE, draft())
        blocked = score_comparison(REFERENCE, draft(detected=[NAME, DATE], reason="crop_limit"))
        layout = score_comparison(REFERENCE, draft(reason="layout_limit", layout_status="LimitReached"))
        for score in (empty, blocked, layout):
            self.assertEqual(score["pairs"], dict(agreement=0, disagreement=0, single_text=0, neither=0,
                                                 revcity_not_dispatched=0,
                                                 both_exact=0, vision_only_exact=0, revcity_only_exact=0,
                                                 neither_exact=2))
        for engine in ENGINES:
            self.assertEqual(empty[engine]["geometry"]["missed"], 2)
            self.assertEqual(blocked[engine]["geometry"]["matches"], 2)
            self.assertEqual(blocked[engine]["attempt_blocked_pages"], 1)
            self.assertEqual(layout[engine]["layout_failures"], 1)

    def test_unavailable_after_verification_is_not_a_predispatch_refusal(self):
        row = line(NAME, "Ada", None, statuses=("text", "unavailable"))
        row["attempts"][1]["runtime_sha256"] = "b" * 64
        pairs = score_comparison(REFERENCE, draft(row))["pairs"]
        self.assertEqual(pairs["single_text"], 1)
        self.assertEqual(pairs["revcity_not_dispatched"], 0)

    def test_grouped_summary_and_empty_iterable(self):
        success = score_comparison(REFERENCE, draft(line(NAME, "Ada", "Ada"), line(DATE, "1900", "1901")))
        empty = score_comparison(REFERENCE, draft())
        zero = summarize_comparisons(iter(()))
        total = summarize_comparisons(iter((success, empty, success)))
        self.assertEqual(total, summarize_comparisons(iter((summarize_comparisons((success, empty)),
                                                           zero, summarize_comparisons((success,))))))
        self.assertEqual(zero["pairs"], dict.fromkeys(success["pairs"], 0))
        self.assertEqual(total["pairs"]["agreement"], 2)
        self.assertEqual(total["pairs"]["vision_only_exact"], 2)
        self.assertEqual(total["pairs"]["neither_exact"], 2)
        for engine in ENGINES:
            self.assertEqual(zero[engine]["pages"], 0)
            self.assertEqual(total[engine]["pages"], 3)
            self.assertEqual(total[engine]["statuses"], dict(text=4))

    def test_refusal_and_score_page_guards(self):
        with self.assertRaisesRegex(ValueError, "refused"):
            score_comparison(REFERENCE, None)
        with self.assertRaisesRegex(ValueError, "nonempty"):
            score_comparison([], draft())
        text = "x" * 3000
        with self.assertRaisesRegex(ValueError, "edit budget"):
            score_comparison([dict(REFERENCE[0], text=text)], draft(line(NAME, "Ada", text)))
