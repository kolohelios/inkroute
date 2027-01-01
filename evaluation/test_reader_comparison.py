"""Synthetic diagnostics; no historical material or inference required."""

from hashlib import sha256
import unittest

from PIL import Image, ImageOps

from evaluation.reader_comparison import compare, frames
from evaluation.test_bentham_priority import report


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.gray = Image.new("L", (120, 70), 205)
        self.page = report(3, {2: "Blue road hill", 3: "Other"})
        self.page.update(width=120, height=70)
        for item in self.page["items"]:
            item.update(sensitivity=[])
            digest = sha256(ImageOps.expand(Image.new("L", (100, 10), 205),
                                            12, fill=255).tobytes()).hexdigest()
            item["attempts"][0].update(engine="apple_vision", status="candidate", frame_sha256=digest)
            for a in item.get("recovery", {}).get("attempts", []):
                a.update(frame_sha256=digest, preparation="primary-padded-v1", bounds=item["bounds"])
        self.lines = [dict(coords=[(10, 40), (109, 49)], text="Blue road hill hill 1830",
                           names=[0], dates=[4])]

    def test_marginal_contribution_is_not_replacement(self):
        result = compare(self.page, self.lines, [(2, "Blue hill hill 1830 1830"), (3, None)])
        self.assertEqual((result["matched"], result["unmatched"], result["failed"]), (1, 1, 1))
        self.assertEqual((result["missing"], result["gained"], result["extra"]), (1, 1, 1))
        self.assertEqual(result["lost_if_replaced"], 1)
        self.assertEqual((result["names_gained"], result["numbers_gained"], result["dates_gained"]),
                         (0, 1, 1))

    def test_matching_precedes_limit_and_null_counts_as_deletions(self):
        result = compare(self.page, self.lines, [(2, None)], limit=1)
        self.assertEqual((result["failed"], result["edits"], result["empty"]), (1, 5, 0))
        self.page["items"][0]["bounds"][1] = 40
        self.page["items"][1]["bounds"][1] = 41
        result = compare(self.page, self.lines, [(2, "")], limit=1)
        self.assertEqual((result["unmatched"], result["empty"], result["words"]), (1, 1, 0))

    def test_reject_bad_results_or_positions(self):
        for readings in ([(2, "")], [(2, ""), (2, "")], [(3, ""), (2, "")], [(2, 42), (3, "")]):
            with self.assertRaises(ValueError):
                compare(self.page, self.lines, readings)
        self.lines[0]["names"] = [5]
        with self.assertRaises(ValueError):
            compare(self.page, self.lines, [(2, "")], limit=1)

    def test_context_center_and_white_overhang(self):
        (i, _, _), (j, original, context) = frames(self.gray, self.page)
        self.assertEqual((i, j), (2, 3))
        self.assertEqual(original.size, (124, 34))
        self.assertEqual(context.size, (124, 54))
        self.assertEqual(context.crop((12, 22, 112, 32)).tobytes(),
                         original.crop((12, 12, 112, 22)).tobytes())
        self.assertEqual([context.getpixel((15, y)) for y in (12, 31, 32)], [205, 205, 255])

    def test_wrong_source_modified_frame_and_protected_context(self):
        with self.assertRaises(ValueError):
            list(frames(self.gray.convert("RGB"), self.page))
        self.gray.putpixel((20, 40), 0)
        with self.assertRaisesRegex(ValueError, "pixels"):
            list(frames(self.gray, self.page))
        self.page["items"][0]["sensitivity"] = ["hint"]
        with self.assertRaisesRegex(ValueError, "protected"):
            list(frames(self.gray, self.page))
