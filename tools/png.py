"""Write an RGB image without any dependency. Used by the frame inspection tools."""

import struct
import zlib


def write_png(path, width, height, rgb, scale=1):
    rows = []
    for y in range(height):
        row = rgb[y * width * 3:(y + 1) * width * 3]
        wide = b"".join(row[x:x + 3] * scale for x in range(0, len(row), 3)) if scale > 1 else row
        rows.append((b"\0" + wide) * scale)

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    with open(path, "wb") as out:
        out.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width * scale, height * scale, 8, 2, 0, 0, 0))
                  + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b""))
