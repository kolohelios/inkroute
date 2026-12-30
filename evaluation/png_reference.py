"""Frozen Python/Pillow draft PNG reference for evaluation only, never packaged."""

from io import BytesIO
from struct import unpack_from
import zlib

from PIL import Image

from consumer.permit import MAX_PIXELS


_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MAX_BYTES = 8 * 1024 * 1024
_MAX_DIMENSION = 10_000
_MAX_IDAT_CHUNKS = 4096  # Bound work even for empty or one-byte chunks.
_ZLIB_BLOCK = 64 * 1024


def _validate_chunks(data):
    if len(data) > _MAX_BYTES or not data.startswith(_SIGNATURE):
        raise ValueError("invalid PNG signature or file size")

    view = memoryview(data)
    offset = len(_SIGNATURE)
    idat = []
    while offset + 12 <= len(data):
        size, kind = unpack_from(">I4s", data, offset)
        start = offset + 8
        end = start + size
        if end + 4 > len(data):
            raise ValueError("truncated PNG chunk")
        crc, = unpack_from(">I", data, end)
        if zlib.crc32(view[offset + 4:end]) != crc:
            raise ValueError("invalid PNG chunk CRC")

        if offset == len(_SIGNATURE):
            if kind != b"IHDR" or size != 13:
                raise ValueError("invalid PNG header")
            width, height, depth, color, compression, filtering, interlace = unpack_from(
                ">IIBBBBB", data, start
            )
            if (depth != 8 or color not in (0, 2)
                    or compression or filtering or interlace):
                raise ValueError("unsupported PNG header profile")
            if (not 1 <= width <= _MAX_DIMENSION or not 1 <= height <= _MAX_DIMENSION
                    or width * height > MAX_PIXELS):
                raise ValueError("PNG dimensions out of bounds")
            stride = 1 + width * (1 if color == 0 else 3)
        elif kind == b"IDAT":
            if len(idat) >= _MAX_IDAT_CHUNKS:
                raise ValueError("too many PNG image data chunks")
            idat.append(view[start:end])
        elif kind == b"IEND" and size == 0 and idat and end + 4 == len(data):
            return width, height, stride, idat
        else:
            raise ValueError("unexpected PNG chunk or trailing data")
        offset = end + 4
    raise ValueError("missing PNG end chunk")


def _validate_image_data(idat, stride, height):
    # Check one zlib stream and the exact filtered scanline framing without
    # retaining the inflated image. Pillow handles unfiltering and conversion.
    inflater = zlib.decompressobj()
    expected = stride * height
    produced = 0
    try:
        for payload in idat:
            for offset in range(0, len(payload), _ZLIB_BLOCK):
                pending = payload[offset:offset + _ZLIB_BLOCK]
                while True:
                    if inflater.eof:
                        raise ValueError("extra compressed PNG image data")
                    limit = min(_ZLIB_BLOCK, expected - produced + 1)
                    block = inflater.decompress(pending, limit)
                    if inflater.unused_data or produced + len(block) > expected:
                        raise ValueError("excess PNG image data")
                    first_filter = (-produced) % stride
                    if any(value > 4 for value in block[first_filter::stride]):
                        raise ValueError("invalid PNG scanline filter")
                    produced += len(block)
                    pending = inflater.unconsumed_tail
                    # A full block can leave buffered output even with no tail.
                    if not pending and (inflater.eof or len(block) < limit):
                        break
    except zlib.error as exc:
        raise ValueError("invalid PNG zlib stream") from exc
    if not inflater.eof or produced != expected:
        raise ValueError("incomplete PNG image data")


def decode_png(data: bytes) -> tuple[int, int, bytes]:
    """Return width, height and row-major 8-bit grayscale pixels."""
    width, height, stride, idat = _validate_chunks(data)
    _validate_image_data(idat, stride, height)
    try:
        with Image.open(BytesIO(data), formats=("PNG",)) as image:
            with image.convert("L") as grayscale:
                return width, height, grayscale.tobytes()
    except (OSError, EOFError, SyntaxError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise ValueError("cannot decode PNG image") from exc
