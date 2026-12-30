import unittest
from unittest.mock import patch

from evaluation.vlm_text import score_transcription


def _slot(text, x=0, y=0, cell=None):
    return dict(text=text, box=[x, y, 5, 3], cell=cell)


class VlmTextTest(unittest.TestCase):
    def test_heading_headers_and_cells(self):
        reference = [
            _slot("Roll"),
            _slot("Name", y=10), _slot("Year", x=20, y=10),
            _slot("Ada", y=20, cell=[1, 1]), _slot("1840", x=20, y=21, cell=[1, 2]),
            _slot("Bo", y=30, cell=[2, 1]), _slot("1842", x=20, y=30, cell=[2, 2]),
            _slot("Filed", y=40),
        ]
        text = "Roll\nName\tYear\nAda\t1840\nBo\t1842\nFiled"
        self.assertEqual(score_transcription(reference, text), dict(
            verbatim=True, char_edits=0, char_units=len(text),
            normalized_char_edits=0, normalized_char_units=len(text),
            word_edits=0, word_units=8, reference_lines=5, emitted_lines=5,
        ))
        flattened = score_transcription(reference, " ".join(text.split()))
        self.assertFalse(flattened["verbatim"])
        self.assertEqual(flattened["char_edits"], 7)
        self.assertEqual(flattened["normalized_char_edits"], 0)
        self.assertEqual(flattened["emitted_lines"], 1)

    def test_only_consecutive_cells_join_and_order_is_preserved(self):
        reference = [_slot("B", x=20, y=10, cell=[1, 2]), _slot("A", y=10, cell=[1, 1]),
                     _slot("Note", y=20), _slot("C", y=30, cell=[1, 3])]
        self.assertTrue(score_transcription(reference, "B\tA\nNote\nC")["verbatim"])

    def test_normalization_does_not_change_raw_scores(self):
        reference = [_slot("Ａ"), _slot("B", y=10)]
        self.assertEqual(score_transcription(reference, "a b"), dict(
            verbatim=False, char_edits=3, char_units=3,
            normalized_char_edits=0, normalized_char_units=3,
            word_edits=0, word_units=2, reference_lines=2, emitted_lines=1,
        ))

    def test_extra_text_and_terminal_newline_are_scored(self):
        score = score_transcription([_slot("Red")], "Red blue\n")
        self.assertFalse(score["verbatim"])
        self.assertEqual(score["char_edits"], 6)
        self.assertEqual(score["normalized_char_edits"], 5)
        self.assertEqual((score["word_edits"], score["word_units"]), (1, 1))
        self.assertEqual(score["emitted_lines"], 1)

    def test_missing_reply_deletes_all_reference_units(self):
        reference = [_slot("Heading"), _slot("Name Ada", y=10)]
        for text in (None, ""):
            with self.subTest(text=text):
                self.assertEqual(score_transcription(reference, text), dict(
                    verbatim=False, char_edits=16, char_units=16,
                    normalized_char_edits=16, normalized_char_units=16,
                    word_edits=3, word_units=3, reference_lines=2, emitted_lines=0,
                ))

    def test_limits_skip_edits_and_keep_denominators(self):
        for truth, text, normalized_units, emitted_lines in (
            ("A", "\n" * 100_001, 1, 100_001),  # raw character cap
            ("a" * 2001, "b" * 2000, 2001, 1),  # raw cell cap
            ("ﬃ" * 700, "b" * 2000, 2100, 1),  # normalized cell cap
        ):
            with self.subTest(raw_units=len(truth), emitted_chars=len(text)):
                with patch("evaluation.vlm_text.edits", side_effect=AssertionError("edit budget")):
                    score = score_transcription([_slot(truth)], text)
                self.assertEqual(score, dict(
                    status="score_limit", verbatim=False, char_edits=None, char_units=len(truth),
                    normalized_char_edits=None, normalized_char_units=normalized_units,
                    word_edits=None, word_units=1, reference_lines=1, emitted_lines=emitted_lines,
                ))
