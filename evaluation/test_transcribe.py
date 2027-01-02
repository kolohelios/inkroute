"""Packaged transcribe acceptance for Linux/macOS; set INKROUTE_DRAFT_BIN."""
from base64 import b64encode
from hashlib import sha256
import html
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw

from adapters.cloud import protocol
from evaluation.mixed_fixtures import fixtures

TEXT = '<script src="https://ocr.invalid/payload.js"></script>&'
FILES = {"transcription.txt", "extraction.json", "review.html"}
ROLES = set("band node body label value row writing text mask".split())
STATUSES = set("candidate disagreement unread failed limit withheld unexamined no_mark".split())
WORKER = """
import json, struct, sys
assert sys.argv[1:] == ['--inkroute-worker-v1']
frame = sys.stdin.buffer.read()
magic, width, height = struct.unpack('>4sII', frame[:12])
pixels = frame[12:]
assert magic == b'INK1' and width > 0 and height > 0 and len(pixels) == width * height
if MODE == 'mutate' and min(pixels) <= 180:
    from pathlib import Path
    with Path(__file__).with_name('vision').open('a') as launcher:
        launcher.write('# changed')
if MODE in ('weak', 'mutate') and min(pixels) > 180:
    TEXT = ''
elif MODE == 'empty':
    TEXT = ''
elif MODE == 'standard' and 17 in pixels:
    sys.exit(1)
print(json.dumps({'version': 1, 'text': TEXT}))
"""


class TranscribeTests(unittest.TestCase):
    def setUp(self):
        self.binary = os.environ.get("INKROUTE_DRAFT_BIN", "")
        if not self.binary and not (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")):
            self.skipTest("set INKROUTE_DRAFT_BIN to the packaged executable")
        self.assertTrue(os.path.isabs(self.binary) and os.path.isfile(self.binary)
                        and os.access(self.binary, os.X_OK), "expected an absolute executable")
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.png = self.root / "document.png"
        self.bundle = self.root / "document.inkroute"
        stub = self.root / "vision.py"
        self.reader("standard")
        # Use an absolute interpreter even when its path contains spaces.
        self.worker = self.root / "vision"
        python, script = (shlex.quote(str(p)) for p in (Path(sys.executable).absolute(), stub))
        self.worker.write_text(f'#!/bin/sh\nexec {python} -IB {script} "$@"\n', encoding="utf-8")
        self.worker.chmod(0o700)

    def invoke(self, **config):
        return subprocess.run(
            [self.binary, "transcribe", self.png.name], cwd=self.root,
            env={"INKROUTE_VISION": str(self.worker), **config}, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=30, umask=0,
        )

    def transcribe(self, image):
        image.save(self.png)
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({p.name for p in self.bundle.iterdir()}, FILES)
        self.assertEqual(stat.S_IMODE(self.bundle.stat().st_mode), 0o700)
        for name in FILES:
            self.assertEqual(stat.S_IMODE((self.bundle / name).stat().st_mode), 0o600)
        report = json.loads(self.read("extraction.json"))
        self.assertEqual((report["width"], report["height"]), image.size)
        self.assertIs(report["review_required"], True)
        self.assertIs(report["cloud_allowed"], False)
        self.assertEqual(report["source_png_sha256"], sha256(self.png.read_bytes()).hexdigest())
        self.assertEqual(report["policy"], "local-page-v10")
        self.assertIsNone(report["recovery"]["historical"])
        self.assertIsNone(report["recovery"]["handwriting"])
        recovery = report["recovery"]
        self.assertLessEqual(recovery["attempts"], recovery["attempt_limit"])
        self.assertLessEqual(recovery["attempt_limit"], 24)
        self.assertEqual(recovery["attempts"], sum(
            len(i.get("recovery", {}).get("attempts", [])) for i in report["items"]))
        batches = report["budget"]["batch_attempts"]
        self.assertTrue(1 <= len(batches) <= 3)
        self.assertTrue(all(0 < n <= 32 for n in batches))
        self.assertEqual(sum(len(i["attempts"]) for i in report["items"]), sum(batches))
        self.assertLessEqual(sum(batches) + recovery["attempts"], 96)
        self.assertIs(type(report["truncated"]), bool)
        self.assertIsInstance(report["layout"], str)
        items = report["items"]
        ids = set(range(1, len(items) + 1))
        self.assertEqual([item["id"] for item in items], sorted(ids))
        for item in items:
            self.assertIs(type(item["id"]), int)
            self.assertIn(item["role"], ROLES)
            self.assertIn(item["status"], STATUSES)
            self.assertIs(type(item["source"]), int)
            x, y, w, h = item["bounds"]
            self.assertTrue(all(type(n) is int for n in item["bounds"]))
            self.assertTrue(0 <= x < x + w <= image.width and 0 <= y < y + h <= image.height)
            self.assertIsInstance(item["context_ids"], list)
            self.assertTrue(ids.issuperset(item["context_ids"]))
            self.assertIsInstance(item["attempts"], list)
            for attempt in item["attempts"]:
                self.assertIsInstance(attempt["engine"], str)
                self.assertIsInstance(attempt["status"], str)
                self.assertIsInstance(attempt["text"], (str, type(None)))
                self.assertIsInstance(attempt["alternatives"], (dict, type(None)))
        self.assertIsInstance(report["links"], list)
        return report

    def read(self, name):
        return (self.bundle / name).read_text(encoding="utf-8")

    def test_workshop_layout_and_offline_review(self):
        name, image = next(fixtures())
        self.assertEqual(name, "workshop_mixed")
        report = self.transcribe(image)
        roles = {item["id"]: item["role"] for item in report["items"]}
        self.assertTrue({"band", "label", "node"}.issubset(roles.values()))
        self.assertEqual(len(report["links"]), 4)
        mask, = [i for i in report["items"] if i["role"] == "mask"]
        self.assertEqual((mask["status"], mask["attempts"]), ("withheld", []))
        self.assertIn("suspected obscuration", self.read("transcription.txt"))
        self.assertTrue(all(i["context_ids"] for i in report["items"] if i["role"] == "value"))
        for link in report["links"]:
            self.assertEqual((roles[link["upper"]], roles[link["lower"]]), ("node", "node"))
            self.assertIsInstance(link["continuation"], str)
            self.assertGreaterEqual(len(link["path"]), 2)
            for x, y in link["path"]:
                self.assertTrue(0 <= x <= image.width and 0 <= y <= image.height)
        self.assertIn(TEXT, self.read("transcription.txt"))
        review = self.read("review.html")
        self.assertIn(html.escape(TEXT), review)
        self.assertNotIn("<script", review.lower())
        self.assertIn("default-src 'none'", review)
        style = review.split("<style>", 1)[1].split("</style>", 1)[0]
        digest = b64encode(sha256(style.encode()).digest()).decode("ascii")
        self.assertIn(f"style-src 'sha256-{digest}';", review)
        self.assertRegex(review, r'<rect class="box [^"]+" fill="none"')
        self.assertIn("data:image/png;base64,", review)

    def test_failed_band_does_not_discard_successful_siblings(self):
        page = Image.new("L", (260, 340), 255)
        draw = ImageDraw.Draw(page)
        for y, shade in ((40, 45), (154, 17), (270, 45)):
            for x in range(35, 200, 15):
                draw.rectangle((x, y, x + 5, y + 9), fill=shade)
        bands = [i for i in self.transcribe(page)["items"] if i["role"] == "band"]
        self.assertEqual([i["status"] for i in bands], ["candidate", "failed", "candidate"])
        for band in (bands[0], bands[2]):
            self.assertIn(TEXT, [a["text"] for a in band["attempts"]])
        self.assertTrue(bands[1]["attempts"])
        self.assertTrue(all("recovery" not in b for b in bands))
        transcript = self.read("transcription.txt")
        self.assertRegex(transcript, r"\[omitted: [^\]\n]+\]")
        self.assertGreaterEqual(transcript.count(TEXT), 2)

    def reader(self, mode):
        (self.root / "vision.py").write_text(
            f"TEXT = {TEXT!r}\nMODE = {mode!r}\n{WORKER}", encoding="utf-8")

    def test_recovery_preserves_original_and_binds_a_different_frame(self):
        self.reader("weak")
        page = Image.new("L", (480, 150), 255)
        ImageDraw.Draw(page).text((28, 70), "River Road 1846", fill=219)
        report = self.transcribe(page)
        band = report["items"][0]
        self.assertEqual((band["role"], band["status"]), ("band", "unread"))
        primary, = band["attempts"]
        self.assertIsNone(primary["text"])
        evidence = band["recovery"]
        self.assertEqual(evidence["status"], "candidate")
        reading, = evidence["attempts"]
        self.assertEqual(reading["text"], TEXT)
        self.assertNotEqual(primary["frame_sha256"], reading["frame_sha256"])
        x, y, w, h = reading["bounds"]
        self.assertTrue(x > 0 and y > 0 and x + w < page.width and y + h < page.height)
        self.assertEqual((reading["width"], reading["height"]), (2 * w + 24, 2 * h + 24))
        self.assertIn("[omitted: band", self.read("transcription.txt"))
        review = self.read("review.html")
        self.assertIn('href="#recovery-1"', review)
        self.assertIn('<use href="#source-pixels"', review)
        self.assertIn(f'viewBox="{x} {y} {w} {h}"', review)
        self.assertIn(html.escape(TEXT), review)
        self.assertNotIn("<script", review.lower())

    def test_changed_launcher_during_recovery_withholds_entire_bundle(self):
        self.reader("mutate")
        page = Image.new("L", (480, 150), 255)
        ImageDraw.Draw(page).text((28, 70), "River Road 1846", fill=219)
        page.save(self.png)
        result = self.invoke()
        self.assertTrue(self.worker.read_text().endswith("# changed"))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.bundle.exists())

    def test_blank_has_no_recovery_dispatch(self):
        self.reader("weak")
        report = self.transcribe(Image.new("L", (200, 100), 255))
        self.assertEqual(report["recovery"]["attempts"], 0)
        self.assertEqual(report["items"][0]["recovery"]["status"], "skipped")

    def test_recovery_never_reads_across_a_mask(self):
        self.reader("empty")
        _, page = next(fixtures())
        report = self.transcribe(page)
        mask, = [i for i in report["items"] if i["role"] == "mask"]
        self.assertNotIn("recovery", mask)
        x, y, w, h = mask["bounds"]
        skipped = 0
        for item in report["items"]:
            if "recovery" not in item:
                continue
            a, b, c, d = item["bounds"]
            if x < a + c and a < x + w and y < b + d and b < y + h:
                self.assertEqual(item["recovery"]["reason"], "protected_context")
                self.assertEqual(item["recovery"]["attempts"], [])
                skipped += 1
        self.assertGreater(skipped, 0)

    def test_large_grid_preserves_row_proposals_and_band_attempts(self):
        rows = 38
        top, pitch = 110, 30
        bottom = top + rows * pitch
        page = Image.new("L", (320, bottom + 35), 255)
        draw = ImageDraw.Draw(page)
        draw.text((35, 30), "Synthetic register", fill=45)
        for y in range(top, bottom + 1, pitch):
            draw.line((12, y, 305, y), fill=95)
        for x in (12, 66, 134, 305):
            draw.line((x, top, x, bottom), fill=95)
        items = self.transcribe(page)["items"]
        bands = [i for i in items if i["role"] == "band"]
        windows = [i for i in items if i["role"] == "row"]
        self.assertEqual(len(windows), rows)
        self.assertTrue(all(b["attempts"] for b in bands))
        self.assertLessEqual(len(bands), 24)
        self.assertTrue(all(len(i["attempts"]) == 1 for i in windows))
        self.assertTrue(all(i["status"] != "limit" for i in items))
        cursor = 0
        for band in bands:
            x, y, w, h = band["bounds"]
            self.assertEqual((x, y, w), (0, cursor, page.width))
            self.assertLessEqual(h, pitch * 2)
            cursor += h
        self.assertEqual(cursor, page.height)
        for row in windows:
            _, top, _, h = row["bounds"]
            self.assertEqual(row["context_ids"], [
                b["id"] for b in bands if b["bounds"][1] < top + h
                and b["bounds"][1] + b["bounds"][3] > top])

    def test_recovery_prioritizes_localized_rows_and_stops_at_24(self):
        self.reader("empty")
        page = Image.new("L", (320, 970), 255)
        draw = ImageDraw.Draw(page)
        for y in range(35, 936, 30):
            draw.line((12, y, 305, y), fill=95)
            if y > 35:
                draw.text((145, y - 17), "Workshop", fill=45)
        for x in (12, 66, 134, 305):
            draw.line((x, 35, x, 935), fill=95)
        report = self.transcribe(page)
        self.assertEqual(report["recovery"]["attempts"], 24)
        rows = [i for i in report["items"] if i["role"] == "row"]
        self.assertEqual(len(rows), 30)
        for row in rows[:24]:
            self.assertEqual(row["recovery"]["status"], "unread")
            self.assertEqual(len(row["recovery"]["attempts"]), 1)
        for item in rows[24:] + [i for i in report["items"] if i["role"] == "band"]:
            self.assertEqual(item["recovery"]["reason"], "attempt_budget")

    def test_three_batches_keep_excess_windows_visible(self):
        self.reader("empty")
        page = Image.new("L", (320, 2770), 255)
        draw = ImageDraw.Draw(page)
        for y in range(35, 2736, 30):
            draw.line((12, y, 305, y), fill=95)
        for x in (12, 66, 134, 305):
            draw.line((x, 35, x, 2735), fill=95)
        report = self.transcribe(page)
        self.assertEqual(report["budget"]["batch_attempts"], [32, 32, 32])
        self.assertTrue(report["truncated"])
        items = report["items"]
        self.assertEqual(report["recovery"]["attempt_limit"], 0)
        self.assertTrue(all(i["recovery"]["reason"] == "attempt_budget" for i in items[:96]))
        self.assertTrue(all("recovery" not in i for i in items[96:]))
        self.assertGreater(len(items), 96)
        for item in items[96:]:
            self.assertEqual(item["status"], "limit")
            self.assertEqual(item["limit_reason"], "attempts")
            self.assertEqual(item["attempts"], [])
        self.assertIn("no remaining batch space", self.read("review.html"))

    @staticmethod
    def tinted_sheet():
        page = Image.new("RGB", (600, 800), (150, 150, 150))
        draw = ImageDraw.Draw(page)
        draw.rectangle((26, 20, 573, 779), fill=(230, 212, 178))
        for y in range(120, 720, 50):
            for x in range(85, 475, 15):
                draw.rectangle((x, y, x + 4, y + 5), fill=(38, 29, 20))
        return page

    def test_tinted_sheet_preserves_bands_and_adds_writing_windows(self):
        page = self.tinted_sheet()
        report = self.transcribe(page)
        windows = [i for i in report["items"] if i["role"] == "writing"]
        self.assertEqual(len(windows), 12)
        paper = report["paper_lines"]
        node = paper["node_item_id"]
        self.assertEqual(report["items"][node - 1]["role"], "node")
        for index, item in enumerate(windows):
            self.assertEqual(item["source"], index + 1)
            self.assertEqual(item["context_ids"], [node])
            self.assertEqual(paper["lines"][index]["item_id"], item["id"])
            x, y, w, h = item["bounds"]
            self.assertTrue(x <= 85 < 460 < x + w)
            self.assertTrue(y <= 120 + index * 50 < y + h)
            self.assertEqual(item["attempts"][0]["text"], TEXT)
        bands = [i for i in report["items"] if i["role"] == "band"]
        self.assertEqual(self.read("transcription.txt").count(TEXT), len(bands))
        self.assertIn("Possible writing line", self.read("review.html"))

    @staticmethod
    def broken_strokes(ruled):
        page = Image.new("RGB", (600, 800), (228, 222, 218))
        draw = ImageDraw.Draw(page)
        for y in range(100, 710, 48):
            for x in range(80, 500, 16):
                draw.rectangle((x, y, x + 12, y + 5), fill=(50, 35, 25))
                draw.line((x, y - 9, x, y + 4), fill=(50, 35, 25), width=2)
            if ruled:
                draw.line((60, y + 12, 520, y + 12), fill=(120, 120, 120), width=2)
        return page

    def test_broken_strokes_reconsider_label_only_form_without_erasing_fields(self):
        report = self.transcribe(self.broken_strokes(False))
        paper = report["paper_lines"]
        self.assertEqual(paper["policy"], "manuscript-column-v1")
        self.assertIsNone(paper["node_item_id"])
        items = report["items"]
        labels = [i for i in items if i["role"] == "label"]
        self.assertEqual(len(labels), len(report["forms"]["fields"]))
        self.assertGreaterEqual(len(labels), 4)
        self.assertEqual(len(paper["lines"]), 13)
        for n, line in enumerate(paper["lines"]):
            item = items[line["item_id"] - 1]
            self.assertEqual((item["role"], item["source"]), ("writing", n + 1))
            self.assertGreater(item["id"], labels[-1]["id"])
            self.assertEqual(item["attempts"][0]["text"], TEXT)
            x, y, w, h = item["bounds"]
            self.assertTrue(x <= 80 < 490 < x + w)
            self.assertTrue(y <= 100 + n * 48 < y + h)
            self.assertIn("band", {items[i - 1]["role"] for i in item["context_ids"]})
        self.assertEqual(self.read("transcription.txt").count(TEXT),
                         sum(i["role"] == "band" for i in items))

    def test_opposing_margin_rules_leave_an_unruled_manuscript_interior(self):
        page = self.broken_strokes(False)
        draw = ImageDraw.Draw(page)
        for y in (53, 70, 735, 748):
            draw.rectangle((50, y, 550, y + 1), fill=(120,) * 3)
        report = self.transcribe(page)
        self.assertGreaterEqual(len(report["forms"]["fields"]), 4)
        paper = report["paper_lines"]
        self.assertEqual(paper["interior"], {"policy": "opposing-margins-v1",
                                             "bounds": [15, 72, 570, 663]})
        self.assertEqual(len(paper["lines"]), 13)
        for line in paper["lines"]:
            item = report["items"][line["item_id"] - 1]
            x, y, w, h = item["bounds"]
            self.assertTrue(72 <= y < y + h <= 735)
            self.assertTrue(15 <= x < x + w <= 585)
            self.assertEqual(item["attempts"][0]["text"], TEXT)
        self.assertEqual(self.read("transcription.txt").count(TEXT),
                         sum(i["role"] == "band" for i in report["items"]))

    def test_interior_rule_keeps_marginal_exception_from_overriding_a_form(self):
        page = self.broken_strokes(False)
        draw = ImageDraw.Draw(page)
        for y in (53, 350, 748):
            draw.line((50, y, 550, y), fill=(120,) * 3)
        report = self.transcribe(page)
        self.assertGreaterEqual(len(report["forms"]["fields"]), 4)
        self.assertNotIn("paper_lines", report)

    def test_continuous_rules_keep_the_same_strokes_out_of_manuscript_recovery(self):
        report = self.transcribe(self.broken_strokes(True))
        self.assertGreaterEqual(len(report["forms"]["fields"]), 4)
        self.assertNotIn("paper_lines", report)
        self.assertFalse(any(i["role"] == "writing" for i in report["items"]))

    def test_dashed_rules_also_block_manuscript_recovery(self):
        page = self.broken_strokes(False)
        draw = ImageDraw.Draw(page)
        for y in range(100, 710, 48):
            for x in range(60, 520, 16):
                draw.line((x, y + 12, x + 10, y + 12), fill=(120, 120, 120), width=2)
        report = self.transcribe(page)
        self.assertGreaterEqual(len(report["forms"]["fields"]), 4)
        self.assertNotIn("paper_lines", report)

    def faint_fragments(self, *, uniform_width=False, repeated_prefix=False):
        page = Image.new("RGB", (700, 1540), (226,) * 3)
        draw = ImageDraw.Draw(page)
        for n, y in enumerate(range(70, 1510, 40)):
            end = 600 if uniform_width else 600 - 30 * (n % 5)
            for x in range(90, end, 15):
                shade = 65 if x < 135 else 181 + (0 if repeated_prefix and x < 300 else n % 5)
                draw.rectangle((x, y, x + 5, y + 5), fill=(shade,) * 3)
        report = self.transcribe(page)
        fragments = [i for i in report["items"] if i["role"] == "text"]
        self.assertEqual(len(fragments), 36)
        return report

    def test_faint_columns_need_varied_line_lengths(self):
        self.assertNotIn("paper_lines", self.faint_fragments(uniform_width=True))

    def test_repeated_faint_prompt_with_different_endings_is_not_a_column(self):
        self.assertNotIn("paper_lines", self.faint_fragments(repeated_prefix=True))

    def test_faint_strokes_extend_short_fragments(self):
        report = self.faint_fragments()
        paper = report["paper_lines"]
        self.assertEqual(paper["contrast"], "faint-strokes-v1")
        self.assertEqual(paper["policy"], "manuscript-fragments-v1")
        self.assertEqual(len(paper["lines"]), 36)
        for line in paper["lines"]:
            item = report["items"][line["item_id"] - 1]
            self.assertGreater(item["bounds"][2], 365)
            self.assertEqual(item["attempts"][0]["text"], TEXT)

    def test_mixed_short_fragments_recover_the_faint_extent(self):
        page = Image.new("RGB", (700, 1540), (226,) * 3)
        draw = ImageDraw.Draw(page)
        for y in range(70, 1510, 40):
            for x in range(90, 600, 15):
                draw.rectangle((x, y, x + 5, y + 5), fill=(65 if x < 180 else 152,) * 3)
        report = self.transcribe(page)
        self.assertEqual(report["paper_lines"]["policy"], "manuscript-fragments-v1")
        self.assertNotIn("contrast", report["paper_lines"])
        self.assertFalse(report["forms"]["fields"])
        fragments = [i for i in report["items"] if i["role"] == "text"]
        windows = [i for i in report["items"] if i["role"] == "writing"]
        self.assertEqual((len(fragments), len(windows)), (36, 36))
        for fragment, window in zip(fragments, windows):
            self.assertLess(fragment["bounds"][2], 100)
            self.assertGreater(window["bounds"][2], 490)
            self.assertEqual(window["attempts"][0]["text"], TEXT)

    def test_repeated_broad_frames_preserve_neutral_interiors(self):
        page = Image.new("RGB", (640, 420), "white")
        draw = ImageDraw.Draw(page)
        for x, y in [(32, 40), (340, 80), (168, 260)]:
            draw.rounded_rectangle((x, y, x + 230, y + 100), radius=22,
                                   outline=(198, 78, 140), width=14)
            draw.text((x + 60, y + 45), "Workshop", fill="black")
        report = self.transcribe(page)
        self.assertEqual(report["links"], [])
        self.assertTrue(report["diagram"]["unresolved"])
        items = report["items"]
        self.assertFalse(any(i["role"] == "body" for i in items))
        nodes = [i for i in items if i["role"] == "node"]
        self.assertEqual(len(nodes), 3)
        self.assertTrue(all(i["attempts"] for i in nodes))

    def test_refuses_to_replace_bundle_or_clobber_existing_file(self):
        page = Image.new("L", (260, 100), 255)
        ImageDraw.Draw(page).text((35, 30), "Synthetic document", fill=45)
        self.transcribe(page)
        original = {p.name: p.read_bytes() for p in self.bundle.iterdir()}
        entries = set(self.root.iterdir())
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in self.bundle.iterdir()}, original)
        for p in self.bundle.iterdir():
            p.unlink()
        self.bundle.rmdir()
        self.bundle.write_bytes(b"keep existing file")
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertEqual(self.bundle.read_bytes(), b"keep existing file")
        self.assertEqual(set(self.root.iterdir()), entries)

    def test_handwriting_requires_a_verified_installation_before_dispatch(self):
        Image.new("L", (200, 120), 255).save(self.png)
        for config in ({"INKROUTE_APS": str(self.root)},
                       {"INKROUTE_APS_PIN": "a" * 64},
                       {"INKROUTE_APS": str(self.root), "INKROUTE_APS_PIN": "a" * 64},
                       {"INKROUTE_TROCR": str(self.root)},
                       {"INKROUTE_TROCR_PIN": "a" * 64},
                       {"INKROUTE_TROCR": str(self.root), "INKROUTE_TROCR_PIN": "a" * 64}):
            with self.subTest(keys=list(config)):
                result = self.invoke(**config)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.bundle.exists())

    def test_unverified_optional_reader_withholds_even_earlier_bands(self):
        _, page = next(fixtures())
        page.save(self.png)
        for config in ({"INKROUTE_REVCITY": str(self.worker)},
                       {"INKROUTE_REVCITY": str(self.worker), "INKROUTE_REVCITY_PIN": "a" * 64}):
            with self.subTest(config=config):
                self.assertNotEqual(self.invoke(**config).returncode, 0)
                self.assertFalse(self.bundle.exists())

    def cloud_probe(self, page, mode="simulation", *, bad_source=False, bad_pin=False,
                    reading="Another <script> reading"):
        page.save(self.png)
        broker = self.root / "broker"
        marker = self.root / "dispatch"
        expected = sha256(page.convert("RGB").tobytes()).hexdigest()
        script = f"""import hashlib, json, os, sys
from pathlib import Path
with Path({str(marker)!r}).open('a') as log:
    log.write('1')
assert sys.argv[1:] == ['--inkroute-cloud-page-v1'] and os.getcwd() == '/'
assert 'INKROUTE_VISION' not in os.environ and 'OPENROUTER_API_KEY' not in os.environ
data = sys.stdin.buffer.read()
header, rgb = data.split(b'\\n', 1)
r = json.loads(header)
assert sorted(r) == ['height','max_cost_nanousd','max_tokens','model','prompt','provider','rgb_sha256','version','width']
assert [r['version'],r['width'],r['height']] == [1,{page.width},{page.height}]
assert r['rgb_sha256'] == hashlib.sha256(rgb).hexdigest() == {expected!r}
assert r['model'] == 'qwen/qwen4-max' and r['provider'] == 'alibaba/us-east-1'
assert r['max_cost_nanousd'] == 100000000 and r['max_tokens'] == 4096
assert r['prompt'] == {protocol.PROMPT!r}
assert 'document.png' not in r['prompt'] and 'ocr.invalid' not in r['prompt']
mode = {mode!r}
if mode == 'mutate':
    with Path({str(broker)!r}).open('a') as f:
        f.write('# drift')
if mode == 'broken':
    print('not JSON')
    sys.exit(0)
print(json.dumps(dict(version=1,model=r['model'],provider=r['provider'],
    request_sha256=hashlib.sha256(data).hexdigest(),mode=mode,cost_nanousd=0,
    text='' if mode=='declined' else {reading!r})))
"""
        python = shlex.quote(str(Path(sys.executable).absolute()))
        broker.write_text(f"#!/bin/sh\nexec {python} -IB -c {shlex.quote(script)} \"$@\"\n")
        broker.chmod(0o700)
        pin = "0" * 64 if bad_pin else sha256(broker.read_bytes()).hexdigest()
        source = "0" * 64 if bad_source else sha256(self.png.read_bytes()).hexdigest()
        return subprocess.run(
            [self.binary, "transcribe", "--cloud-qwen4-max", source, broker, pin, self.png.name],
            cwd=self.root, capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
            env={"INKROUTE_VISION": str(self.worker), "OPENROUTER_API_KEY": "synthetic"},
        )

    def test_cloud_comparison_is_explicit_and_keeps_local_evidence(self):
        page = Image.new("RGB", (480, 150), "white")
        ImageDraw.Draw(page).text((40, 40), "Blue road", fill=(0, 20, 90))
        local = self.transcribe(page)
        draft = self.read("transcription.txt")
        self.assertNotIn("cloud", local)
        self.assertNotEqual(self.cloud_probe(page).returncode, 0)
        self.assertFalse((self.root / "dispatch").exists())
        self.bundle.rename(self.root / "original")
        result = self.cloud_probe(page)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "dispatch").read_text(), "1")
        report = json.loads(self.read("extraction.json"))
        cloud = report.pop("cloud")
        self.assertIs(report["cloud_allowed"], True)
        report["cloud_allowed"] = False
        self.assertEqual(report, local)
        self.assertEqual(self.read("transcription.txt"), draft)
        self.assertEqual((cloud["status"], cloud["mode"], cloud["attempts"]),
                         ("candidate", "simulation", 1))
        self.assertEqual(cloud["text"], "Another <script> reading")
        self.assertIn("Another &lt;script&gt; reading", self.read("review.html"))
        self.assertIn("Simulation (not sent)", self.read("review.html"))

    def test_cloud_alignment_links_only_proposed_lines_to_a_source_band(self):
        page = Image.new("L", (480, 150), 255)
        local = "Another <unsafe> reading\nExtra local line"
        (self.root / "vision.py").write_text(f"TEXT={local!r}\nMODE='standard'\n{WORKER}")
        result = self.cloud_probe(page)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(self.read("extraction.json"))
        band, = [item for item in report["items"] if item["role"] == "band"]
        alignment = report["cloud"]["alignment"]
        self.assertEqual(alignment, dict(policy="band-lines-v2", status="ready", spelling="checked",
            bands=[dict(item_id=band["id"], lines=[
                dict(local_line=1, cloud_line=1, status="different"),
                dict(local_line=2, cloud_line=None, status="unplaced")])], unplaced_cloud_lines=[]))
        self.assertEqual(self.read("transcription.txt"), local + "\n")
        review = self.read("review.html")
        self.assertIn(f'href="#cloud-band-{band["id"]}"', review)
        self.assertIn(f'Locate band {band["id"]} on source', review)
        self.assertIn("&lt;<mark>script</mark>&gt;", review)
        self.assertNotIn("<unsafe>", review)
        self.assertEqual((self.root / "dispatch").read_text(), "1")

    def test_cloud_spelling_pairs_are_weaker_and_never_rewrite_the_draft(self):
        local = "Archive room\nHist0rical manuscrlpt collectlon\nNora Valc"
        cloud = "Archive room\nHistorical manuscript collection\nNora Vale"
        (self.root / "vision.py").write_text(f"TEXT={local!r}\nMODE='standard'\n{WORKER}")
        result = self.cloud_probe(Image.new("L", (480, 150), 255), reading=cloud)
        self.assertEqual(result.returncode, 0, result.stderr)
        info = json.loads(self.read("extraction.json"))["cloud"]
        self.assertEqual((info["text"], info["attempts"]), (cloud, 1))
        self.assertEqual(self.read("transcription.txt"), local + "\n")
        self.assertEqual(info["alignment"]["bands"][0]["lines"], [
            dict(local_line=1, cloud_line=1, status="same"),
            dict(local_line=2, cloud_line=2, status="different", basis="spelling"),
            dict(local_line=3, cloud_line=None, status="unplaced"),
        ])
        self.assertEqual(info["alignment"]["unplaced_cloud_lines"], [3])
        self.assertIn("Weaker spelling-based suggestions: 1", self.read("review.html"))
        self.assertEqual((self.root / "dispatch").read_text(), "1")

    def test_cloud_highlights_separate_edits_and_indexes_only_paired_number_changes(self):
        local = "Filed 1863 at River Road on 7 March\nNorth  gate 12\nPaid $18 in full\nOnly 98"
        cloud = "Filed 1868 at River Road on 9 March\nNorth gate 12\nPaid £18 in full\nOther 41"
        (self.root / "vision.py").write_text(f"TEXT={local!r}\nMODE='standard'\n{WORKER}")
        result = self.cloud_probe(Image.new("L", (480, 150), 255), reading=cloud)
        self.assertEqual(result.returncode, 0, result.stderr)
        review = self.read("review.html")
        self.assertIn("186<mark>3</mark> at River Road on <mark>7</mark> March", review)
        self.assertIn("186<mark>8</mark> at River Road on <mark>9</mark> March", review)
        self.assertIn('<mark class="spacing" title="Spacing difference"> </mark>', review)
        links = review.split("Check numbers in paired lines:")[1].split("</p>")[0]
        self.assertIn('href="#cloud-diff-1"', links)
        self.assertNotIn('href="#cloud-diff-2"', links)
        self.assertIn('href="#cloud-diff-3"', links)
        self.assertEqual(review.count("<strong>Check numbers</strong>"), 2)
        self.assertIn("Paid <mark>£</mark>18 in full", review)
        self.assertEqual(self.read("transcription.txt"), local + "\n")
        self.assertEqual(json.loads(self.read("extraction.json"))["cloud"]["text"], cloud)
        self.assertEqual((self.root / "dispatch").read_text(), "1")

    def test_cloud_review_surfaces_unplaced_lines_without_pairing_them(self):
        local = "Opening words\n\nLocal only\nClosing words\nLast"
        cloud = "First\nOpening words\nExtra <script> 1842\n\nClosing words"
        (self.root / "vision.py").write_text(f"TEXT={local!r}\nMODE='standard'\n{WORKER}")
        result = self.cloud_probe(Image.new("L", (480, 150), 255), reading=cloud)
        self.assertEqual(result.returncode, 0, result.stderr)
        info = json.loads(self.read("extraction.json"))["cloud"]
        self.assertEqual(self.read("transcription.txt"), local + "\n")
        self.assertEqual(info["text"], cloud)
        self.assertEqual(info["alignment"]["unplaced_cloud_lines"], [1, 3])
        review = self.read("review.html")
        self.assertNotIn("<script>", review)
        self.assertIn("Review unpaired passages (3)", review)
        first, middle, last = [section.split("</article>")[0] for section in
                               review.split('id="cloud-gap-')[1:]]
        self.assertIn("Before the first proposed pair", first)
        self.assertIn("No unplaced local lines here.", first)
        self.assertIn('href="#cloud-gap-2">Next passage', first)
        self.assertIn("Local only", middle)
        self.assertIn("Extra &lt;script&gt; 1842", middle)
        self.assertIn("These lines are not paired.", middle)
        self.assertIn('href="#cloud-gap-2">Passage 2', review)
        self.assertIn('href="#cloud-gap-2">Previous passage', last)
        self.assertIn("No unplaced cloud lines here.", last)
        self.assertIn("After the last proposed pair", last)
        self.assertEqual((self.root / "dispatch").read_text(), "1")

    def test_cloud_difference_links_an_existing_local_window(self):
        page = self.tinted_sheet()
        page.putpixel((86, 171), (0, 0, 0))
        local = "Autumn leaves covered the road"
        worker = WORKER.replace("if MODE == 'mutate'", "if 0 not in pixels: TEXT = 'Other'\nif MODE == 'mutate'")
        (self.root / "vision.py").write_text(f"TEXT={local!r}\nMODE='window'\n{worker}")
        result = self.cloud_probe(page, reading="Autumn leaves covered the street")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(self.read("extraction.json"))
        a = report["cloud"]["alignment"]
        self.assertEqual((a["source_policy"], a["source_status"]), ("local-window-v1", "checked"))
        link, = [line["source_item_id"] for band in a["bands"] for line in band["lines"]
                 if "source_item_id" in line]
        window = report["items"][link - 1]
        self.assertEqual((window["role"], window["attempts"][0]["text"]), ("writing", local))
        x, y, w, h = window["bounds"]
        self.assertTrue(x <= 86 < x + w and y <= 171 < y + h)
        review = self.read("review.html")
        self.assertIn(f'class="crop" viewBox="{x} {y} {w} {h}"', review)
        self.assertIn(f'href="#item-{link}">Local evidence: item {link}', review)
        self.assertEqual(review.count("data:image/png;base64,"), 1)
        self.assertEqual((self.root / "dispatch").read_text(), "1")

    def test_cloud_requires_both_pins_and_rechecks_launcher(self):
        page = Image.new("L", (300, 120), 255)
        for config in ({"bad_source": True}, {"bad_pin": True}):
            self.assertNotEqual(self.cloud_probe(page, **config).returncode, 0)
            self.assertFalse((self.root / "dispatch").exists())
        self.assertNotEqual(self.cloud_probe(page, "mutate").returncode, 0)
        self.assertEqual((self.root / "dispatch").read_text(), "1")
        self.assertFalse(self.bundle.exists())

    def test_cloud_screening_before_dispatch(self):
        page = Image.new("L", (300, 120), 255)
        for label, reason in [("", "no_readable_band"), ("Medical", "protected_context")]:
            (self.root / "vision.py").write_text(f"TEXT={label!r}\nMODE='standard'\n{WORKER}")
            result = self.cloud_probe(page)
            self.assertEqual(result.returncode, 0, result.stderr)
            info = json.loads(self.read("extraction.json"))["cloud"]
            self.assertEqual((info["reason"], info["attempts"]), (reason, 0))
            self.bundle.rename(self.root / reason)
        self.assertFalse((self.root / "dispatch").exists())

    def test_cloud_transport_failure_does_not_discard_draft_or_retry(self):
        page = Image.new("L", (300, 120), 255)
        for i, (mode, status) in enumerate([("broken", "unconfirmed"), ("declined", "failed")], 1):
            result = self.cloud_probe(page, mode)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.root / "dispatch").read_text(), "1" * i)
            info = json.loads(self.read("extraction.json"))["cloud"]
            self.assertEqual((info["status"], info["text"]), (status, None))
            self.assertNotIn("alignment", info)
            self.assertIn(TEXT, self.read("transcription.txt"))
            self.bundle.rename(self.root / status)

    def test_invalid_input_publishes_nothing(self):
        for data in (None, b"not a PNG"):
            with self.subTest(data=data):
                if data is not None:
                    self.png.write_bytes(data)
                entries = set(self.root.iterdir())
                self.assertNotEqual(self.invoke().returncode, 0)
                self.assertEqual(set(self.root.iterdir()), entries)
