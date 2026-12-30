import json
import unittest

from evaluation.page_scores import score_page, summarize


NAME, DATE, EXTRA = [0, 0, 8, 4], [0, 8, 8, 4], [0, 16, 8, 4]
REFERENCE = [dict(text="Ada", box=NAME, field="name", style="script", cell=[1, 1]),
             dict(text="1900", box=DATE, field="date", style="print", cell=[1, 2])]


def line(box, text, status="text", *, cell=None):
    return dict(pixel_bounds=box, text=text, status=status, cell=cell)


def draft(*lines, detected=None, reason=None, status="Scanned"):
    return dict(lines=list(lines), layout_status=status, reason=reason,
                detected=[row["pixel_bounds"] for row in lines] if detected is None else detected)


class PageScoresTest(unittest.TestCase):
    def test_exact(self):
        score = score_page(REFERENCE, draft(line(NAME, " ＡＤＡ\t", cell=[1, 1]),
                                            line(DATE, "1900", cell=[1, 2])))
        self.assertEqual(score["char"], dict(edits=0, units=8))
        self.assertEqual(score["word"], dict(edits=0, units=2))
        self.assertEqual(score["fields"], {key: dict(exact=1, total=1) for key in ("name", "date")})
        self.assertEqual(score["cell_localization_proxy"], dict(localized=2, total=2))
        self.assertEqual(score["cell_structure"], dict(total=2, correct=2, exact_text=2, spurious=0))
        self.assertEqual(score["geometry"]["matches"], 2)
        self.assertEqual(json.loads(json.dumps(score)), score)
        self.assertNotIn("ada", json.dumps(score).lower())

    def test_missing_and_extra(self):
        missing = score_page(REFERENCE, draft(line(NAME, "Ada")))
        self.assertEqual(missing["char"]["edits"], 5)  # Including the separator.
        self.assertEqual(missing["geometry"]["missed"], 1)
        self.assertEqual(missing["unresolved_text"], 1)
        self.assertEqual(missing["fields"]["date"], dict(exact=0, total=1))
        extra = score_page(REFERENCE, draft(line(NAME, "Ada"), line(DATE, "1900"),
                                            line(EXTRA, "noise")))
        self.assertEqual(extra["geometry"]["spurious"], 1)
        self.assertEqual(extra["word"]["edits"], 1)
        self.assertEqual(extra["char"]["edits"], 6)

    def test_cell_structure_swapped_identity(self):
        score = score_page(REFERENCE, draft(line(NAME, "Ada", cell=[1, 2]),
                                            line(DATE, "1900", cell=[1, 1])))
        self.assertEqual(score["cell_localization_proxy"], dict(localized=2, total=2))
        self.assertEqual(score["cell_structure"], dict(total=2, correct=0, exact_text=0, spurious=2))
        self.assertEqual(score["char"]["edits"], 0)

    def test_cell_structure_missing_and_extra_tags(self):
        missing = score_page(REFERENCE, draft(line(NAME, "Ada", cell=[1, 1]), line(DATE, "1900")))
        extra = score_page(REFERENCE, draft(line(NAME, "Ada", cell=[1, 1]),
                                            line(DATE, "1900", cell=[1, 2]),
                                            line(EXTRA, "noise", cell=[2, 1])))
        self.assertEqual(missing["cell_structure"], dict(total=2, correct=1, exact_text=1, spurious=0))
        self.assertEqual(extra["cell_structure"], dict(total=2, correct=2, exact_text=2, spurious=1))
        self.assertEqual(summarize([missing, extra])["cell_structure"],
                         dict(total=4, correct=3, exact_text=3, spurious=1))

    def test_reordered(self):
        score = score_page(REFERENCE, draft(line(DATE, "1900", cell=[1, 2]),
                                            line(NAME, "Ada", cell=[1, 1])))
        self.assertEqual(score["word"]["edits"], 2)
        self.assertEqual(score["geometry"]["inversions"], 1)
        self.assertEqual(score["geometry"]["order_pairs"], 1)
        self.assertEqual(score["fields"]["name"]["exact"], 1)
        self.assertEqual(score["cell_structure"], dict(total=2, correct=2, exact_text=2, spurious=0))

    def test_missing_header_does_not_shift_correct_cell_identity(self):
        header = dict(text="Census", box=EXTRA, field="other", cell=None, style="print")
        score = score_page([header, *REFERENCE], draft(line(NAME, "Ada", cell=[1, 1]),
                                                       line(DATE, "1900", cell=[1, 2])))
        self.assertEqual(score["geometry"]["missed"], 1)
        self.assertEqual(score["cell_structure"], dict(total=2, correct=2, exact_text=2, spurious=0))

    def test_merge_and_split(self):
        reports = {"merged": draft(line([0, 0, 8, 12], "Ada 1900", cell=[1, 1])),
                   "split": draft(line([0, 0, 8, 2], "Ada", cell=[1, 1]), line([0, 2, 8, 2], "1900"))}
        for kind, report in reports.items():
            with self.subTest(kind=kind):
                score = score_page(REFERENCE, report)
                self.assertEqual(score["geometry"][kind], 1)
                self.assertEqual(score["char"]["edits"], 0)
                self.assertEqual(score["fields"]["name"], dict(exact=0, total=1))
                self.assertEqual(score["cell_localization_proxy"]["localized"], 0)
                self.assertEqual(score["cell_structure"],
                                 dict(total=2, correct=0, exact_text=0, spurious=1))

    def test_sliver_not_a_localized_name_or_comparable_pair(self):
        score = score_page(REFERENCE, draft(line([7, 0, 8, 4], "Ada"), line(DATE, "1900")))
        self.assertEqual(score["geometry"]["weak_overlap"], 1)
        self.assertEqual(score["geometry"]["order_pairs"], 0)
        self.assertEqual(score["fields"]["name"], dict(exact=0, total=1))
        self.assertEqual(score["cell_localization_proxy"], dict(localized=1, total=2))
        self.assertEqual(score["char"]["edits"], 0)

    def test_no_ocr(self):
        score = score_page(REFERENCE, draft(line(NAME, None, "manual", cell=[1, 1]),
                                            line(DATE, None, "timeout", cell=[1, 2])))
        self.assertEqual(score["statuses"], dict(manual=1, timeout=1))
        self.assertEqual(score["cell_structure"], dict(total=2, correct=2, exact_text=0, spurious=0))
        self.assertEqual(score["char"], dict(edits=8, units=8))
        self.assertEqual(score["missing_text"], 2)
        self.assertEqual(score["unresolved_text"], 0)
        self.assertEqual(score["styles"]["script"]["word"], dict(edits=1, units=1))
        self.assertEqual(score["styles"]["print"]["missing_text"], 1)
        self.assertEqual((score["layout_failures"], score["attempt_failures"]), (0, 1))

    def test_limits_and_summary(self):
        blocked = score_page(REFERENCE, draft(detected=[NAME, DATE], reason="crop_limit"))
        layout = score_page(REFERENCE, draft(reason="layout_limit", status="LimitReached"))
        self.assertEqual(blocked["geometry"]["matches"], 2)
        self.assertEqual(blocked["cell_structure"], dict(total=2, correct=0, exact_text=0, spurious=0))
        self.assertEqual(blocked["missing_text"], 2)
        self.assertEqual(blocked["statuses"], {})
        total = summarize([layout, blocked, blocked])
        self.assertEqual(total.keys(), blocked.keys())
        self.assertEqual(total["char"], dict(edits=24, units=24))
        self.assertEqual(total["reasons"], dict(layout_limit=1, crop_limit=2))
        self.assertEqual(total["layout_statuses"], dict(LimitReached=1, Scanned=2))
        self.assertEqual((total["layout_failures"], total["attempt_blocked_pages"]), (1, 2))
        self.assertEqual(summarize([])["pages"], 0)

    def test_edit_budget(self):
        text = "x" * 3000
        with self.assertRaisesRegex(ValueError, "edit budget"):
            score_page([dict(REFERENCE[0], text=text)], draft(line(NAME, text)))
