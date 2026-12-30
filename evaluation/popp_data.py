"""Pinned POPP Generic training pilot. No archive extraction or automatic fetch."""

from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from PIL import Image


# Inclusive byte ranges from the version DOI, not the mutable concept DOI.
# ALTO/METS, two runs of train TIFFs (skip a held-out page), ZIP directory.
_URL = "https://zenodo.org/records/6581158/files/popp.zip?download=1"
_PARTS = (
    (835687577, 836116054, "7129f89ff71db90616a9cd90717f576abe4408a5ab1bdac9c9663feb80660e4c"),
    (836116055, 846209975, "d2b9318296d02335552c7a0cebbcf9b0a577a8f44fea784a7988dc56f2fe1bb9"),
    (848723854, 863490528, "6e1c63b8563574acdb21b211d37929ea277d93c3d7d8d88c63ad947ae5270314"),
    (1535070191, 1536197324, "52d0d1318f76fe264f82dad41393ee2eb2cbbf27f8592daf6662895f9f1bb4bd"),
)
_ROOT = "data/Generic/"
_SHORT_PAGE = "AD075DP_D2M8_223_0089_right_page"
_ALTO = "{http://www.loc.gov/standards/alto/ns-v3#}"


def cache_dir():
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    path = (base / "inkroute" / "popp-6581158-v1").resolve()
    if not base.is_absolute() or path.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("cache must be outside checkout")
    return path


def _part(directory, start, end, digest):
    path = directory / f"{start}-{end}"
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing range")
    with path.open("rb") as stream:
        data = stream.read(end - start + 2)
    if len(data) != end - start + 1 or sha256(data).hexdigest() != digest:
        raise ValueError("unverified range")
    return data


def fetch(directory):
    """Explicit download only. Never replace an existing cache."""
    if directory.exists():
        for part in _PARTS:
            _part(directory, *part)
        return
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent) as tmp:
        stage = Path(tmp) / "parts"
        stage.mkdir(mode=0o700)
        for start, end, digest in _PARTS:
            name = f"{start}-{end}"
            subprocess.run(["curl", "-q", "--fail", "--silent", "--show-error", "--max-time", "240",
                            "--max-filesize", str(end - start + 1), "--range", name,
                            "--output", str(stage / name), _URL], check=True)
            _part(stage, start, end, digest)
        stage.rename(directory)


def _selection(names):
    """First ten training pages in ZIP order, using only directory metadata."""
    train = {name.removeprefix(_ROOT + "lines/train/") for name in names
             if name.startswith(_ROOT + "lines/train/") and name.endswith(".tif")}
    held = {Path(name).name[:-7] for name in names if name.endswith(".tif") and
            name.startswith((_ROOT + "lines/valid/", _ROOT + "lines/test/"))}
    images = [Path(name).stem for name in names
              if name.startswith(_ROOT + "pages/images/") and name.endswith(".tif")]
    pages = [key for key in images if f"{key}_00.tif" in train][:10]
    expected = {f"{key}_{i:02}.tif" for key in pages for i in range(30)}
    if len(set(pages)) != 10 or held.intersection(pages) or not expected <= train:
        raise ValueError("invalid training partition")
    return pages


def _rows(xml, key, size):
    root = ET.fromstring(xml)
    page, = root.iter(_ALTO + "Page")
    # In this edition the declared dimensions are one below both TIFF dimensions.
    # Keep the full raster and published pixel coordinates without stretching.
    if (root.findtext(".//" + _ALTO + "MeasurementUnit") != "pixel"
            or root.findtext(".//" + _ALTO + "fileName") != key + ".tif"
            or tuple(int(page.attrib[k]) + 1 for k in ("WIDTH", "HEIGHT")) != size):
        raise ValueError("inconsistent ALTO page")
    boxes = [[int(line.attrib[k]) for k in ("HPOS", "VPOS", "WIDTH", "HEIGHT")]
             for line in page.iter(_ALTO + "TextLine")]
    if len(boxes) != (29 if key == _SHORT_PAGE else 30):
        raise ValueError("unexpected annotation count")
    previous = -1
    for x, y, w, h in boxes:
        if not (0 <= x < x + w <= size[0] and previous < y < y + h <= size[1]):
            raise ValueError("invalid row geometry")
        previous = y
    return boxes


def training_pages(directory):
    # Restore original archive offsets in a temporary sparse file. Verify every
    # range before parsing anything. Never execute bundled code or extract paths.
    with TemporaryFile(dir=directory.parent) as stream:
        for start, end, digest in _PARTS:
            stream.seek(start)
            stream.write(_part(directory, start, end, digest))
        with ZipFile(stream) as archive:
            for key in _selection(archive.namelist()):
                data = archive.read(_ROOT + f"pages/images/{key}.tif")
                with Image.open(BytesIO(data), formats=["TIFF"]) as image:
                    if (image.mode != "RGB" or image.n_frames != 1 or image.getexif().get(274, 1) != 1
                            or image.width * image.height > 4_194_304):
                        raise ValueError("invalid source raster")
                    gray = image.convert("L")
                xml = archive.read(_ROOT + f"pages/xml/{key}.alto.xml")
                yield key, gray, _rows(xml, key, gray.size)
