"""Packaged acceptance; set INKROUTE_DRAFT_BIN to the draft executable."""
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest

from PIL import Image

from evaluation import test_draft_cli as packaged

PUBLIC = "--allow-public-layout"
PAGE = ("--page", "7")
USAGE = (2, b"", b"inkroute draft: usage\n")


class PublicLayoutCLITests(unittest.TestCase):
    setUp = packaged.DraftCLITests.setUp
    invoke = packaged.DraftCLITests.invoke

    def test_only_page_is_allowed(self):
        audit = self.root / "launched"
        vision = self.worker_args
        revcity = self.revcity_args
        for worker in (vision[1], revcity[1]):
            worker.write_text(f"#!{Path(sys.executable).resolve()} -IB\n"
                              f"from pathlib import Path\nPath({str(audit)!r}).touch()\n"
                              "import sys\nsys.stdin.buffer.read()\n"
                              "print('{\"version\":1,\"text\":\"synthetic candidate\"}')\n")
            worker.chmod(0o700)
        control = self.invoke(*packaged.DRAFT, *vision, data=self.png)
        self.assertEqual((control.returncode, control.stderr), (0, b""))
        self.assertTrue(audit.is_file(), "synthetic Vision control did not launch")
        audit.unlink()

        extras = [(flag,) for flag in (packaged.ALLOW, PUBLIC, "--classify-script",
                                       "--compare-lines", "--revcity-evidence", "--deskew", "--paragraphs",
                                       "--field-pairs", "--side-fields", "--allow-missing-value",
                                       "--help", "--unknown", "positional")]
        extras += [("--page", "8"), ("--side-fields", "--allow-missing-value"),
                   vision, revcity[:2], revcity[2:], revcity,
                   ("--classify-script", *revcity), ("--compare-lines", *vision, *revcity)]
        rejected = [PAGE, (PUBLIC,), (PUBLIC, "--page")]
        rejected += [(PUBLIC, "--page", page) for page in ("0", "-1", "4294967296", "x")]
        for extra in extras:
            rejected.extend([(*extra, PUBLIC, *PAGE), (PUBLIC, *extra, *PAGE), (PUBLIC, *PAGE, *extra)])
        for args in rejected:
            with self.subTest(args=args):
                result = self.invoke("draft", *args, data=self.png)
                self.assertEqual((result.returncode, result.stdout, result.stderr), USAGE)
                self.assertFalse(audit.exists())

    def test_reports_match_no_worker_synthetic(self):
        with BytesIO() as stream:
            Image.new("L", self.page.size, 255).save(stream, format="PNG")
            blank = stream.getvalue()
        for png, reason, boxes in ((self.png, None, packaged.BOXES), (blank, "no_lines", [])):
            with self.subTest(reason=reason):
                synthetic = self.invoke(*packaged.DRAFT, data=png)
                self.assertEqual((synthetic.returncode, synthetic.stderr), (0, b""))
                for args in ((PUBLIC, *PAGE), (*PAGE, PUBLIC)):
                    public = self.invoke("draft", *args, data=png)
                    self.assertEqual((public.returncode, public.stdout, public.stderr),
                                     (0, synthetic.stdout, b""))
                report = json.loads(public.stdout)
                self.assertIs(report["review_required"], True)
                self.assertEqual((report["page"], report["reason"], report["detected"]), (7, reason, boxes))
                for key in ("paragraphs", "field_pairs", "side_fields"):
                    self.assertNotIn(key, report)
                    self.assertNotIn(f"{key}_version", report)
                lines = report["lines"]
                self.assertEqual([line["pixel_bounds"] for line in lines], boxes)
                for line in lines:
                    self.assertEqual((line["action"], line["status"], line["text"], line["attempts"]),
                                     ("manual", "manual", None, []))
                self.assertFalse((self.root / "frames").exists())
