"""Synthetic walkthrough; never require native fonts or Vision in CI."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from evaluation import demo
from evaluation.demo_view import render


def _report(*readings):
    lines = [dict(id=f"line-{i + 1}", status=status, text=text, cell=None,
                  pixel_bounds=[0, i * 20, 80, 10], attempts=[])
             for i, (status, text) in enumerate(readings)]
    return dict(lines=lines, reason=None, layout_status="Scanned", field_pairs=[], side_fields=[],
                paragraphs=[dict(line_ids=[line["id"]]) for line in lines],
                detected=[line["pixel_bounds"] for line in lines])


class DemoTests(unittest.TestCase):
    def test_line_order_statuses_and_suggestions(self):
        report = _report(("text", "Márta"), ("manual", None), ("no_text", None),
                         ("failed", None), ("unavailable", None), ("text", " \t"))
        report["lines"][0]["cell"] = [2, 3]
        report["side_fields"] = [dict(label_line_id="line-2", value_line_id="line-6")]
        self.assertEqual(render(report).splitlines(), [
            "line-1 (row 2, col 3): OCR: Márta", "line-2: [manual]", "line-3: [blank]",
            "line-4: [failed]", "line-5: [failed: unavailable]", "line-6: [blank]",
            "Proposed side fields: line-2 -> line-6", "Lines without a reading: 5/6",
        ])
        self.assertEqual(render(dict(_report(), reason="unsplit")), "No draft lines: unsplit")

    def test_worker_cannot_insert_terminal_commands_or_extra_rows(self):
        report = _report(("text", "A\x1b[31m\r\nline-4: \u202e\u200b\\B"))
        self.assertEqual(render(report).splitlines(), [
            r"line-1: OCR: A\x1b[31m\r\nline-4: \u202e\u200b\\B", "Lines without a reading: 0/1",
        ])

    def test_reference_is_separate_and_includes_missing_lines(self):
        report = _report(("text", "one"), ("text", "two"))
        refs = [dict(text=text, style="print", field="other", cell=None, box=[0, i * 20, 80, 10])
                for i, text in enumerate(("ONE", "tow", "three"))]
        before = render(report)
        output = demo._comparison(refs, report, True)
        self.assertIn("2/3 lines localized", output)
        self.assertNotIn("ONE", output)
        self.assertIn("Reference (line-2): tow", output)
        self.assertIn("Reference (no matched draft line): three", output)
        self.assertEqual(render(report), before)
        self.assertEqual(demo._comparison(refs, report, False), "Synthetic check: 2/3 lines localized")

    def test_changed_worker_withholds_page_and_exits_unsuccessfully(self):
        refs = [dict(text="expected", style="print", field="other", cell=None, box=[0, 0, 80, 10])]
        with (patch.object(demo, "_worker_digest", side_effect=["a", "b", "a", "c"]),
              patch.object(demo, "pages", return_value=[("birth_certificate", object(), refs)]),
              patch.object(demo, "pen_pages", return_value=[]),
              patch.object(demo, "invoke", return_value=(_report(("text", "withheld")), 10)),
              redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()) as error,
              self.assertRaises(SystemExit) as stopped):
            demo.main(["/binary", "--vision", "/worker"])
        self.assertEqual(stopped.exception.code, 1)
        self.assertNotIn("withheld", output.getvalue())
        self.assertIn("demo incomplete", error.getvalue())

    def test_wrapper_rejects_page_paths_before_build(self):
        for args in (["page.png"], ["--layout-only", "page.png"], ["--vision"], [""]):
            result = subprocess.run(["bash", "evaluation/demo.sh", *args], capture_output=True)
            self.assertEqual((result.returncode, result.stdout), (2, b""))
            self.assertIn(b"usage:", result.stderr)

    @unittest.skipUnless(os.environ.get("INKROUTE_DRAFT_BIN"), "requires packaged draft")
    def test_layout_walkthrough_uses_packaged_draft_without_inventing_text(self):
        with patch.object(demo, "invoke", wraps=demo.invoke) as invoke:
            binary = Path(os.environ["INKROUTE_DRAFT_BIN"])
            header, certificate, census, letter, pen, cursive = demo.walkthrough(binary, None)
        self.assertEqual(invoke.call_count, 5)
        for call in invoke.call_args_list:
            self.assertEqual(len(call.args), 3)
            self.assertIsNone(call.args[2])
            self.assertEqual(call.kwargs, dict(paragraphs=True, field_pairs=True, side_fields=True))
        self.assertIn("layout only, no OCR", header)
        self.assertIn("Proposed field pairs: line-2 -> line-3, line-4 -> line-5", certificate)
        self.assertIn("line-9 (row 3, col 2)", census)
        self.assertIn("continuous word strokes", cursive)
        for section, count in zip((certificate, census, letter, pen, cursive), (6, 9, 7, 5, 5), strict=True):
            self.assertEqual(section.count("[manual]"), count)
            self.assertIn(f"{count}/{count} lines localized", section)
            self.assertNotIn("Reference", section)
            self.assertNotIn("edits", section)
