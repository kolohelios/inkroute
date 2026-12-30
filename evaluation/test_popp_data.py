from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from evaluation import popp_data as popp


ROOT = "data/Generic/"
SIZE = (8, 32)
ROWS = [(0, y, 8, 3) for y in range(30)]
KEYS = [f"page{i}" for i in range(10, -1, -1)]


def names(keys):
    return ([ROOT + f"pages/images/{key}.tif" for key in keys]
            + [ROOT + f"lines/train/{key}_{i:02}.tif" for key in reversed(keys)
               for i in range(30)])


def alto(key, rows=ROWS, width=7, height=31, unit="pixel"):
    lines = "".join(f'<TextLine HPOS="{x}" VPOS="{y}" WIDTH="{w}" HEIGHT="{h}"/>'
                    for x, y, w, h in rows)
    return (f'<alto xmlns="http://www.loc.gov/standards/alto/ns-v3#">'
            f'<Description><MeasurementUnit>{unit}</MeasurementUnit>'
            f'<sourceImageInformation><fileName>{key}.tif</fileName>'
            f'</sourceImageInformation></Description><Layout>'
            f'<Page WIDTH="{width}" HEIGHT="{height}">{lines}</Page></Layout></alto>')


class PoppDataTests(unittest.TestCase):
    def test_fetch_checks_before_publish_and_reuses_verified_cache(self):
        with TemporaryDirectory() as tmp, patch.object(popp, "_PARTS", [(4, 6, sha256(b"abc").hexdigest())]):
            directory = Path(tmp) / "pilot"
            for payload in (b"bad", b"abc"):
                def download(argv, check):
                    self.assertTrue(check)
                    self.assertEqual(argv[argv.index("--range") + 1], "4-6")
                    Path(argv[argv.index("--output") + 1]).write_bytes(payload)
                with patch.object(popp.subprocess, "run", side_effect=download) as run:
                    if payload == b"bad":
                        with self.assertRaises(ValueError):
                            popp.fetch(directory)
                        self.assertFalse(directory.exists())
                    else:
                        popp.fetch(directory)
                        popp.fetch(directory)
                    run.assert_called_once()

    def test_range_rejects_missing_corrupt_and_wrong_length_inputs(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            part = (4, 6, sha256(b"abc").hexdigest())
            with self.assertRaisesRegex(ValueError, "missing range"):
                popp._part(directory, *part)
            for data in (b"axc", b"ab", b"abcd"):
                with self.subTest(data=data):
                    (directory / "4-6").write_bytes(data)
                    with self.assertRaisesRegex(ValueError, "unverified range"):
                        popp._part(directory, *part)

    def test_selection_uses_first_ten_training_pages_in_archive_order(self):
        members = [ROOT + "pages/images/held.tif", ROOT + "lines/valid/held_00.tif"]
        self.assertEqual(popp._selection(members + names(KEYS)), KEYS[:10])

    def test_selection_rejects_cross_contamination_and_missing_snippets(self):
        members = names(KEYS)
        snippet = f"{KEYS[0]}_29.tif"
        missing = ROOT + "lines/train/" + snippet
        for invalid in (members + [ROOT + "lines/valid/" + snippet],
                        members + [ROOT + "lines/test/" + snippet],
                        [name for name in members if name != missing]):
            with self.assertRaisesRegex(ValueError, "invalid training partition"):
                popp._selection(invalid)

    def test_alto_accepts_overlapping_rows_at_raster_edges(self):
        self.assertEqual(popp._rows(alto("page"), "page", SIZE), [list(row) for row in ROWS])

    def test_alto_rejects_bad_bounds_and_nonincreasing_positions(self):
        for last in ((-1, 29, 8, 3), (1, 29, 8, 3), (0, 29, 8, 4),
                     (0, 29, 0, 3), (0, 29, 8, 0), (0, 28, 8, 3)):
            with self.subTest(last=last), self.assertRaisesRegex(ValueError, "invalid row geometry"):
                popp._rows(alto("page", ROWS[:-1] + [last]), "page", SIZE)

    def test_alto_requires_published_dimensions_units_and_filename(self):
        for xml in (alto("page", width=8), alto("page", height=32),
                    alto("page", unit="mm10"), alto("other")):
            with self.assertRaisesRegex(ValueError, "inconsistent ALTO page"):
                popp._rows(xml, "page", SIZE)

    def test_only_short_page_requires_29_annotations(self):
        short = popp._SHORT_PAGE
        self.assertEqual(len(popp._rows(alto(short, ROWS[:-1]), short, SIZE)), 29)
        for key, rows in ((short, ROWS), ("page", ROWS[:-1])):
            with self.assertRaisesRegex(ValueError, "unexpected annotation count"):
                popp._rows(alto(key, rows), key, SIZE)

    def test_training_pages_reassembles_verified_ranges_and_preserves_raster_size(self):
        tiff = BytesIO()
        Image.new("RGB", SIZE, (73, 73, 73)).save(tiff, format="TIFF")
        prefix = b"unused prefix"
        buffer = BytesIO(prefix)
        buffer.seek(len(prefix))
        keys = KEYS[:9] + [popp._SHORT_PAGE]
        with ZipFile(buffer, "w") as archive:
            for name in names(keys):
                archive.writestr(name, tiff.getvalue() if "/images/" in name else b"")
            for key in keys:
                rows = ROWS[:-1] if key == popp._SHORT_PAGE else ROWS
                archive.writestr(ROOT + f"pages/xml/{key}.alto.xml", alto(key, rows))

        data = buffer.getvalue()
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            parts = []
            for start, stop in ((len(prefix), len(data) // 2), (len(data) // 2, len(data))):
                chunk = data[start:stop]
                path = directory / f"{start}-{stop - 1}"
                path.write_bytes(chunk)
                parts.append((start, stop - 1, sha256(chunk).hexdigest()))
            with patch.object(popp, "_PARTS", tuple(parts)):
                pages = list(popp.training_pages(directory))
                self.assertEqual([key for key, _, _ in pages], keys)
                for key, gray, rows in pages:
                    self.assertEqual((gray.mode, gray.size, gray.getpixel((7, 31))), ("L", SIZE, 73))
                    expected = ROWS[:-1] if key == popp._SHORT_PAGE else ROWS
                    self.assertEqual(rows, [list(row) for row in expected])
                path.unlink()
                with self.assertRaisesRegex(ValueError, "missing range"):
                    next(popp.training_pages(directory))
