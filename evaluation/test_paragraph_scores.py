import unittest

from evaluation.paragraph_scores import score_paragraphs


def box(i):
    return [0, 8 * i, 8, 4]


REFERENCE = [dict(box=box(i), text=text, field="other", style="print", cell=None, paragraph=group)
             for i, (text, group) in enumerate(zip(("Alpha", "Beta", "Gamma", "Delta", "Echo"),
                                                   (7, 7, 7, 9, 9)))]


def draft(*groups, boxes=None, texts=None, statuses=None, detected=None, reason=None):
    lines, paragraphs = [], []
    for group in groups:
        members = []
        for i in group:
            text = (texts or {}).get(i, REFERENCE[i]["text"] if i < len(REFERENCE) else "Extra")
            line = dict(id=f"line-{len(lines) + 1}", pixel_bounds=(boxes or {}).get(i, box(i)),
                        status=(statuses or {}).get(i, "text"), text=text)
            lines.append(line)
            members.append(line)
        text = (" ".join(line["text"] for line in members)
                if all(line["status"] == "text" and line["text"].strip() for line in members)
                else None)
        paragraphs.append(dict(line_ids=[line["id"] for line in members], text=text))
    return dict(lines=lines, paragraphs=paragraphs, reason=reason,
                detected=[line["pixel_bounds"] for line in lines] if detected is None else detected)


class ParagraphScoresTest(unittest.TestCase):
    def assert_counts(self, report, groups, exact, text_exact, tp, fp, fn, *, reference=REFERENCE):
        self.assertEqual(score_paragraphs(reference, report),
                         dict(reference_groups=2, emitted_groups=groups, exact_groups=exact,
                              text_exact_groups=text_exact, join_tp=tp, join_fp=fp, join_fn=fn))

    def test_normalized_exact_text_and_membership(self):
        self.assert_counts(draft((0, 1, 2), (3, 4), texts={0: " ＡＬＰＨＡ\t"}), 2, 2, 2, 3, 0, 0)
        self.assert_counts(draft((0, 1, 2), (3, 4), texts={0: "Other"}), 2, 2, 1, 3, 0, 0)

    def test_wrong_membership_and_directed_adjacent_joins(self):
        cases = {
            "missed middle": (((0, 2), (3, 4)), (2, 1, 1, 1, 1, 2)),
            "missed group": (((3, 4),), (1, 1, 1, 1, 0, 2)),
            "extra member and group": (((0, 1, 5, 2), (3, 4), (6,)), (3, 1, 1, 2, 2, 1)),
            "swapped lines": (((1, 0, 2), (3, 4)), (2, 1, 1, 1, 2, 2)),
            "swapped entire groups": (((3, 4), (0, 1, 2)), (2, 2, 2, 3, 0, 0)),
            "merged": (((0, 1, 2, 3, 4),), (1, 0, 0, 3, 1, 0)),
            "split": (((0, 1), (2,), (3, 4)), (3, 1, 1, 2, 0, 1)),
            "shifted boundary": (((0, 1), (2, 3, 4)), (2, 0, 0, 2, 1, 1)),
        }
        for kind, (groups, counts) in cases.items():
            with self.subTest(kind=kind):
                self.assert_counts(draft(*groups), *counts)

    def test_repeated_text_at_wrong_geometry_does_not_earn_credit(self):
        reference = [dict(slot, text="Same") for slot in REFERENCE]
        texts = dict.fromkeys(range(5), "Same")
        swapped = draft((3, 1, 2), (0, 4), texts=texts)
        self.assert_counts(swapped, 2, 0, 0, 1, 2, 2, reference=reference)
        weak = draft((0, 1, 2), (3, 4), texts=texts, boxes={0: [7, 0, 8, 4]})
        self.assert_counts(weak, 2, 1, 1, 2, 1, 1, reference=reference)

    def test_ambiguous_line_geometry(self):
        merged_line = draft((0, 2), (3, 4), boxes={0: [0, 0, 8, 12]})
        self.assert_counts(merged_line, 2, 1, 1, 1, 1, 2)
        split_line = draft((0, 5, 1, 2), (3, 4), boxes={0: [0, 0, 8, 2], 5: [0, 2, 8, 2]})
        self.assert_counts(split_line, 2, 1, 1, 2, 2, 1)

    def test_refusals_keep_reference_denominators(self):
        boxes = [slot["box"] for slot in REFERENCE]
        for reason, detected in (("layout_limit", []), ("crop_limit", boxes)):
            with self.subTest(reason=reason):
                self.assert_counts(draft(reason=reason, detected=detected), 0, 0, 0, 0, 0, 3)

    def test_null_text_only_loses_text_credit(self):
        for status, text in (("manual", None), ("unavailable", None), ("text", " \t")):
            with self.subTest(status=status):
                report = draft((0, 1, 2), (3, 4), texts={1: text}, statuses={1: status})
                self.assertIsNone(report["paragraphs"][0]["text"])
                self.assert_counts(report, 2, 2, 1, 3, 0, 0)
