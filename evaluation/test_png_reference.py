"""Exercise draft PNG admission using only synthetic, in-memory pages."""

from struct import pack
import unittest
from unittest.mock import patch
import zlib

from evaluation.png_reference import decode_png


SIGNATURE = b"\x89PNG\r\n\x1a\n"


def chunk(kind, payload=b""):
    return pack(">I", len(payload)) + kind + payload + pack(">I", zlib.crc32(kind + payload))


def header(width=1, height=1, *, depth=8, color=0, compression=0, filtering=0, interlace=0):
    return chunk(b"IHDR", pack(">IIBBBBB", width, height, depth, color,
                              compression, filtering, interlace))


def png(*chunks):
    return SIGNATURE + b"".join(chunks) + chunk(b"IEND")


def image_data(raw=b"\0\xff"):
    return chunk(b"IDAT", zlib.compress(raw))


class DraftPngTests(unittest.TestCase):
    def test_grayscale_split_stream_and_filters(self):
        compressed = zlib.compress(b"\x00\x0a\x14\x01\x1e\x0a")
        page = png(header(2, 2), chunk(b"IDAT", compressed[:1]), chunk(b"IDAT"),
                   chunk(b"IDAT", compressed[1:]), chunk(b"IDAT"))
        self.assertEqual(decode_png(page), (2, 2, bytes([10, 20, 30, 40])))

    def test_rgb_converts_to_grayscale(self):
        page = png(header(3, 1, color=2), image_data(b"\0\xff\0\0\0\xff\0\0\0\xff"))
        self.assertEqual(decode_png(page), (3, 1, bytes([76, 150, 29])))

    def test_image_data_crosses_validation_blocks(self):
        width, height = 512, 257
        row = bytes(range(256)) * 2
        raw = (b"\0" + row) * height
        for level in (0, 9):
            with self.subTest(level=level):
                page = png(header(width, height), chunk(b"IDAT", zlib.compress(raw, level)))
                self.assertEqual(decode_png(page), (width, height, row * height))

    def assert_rejected_before_pillow(self, page):
        with patch("evaluation.png_reference.Image.open") as open_image:
            with self.assertRaises(ValueError):
                decode_png(page)
            open_image.assert_not_called()

    def test_crc_truncation_and_exact_eof(self):
        page = png(header(), image_data())
        for index in (32, len(page) - 13, len(page) - 1):
            bad = bytearray(page)
            bad[index] ^= 1
            self.assert_rejected_before_pillow(bytes(bad))
        for bad in (b"", b"GIF89a" + page, page[:-1], page + b"\0", page + page):
            self.assert_rejected_before_pillow(bad)

    def test_only_minimal_chunks_in_order(self):
        for extra in (chunk(b"tEXt", b"Note\0Synthetic"), chunk(b"tRNS", b"\0\xff"),
                      chunk(b"PLTE", b"\0\0\0"), header()):
            self.assert_rejected_before_pillow(png(header(), extra, image_data()))
        for bad in (png(header()), png(image_data(), header()),
                    SIGNATURE + header() + image_data() + chunk(b"IEND", b"\0"),
                    png(header(), chunk(b"IDAT") * 4096, image_data())):
            self.assert_rejected_before_pillow(bad)

    def test_unsupported_header_profiles(self):
        for kwargs in ({"depth": 16}, {"color": 3}, {"color": 4}, {"color": 6},
                       {"compression": 1}, {"filtering": 1}, {"interlace": 1}):
            with self.subTest(profile=kwargs):
                self.assert_rejected_before_pillow(png(header(**kwargs), image_data()))

    def test_dimension_and_pixel_limits(self):
        for width, height in ((0, 1), (1, 0), (10_001, 1), (1, 10_001), (2048, 2049)):
            with self.subTest(width=width, height=height):
                self.assert_rejected_before_pillow(png(header(width, height), image_data()))

    def test_file_size_limit_precedes_chunk_parsing(self):
        page = png(header(), image_data()) + bytes(8 * 1024 * 1024)
        with patch("evaluation.png_reference.zlib.crc32") as crc:
            self.assert_rejected_before_pillow(page)
        crc.assert_not_called()

    def test_exactly_one_complete_stream_with_exact_output(self):
        compressed = zlib.compress(b"\0\xff")
        cases = {
            "empty": b"",
            "invalid zlib": b"invalid",
            "bad checksum": compressed[:-1] + bytes([compressed[-1] ^ 1]),
            "truncated zlib": compressed[:-1],
            "short output": zlib.compress(b"\0"),
            "excess output": zlib.compress(bytes(128 * 1024)),
            "invalid filter": zlib.compress(b"\x05\xff"),
            "trailing bytes": compressed + b"\0",
            "concatenated stream": compressed + zlib.compress(b""),
        }
        for problem, payload in cases.items():
            with self.subTest(problem=problem):
                self.assert_rejected_before_pillow(png(header(), chunk(b"IDAT", payload)))
        self.assert_rejected_before_pillow(png(header(), chunk(b"IDAT", compressed),
                                               chunk(b"IDAT", b"\0")))


if __name__ == "__main__":
    unittest.main()
