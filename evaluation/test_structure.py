import contextlib
from copy import deepcopy
from io import BytesIO, StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from evaluation import structure


def report():
    return dict(version=1, width=32, height=40, review_required=True, truncated=False,
                regions=[dict(kind="text", bounds=[2, 16, 12, 8], style="cursive")])


class StructureTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (32, 40), "white")
        self.detector = Path("synthetic-detector")

    def test_invoke_sends_only_metadata_free_rgb_png(self):
        info = PngInfo()
        info.add_text("comment", "synthetic metadata")
        source = BytesIO()
        Image.new("L", self.image.size, 37).save(source, format="PNG", pnginfo=info)
        with Image.open(source) as image, patch.object(structure.subprocess, "run") as run:
            run.return_value.stdout = json.dumps(report()).encode()
            self.assertEqual(structure.invoke(self.detector, image), report())
        args, kwargs = run.call_args
        self.assertEqual(args, ([str(self.detector.resolve())],))
        self.assertEqual(kwargs["env"], {})
        self.assertGreater(kwargs["timeout"], 0)
        self.assertTrue(kwargs["check"])
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        with Image.open(BytesIO(kwargs["input"])) as png:
            self.assertEqual((png.format, png.mode, png.size), ("PNG", "RGB", self.image.size))
            self.assertEqual(png.info, {})
            self.assertEqual(png.getpixel((0, 0)), (37, 37, 37))

    def test_malformed_replies(self):
        mutations = [
            dict(version=True), dict(version=1.0), dict(width=31), dict(height=40.0),
            dict(review_required=1), dict(review_required=False), dict(truncated=0),
            dict(regions={}), dict(regions=report()["regions"] * 129), dict(extra=None),
        ]
        replies = [b"not json", b"\xff", b"[]", b"{}", b'{"version":1,"version":1}']
        replies.extend(json.dumps(report() | update).encode() for update in mutations)
        region_mutations = [
            dict(kind="photo"), dict(kind=[]), dict(kind="shape"), dict(style="italic"), dict(style=None),
            dict(bounds=[-1, 0, 2, 2]), dict(bounds=[0, 0, 0, 2]),
            dict(bounds=[31, 0, 2, 2]), dict(bounds=[0, 39, 2, 2]),
            dict(bounds=[0, 0, -2, 2]), dict(bounds=[0, 0, True, 2]),
            dict(bounds=[0, 0, 2.0, 2]), dict(bounds=[0, 0, 2]), dict(extra="x"),
        ]
        replies.extend(json.dumps(report() | {"regions": [report()["regions"][0] | update]}).encode()
                       for update in region_mutations)
        valid = json.dumps(report()).encode()
        replies.append(valid.replace(b'"kind": "text"', b'"kind": "text", "kind": "text"'))
        with patch.object(structure.subprocess, "run") as run:
            for payload in replies:
                with self.subTest(payload=payload[:120]):
                    run.return_value.stdout = payload
                    with self.assertRaises(ValueError):
                        structure.invoke(self.detector, self.image)

    def test_timeout_is_not_retried(self):
        with patch.object(structure.subprocess, "run", side_effect=subprocess.TimeoutExpired("detector", 10)) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                structure.invoke(self.detector, self.image)
            run.assert_called_once()

    def test_overlay_extends_source_and_marks_outline_badge_and_legend(self):
        original = report()
        self.image.putpixel((31, 39), (12, 34, 56))
        pixels = self.image.tobytes()
        annotated = structure.overlay(self.image, original)
        self.assertEqual(annotated.mode, "RGB")
        self.assertGreaterEqual(annotated.width, self.image.width)
        self.assertGreater(annotated.height, self.image.height)
        self.assertEqual(annotated.getpixel((31, 39)), (12, 34, 56))
        self.assertEqual(annotated.getpixel((13, 23)), (34, 112, 77))
        self.assertEqual(annotated.getpixel((2, 2)), (34, 112, 77))
        self.assertEqual(annotated.getpixel((6, 62)), (174, 54, 41))
        self.assertEqual(self.image.tobytes(), pixels)
        self.assertEqual(original, report())

    def test_badge_avoids_neighboring_region_when_space_permits(self):
        image = Image.new("RGB", (200, 100), "white")
        regions = [dict(kind="shape", bounds=[5, 30, 65, 45], style="unknown"),
                   dict(kind="text", bounds=[71, 35, 25, 20], style="print")]
        annotated = structure.overlay(image, dict(report(), width=200, height=100, regions=regions))
        self.assertEqual(annotated.getpixel((65, 42)), (255, 255, 255))

    def test_tiny_overlay_and_max_regions(self):
        image = Image.new("RGB", (1, 1))
        region = dict(kind="shape", bounds=[0, 0, 1, 1], style="unknown")
        data = dict(version=1, width=1, height=1, review_required=True, truncated=True,
                    regions=[deepcopy(region) for _ in range(128)])
        annotated = structure.overlay(image, data)
        self.assertGreater(annotated.height, 14)
        self.assertEqual(annotated.getpixel((6, 36)), (174, 54, 41))

    def test_demo_creates_only_overlays_and_refuses_existing_directory(self):
        fixture_module = ModuleType("evaluation.structure_fixtures")
        fixture_module.fixtures = lambda: iter([("sample", self.image)])
        with TemporaryDirectory() as directory, patch.dict(sys.modules, {fixture_module.__name__: fixture_module}):
            output = Path(directory) / "new"
            args = ["--detector", str(self.detector), "--output", str(output)]
            counts = StringIO()
            with patch.object(structure, "invoke", return_value=report()) as invoke, contextlib.redirect_stdout(counts):
                structure.main(args)
                with contextlib.redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                    structure.main(args)
                self.assertEqual(error.exception.code, 1)
                invoke.assert_called_once_with(self.detector, self.image)
            self.assertEqual(counts.getvalue().strip(),
                             "images=1 regions=1 truncated=0 shape=0 ruled=0 texture=0 text=1")
            self.assertEqual([file.name for file in output.iterdir()], ["sample.png"])
            with Image.open(output / "sample.png") as png:
                self.assertEqual(png.format, "PNG")
                self.assertGreater(png.height, self.image.height)


if __name__ == "__main__":
    unittest.main()
