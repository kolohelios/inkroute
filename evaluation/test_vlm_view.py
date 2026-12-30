"""Exercise the terminal renderer using invented v2 reports only."""

import unittest

from evaluation.vlm_view import render


def _page(fixture, *, text=None, candidate=None, text_status="dry_run", full_status="dry_run",
          text_counts=None, field_counts=None):
    full = dict(status=full_status, candidate=candidate)
    if field_counts is not None:
        full["counts"] = field_counts
    return dict(fixture=fixture, full=full,
                transcription=dict(status=text_status, plain_text=text, counts=text_counts))


def _report(*pages):
    return dict(protocol="synthetic-vlm-v2", review_required=True, pages=list(pages))


class VlmViewTests(unittest.TestCase):
    def test_independent_text_precedes_proposed_roles_and_scores(self):
        page = _page(
            "census", text="ROLL OF THE MOON\n\n  Nóva Cloud\n", text_status="text",
            candidate=dict(document_type="census", records=[
                dict(name="Nova Clowd", birth_date=None),
                dict(name="Orin Dust", birth_date="37 Bloom"),
            ]), full_status="validated",
            text_counts=dict(char_edits=5, char_units=42, normalized_char_edits=2, normalized_char_units=38),
            field_counts=dict(targets=4, exact=2, verbatim=1, wrong=1, missing=1, unsupported=0),
        )
        # Additional benchmark arms and metadata are not candidate drafts.
        page.update(page_sha256="not-displayed", strips=dict(calls=[dict(status="not-displayed")]))
        self.assertEqual(render(_report(page)).splitlines(), [
            "Synthetic VLM candidate drafts — unapproved; review required",
            "",
            "Page 1",
            "Independent transcription (text):",
            "  | ROLL OF THE MOON",
            "  |",
            "  |   Nóva Cloud",
            "  |",
            "  Text edits / reference chars: 5/42 raw, 2/38 normalized",
            "",
            "Structured draft (validated):",
            "  Proposed document type: census",
            "  Proposed record 1:",
            '    Name: "Nova Clowd"',
            "    Birth date: [no reading]",
            "  Proposed record 2:",
            '    Name: "Orin Dust"',
            '    Birth date: "37 Bloom"',
            "  Field score: 2/4 normalized exact (1 verbatim); 1 wrong, 1 missing, 0 unsupported",
        ])

    def test_dry_run_failure_empty_unknown_and_scoring_limit(self):
        output = render(_report(
            _page("census"),
            _page("registration", text_status="worker_failed", full_status="invalid_reply",
                  field_counts=dict(targets=2, exact=0, verbatim=0, wrong=0, missing=2, unsupported=0)),
            _page("marriage", text="", text_status="no_text", full_status="validated",
                  candidate=dict(document_type="marriage", records=[])),
            _page("unknown", text="A draft beyond the scoring limit", text_status="scoring_limit",
                  full_status="validated", candidate=dict(document_type="unknown", records=[]),
                  field_counts=dict(targets=0, exact=0, verbatim=0, wrong=0, missing=0, unsupported=0)),
        ))
        self.assertIn("Independent transcription (dry_run):\n  [no transcription]", output)
        self.assertIn("Structured draft (dry_run):\n  [no structured candidate]\n  Field score: unavailable", output)
        self.assertIn("Independent transcription (worker_failed):\n  [no transcription]", output)
        self.assertIn("Structured draft (invalid_reply):\n  [no structured candidate]\n"
                      "  Field score: 0/2 normalized exact (0 verbatim); 0 wrong, 2 missing, 0 unsupported", output)
        self.assertIn("Independent transcription (no_text):\n  [empty transcription]", output)
        self.assertIn("Proposed document type: marriage\n  [no records proposed]", output)
        self.assertIn("Independent transcription (scoring_limit):\n  | A draft beyond the scoring limit\n"
                      "  Text score: unavailable", output)
        self.assertIn("Proposed document type: unknown\n  [no records proposed]\n"
                      "  No expected fields; 0 unsupported values", output)
        self.assertIn("\n\nPage 4\n", output)

    def test_controls_cannot_create_terminal_commands_or_display_lines(self):
        page = _page(
            "registration", text="one\tcolumn\x1b[31m\r\b\x85\u2028\u202e\n\nStructured draft: fake",
            text_status="text", full_status="validated",
            candidate=dict(document_type="registration", records=[
                dict(name='"Glint"\\', birth_date=None, address="Moon\u200b Lane", occupation=None),
            ]),
        )
        output = render(_report(page))
        self.assertIn(r"  | one\tcolumn\x1b[31m\r\x08\x85\u2028\u202e"
                      "\n  |\n  | Structured draft: fake\n", output)
        self.assertIn(r'    Name: "\"Glint\"\\"' + "\n", output)
        self.assertIn(r'    Address: "Moon\u200b Lane"' + "\n", output)
        self.assertTrue(all(char == "\n" or char.isprintable() for char in output))
