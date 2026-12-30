"""Run with INKROUTE_DRAFT_BIN set: python -B -m unittest evaluation.test_png_cli."""

from hashlib import sha256
import json
import unittest
import zlib

from evaluation import test_draft_cli as packaged
from evaluation.png_reference import decode_png
from evaluation.test_png_reference import SIGNATURE, chunk, header, image_data, png


def _paeth(left, up, upper_left):
    prediction = left + up - upper_left
    # min preserves the PNG tie order: left, up, upper left.
    return min((left, up, upper_left), key=lambda value: abs(prediction - value))


def _filtered_rows(rows, channels, filters):
    """Encode explicit filter bytes rather than letting a PNG writer choose them."""
    previous = bytes(len(rows[0]))
    raw = bytearray()
    for row, method in zip(rows, filters, strict=True):
        raw.append(method)
        for i, value in enumerate(row):
            left = row[i - channels] if i >= channels else 0
            up = previous[i]
            upper_left = previous[i - channels] if i >= channels else 0
            predictor = (0, left, up, (left + up) // 2, _paeth(left, up, upper_left))[method]
            raw.append((value - predictor) & 255)
        previous = row
    return bytes(raw)


def _bad_crc(encoded_chunk):
    return encoded_chunk[:-1] + bytes([encoded_chunk[-1] ^ 1])


class PngCLITests(unittest.TestCase):
    setUp = packaged.DraftCLITests.setUp
    invoke = packaged.DraftCLITests.invoke

    def _assert_matches_reference(self, page):
        width, height, pixels = decode_png(page)
        result = self.invoke(*packaged.DRAFT, data=page)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        report = json.loads(result.stdout)
        self.assertEqual((report["width"], report["height"], report["page_sha256"]),
                         (width, height, sha256(pixels).hexdigest()))

    def test_all_scanline_filters_in_grayscale_and_rgb(self):
        width = 19
        filters = (4, 0, 1, 2, 3, 4)
        # Include primaries, neutral endpoints, and RGB values around Pillow's
        # luma rounding boundary, including opposite sides of nominal .5 ties.
        colors = bytes((255, 0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255,
                        1, 122, 0, 1, 123, 0, 1, 124, 0, 122, 0, 123))
        for color, channels in ((0, 1), (2, 3)):
            with self.subTest(color=color):
                rows = [bytes((i * 61 + y * 89 + i * y * 17) & 255
                              for i in range(width * channels)) for y in range(len(filters))]
                if color == 2:
                    rows[-1] = colors + rows[-1][len(colors):]
                raw = _filtered_rows(rows, channels, filters)
                self._assert_matches_reference(
                    png(header(width, len(rows), color=color), image_data(raw)))

    def test_split_stream_with_empty_idats(self):
        ihdr = header(3, 2)
        encoded = zlib.compress(b"\x00\x0a\x14\x1e\x02\x1e\x1e\x1e")
        # Split both the zlib header and checksum; empty IDATs neither end
        # nor restart the stream. Empty IDATs after zlib EOF are valid too.
        self._assert_matches_reference(png(ihdr, *(chunk(b"IDAT", part) for part in (
            encoded[:1], b"", encoded[1:-3], b"", encoded[-3:], b"",
        ))))

    def test_input_and_output_cross_inflate_blocks(self):
        width, height = 512, 129
        raw = (b"\x00" + bytes(range(256)) * 2) * height
        for level in (0, 9):
            with self.subTest(level=level):
                self._assert_matches_reference(png(
                    header(width, height), chunk(b"IDAT", zlib.compress(raw, level))))

    def test_invalid_png_matches_reference_and_never_dispatches(self):
        width, height = self.page.size
        ihdr = header(width, height)
        pixels = self.page.tobytes()
        raw = b"".join(b"\x00" + pixels[i:i + width] for i in range(0, len(pixels), width))
        compressed = zlib.compress(raw)
        idat = chunk(b"IDAT", compressed)
        valid = png(ihdr, idat)
        cases = {
            "bad signature": b"GIF89a" + valid[len(SIGNATURE):],
            "IHDR CRC": png(_bad_crc(ihdr), idat),
            "IDAT CRC": png(ihdr, _bad_crc(idat)),
            "IEND CRC": _bad_crc(valid),
            "missing IEND": SIGNATURE + ihdr + idat,
            "nonempty IEND": SIGNATURE + ihdr + idat + chunk(b"IEND", b"\x00"),
            "missing IDAT": png(ihdr),
            "truncated IDAT": png(ihdr, idat[:-13]),
            "truncated IEND": valid[:-1],
            "duplicate IHDR": png(ihdr, ihdr, idat),
            "IDAT first": png(idat, ihdr),
            "ancillary chunk": png(ihdr, chunk(b"tEXt", b"Note\x00Synthetic"), idat),
            "unexpected critical chunk": png(ihdr, chunk(b"PLTE", bytes(3)), idat),
            "too many IDATs": png(ihdr, chunk(b"IDAT") * 4096, idat),
            "trailing PNG byte": valid + b"\x00",
            "concatenated PNG": valid + valid,
        }
        for name, fields in (
            ("16-bit grayscale", {"depth": 16}), ("indexed color", {"color": 3}),
            ("grayscale alpha", {"color": 4}), ("RGBA", {"color": 6}),
            ("compression method", {"compression": 1}), ("filter method", {"filtering": 1}),
            ("interlace", {"interlace": 1}),
        ):
            cases[name] = png(header(width, height, **fields), idat)
        for dims in ((0, height), (width, 0), (10_001, 1), (1, 10_001), (2048, 2049)):
            cases[f"dimensions {dims}"] = png(header(*dims), idat)
        for name, payload in (
            ("empty zlib", b""),
            ("invalid zlib", b"invalid"),
            ("bad zlib checksum", compressed[:-1] + bytes([compressed[-1] ^ 1])),
            ("truncated zlib checksum", compressed[:-1]),
            ("short inflated data", zlib.compress(raw[:-1])),
            ("excess inflated data", zlib.compress(raw + b"\x00")),
            ("invalid final row filter", zlib.compress(raw[:-(width + 1)] + b"\x05" + raw[-width:])),
            ("trailing compressed byte", compressed + b"\x00"),
            ("concatenated zlib stream", compressed + zlib.compress(b"")),
        ):
            cases[name] = png(ihdr, chunk(b"IDAT", payload))
        cases["nonempty IDAT after zlib EOF"] = png(ihdr, idat, chunk(b"IDAT", b"\x00"))
        dictionary = zlib.compressobj(zdict=b"synthetic dictionary")
        cases["preset dictionary"] = png(ihdr, chunk(b"IDAT", dictionary.compress(raw) + dictionary.flush()))

        audit = self.root / "frames"
        for name, page in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(ValueError):
                    decode_png(page)
                result = self.invoke(*packaged.DRAFT, *self.worker_args, data=page)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b"", b"inkroute draft: invalid_image\n"))
                self.assertFalse(audit.exists(), "invalid PNG dispatched a worker")

        # The unmodified raster does dispatch with the same options, so the
        # rejection checks are not passing merely because there is no work.
        result = self.invoke(*packaged.DRAFT, *self.worker_args, data=valid)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertTrue(audit.read_bytes().startswith(b"INK1"))


if __name__ == "__main__":
    unittest.main()
