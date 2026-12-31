"""Exercise the synthetic count gate, crop transport, scoring and frozen replay."""

import os
from struct import unpack
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from evaluation import jev_multi as multi


class MultiTests(unittest.TestCase):
    def test_count_gates_box_answers_even_when_high_confidence(self):
        full = dict(type="box", confidence=1, box=dict(left=0, top=0, right=1, bottom=1))
        answers = dict.fromkeys(multi.ORDINALS, full)
        for choice in (None, [], "four", "none"):
            answers["count"] = dict(type="choice", choice=choice)
            self.assertEqual(multi.proposals(answers, (10, 15)), (0 if choice == "none" else None, []))
        answers["count"] = dict(type="choice", choice="two")
        self.assertEqual(multi.proposals(answers, (10, 15)), (2, [(0, 0, 10, 15)] * 2))
        answers["first"] = dict(type="refusal")
        answers["second"] = dict(type="box", box=dict(left=0.12, top=0.2, right=0.22, bottom=0.45))
        self.assertEqual(multi.proposals(answers, (10, 15)), (2, [(1, 3, 3, 7)]))
        answers["count"]["confidence"] = True
        self.assertEqual(multi.proposals(answers, (10, 15)), (None, []))

    def test_original_pixels_at_edges_and_under_rule(self):
        image = Image.new("L", (30, 30), 255)
        draw = ImageDraw.Draw(image)
        draw.rectangle((1, 2, 7, 9), fill=32)
        draw.line((0, 6, 29, 6), fill=100)
        box = multi.refine(image, (0, 0, 12, 12))
        self.assertEqual(box, (1, 2, 8, 10))
        data = multi.frame(image, box, 12)
        self.assertEqual(unpack(">4sII", data[:12]), (b"INK1", 20, 22))
        self.assertEqual(data[12:], image.crop((0, 0, 20, 22)).tobytes())
        self.assertEqual(image.getpixel((2, 6)), 100)

    def test_no_ink_and_equal_overlaps_leave_proposal_alone(self):
        image = Image.new("L", (100, 100), 255)
        box = (20, 20, 60, 60)
        self.assertEqual(multi.refine(image, box), box)
        draw = ImageDraw.Draw(image)
        for y in (25, 45):
            draw.rectangle((24, y, 48, y + 8), fill=0)
        self.assertEqual(multi.refine(image, box), box)

    def test_missing_count_is_not_correct_on_empty_pages(self):
        report = multi.benchmark(lambda body: None, lambda data: None)
        self.assertEqual(report["totals"]["count_correct"], 0)
        self.assertEqual(report["totals"]["tight"]["missed"], 12)
        self.assertEqual(report["totals"]["refined"]["char_edits"], 175)

    def test_replay_requires_matching_pixels_and_questions(self):
        with patch.dict(multi.QUESTIONS, other={}), self.assertRaisesRegex(ValueError, "request"):
            multi.replay()
        with patch.object(multi, "frame", return_value=b"changed"), self.assertRaisesRegex(ValueError, "crop"):
            multi.replay()

    def test_replay(self):
        report = multi.replay(os.environ.get("INKROUTE_JEV_EVALUATOR"))
        rows, totals = report["pages"], report["totals"]
        self.assertEqual(totals["count_correct"], 8)
        self.assertEqual([(r["raw_boxes"], r["boxes"]) for r in rows[:2]], [(3, []), (3, [])])
        expected_scores = [(10, 6, 46, 24), (10, 10, 41, 18), (12, 5, 7, 7),
                           (12, 12, 0, 0), (12, 10, 2, 2), (12, 11, 1, 1)]
        for arm, expected in zip(multi.ARMS, expected_scores, strict=True):
            result = totals[arm]
            self.assertEqual((result["units"], result["ordered_units"]), (175, 181))
            self.assertEqual((result["matches"], result["exact"], result["char_edits"],
                              result["ordered_edits"]), expected)
        if "layout" in rows[0]:
            self.assertEqual(sum(r["layout"]["covered"] for r in rows), 6)
