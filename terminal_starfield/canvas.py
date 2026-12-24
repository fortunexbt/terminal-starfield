"""The frame before it becomes text: a picture four sub-pixels to the cell, and a layer of characters.

A cell is two sub-pixels wide and two tall. The picture is RGB0 bytes, so a row, a block or the
whole frame can be moved, dimmed or compared by C code.
"""

from __future__ import annotations

from array import array
from functools import lru_cache
from typing import Dict, Optional, Tuple

RGB = Tuple[int, int, int]


def rgb(color: RGB) -> int:
    return color[0] | color[1] << 8 | color[2] << 16


def mix(first: RGB, second: RGB, share: float) -> RGB:
    return tuple(round(a + (b - a) * share) for a, b in zip(first, second))  # type: ignore[return-value]


@lru_cache(maxsize=64)
def _dim_table(level: int, floor: int) -> bytes:
    return bytes(min(255, floor + index * level // 100) for index in range(256))


class Canvas:
    """`image` is 2 * cols by 2 * rows. `chars` holds a code point per cell, or 0 for picture."""

    def __init__(self, cols: int, rows: int, image: Optional[bytes] = None, color: RGB = (0, 0, 0)) -> None:
        self.cols, self.rows = cols, rows
        self.width, self.height = cols * 2, rows * 2
        size = self.width * self.height * 4
        self.image = bytearray(image) if image is not None else bytearray(bytes((*color, 0)) * (size // 4))
        self.pixels = memoryview(self.image).cast("I")
        self.chars = array("H", bytes(2 * cols * rows))
        self.inks: Dict[int, int] = {}

    def text(self, x: int, y: int, words: str, color: RGB, back: Optional[RGB] = None, veil: int = 1) -> int:
        """Write a string. Without a background the picture shows through at 1 / 2**veil brightness."""
        if not 0 <= y < self.rows:
            return x + len(words)
        chars, inks, pixels, cols, width = self.chars, self.inks, self.pixels, self.cols, self.width
        ink, base, top = rgb(color), y * cols, y * 2 * width
        solid = rgb(back) if back is not None else None
        for char in words:
            if 0 <= x < cols:
                a = top + 2 * x
                if solid is not None:
                    under = solid
                else:
                    p, q, r, s = pixels[a], pixels[a + 1], pixels[a + width], pixels[a + width + 1]
                    under = ((p >> 2 & 0x3F3F3F) + (q >> 2 & 0x3F3F3F) + (r >> 2 & 0x3F3F3F) + (s >> 2 & 0x3F3F3F))
                    if not chars[base + x]:
                        for _ in range(veil):
                            under = under >> 1 & 0x7F7F7F
                pixels[a] = pixels[a + 1] = pixels[a + width] = pixels[a + width + 1] = under
                chars[base + x] = ord(char)
                inks[base + x] = ink
            x += 1
        return x

    def centre(self, y: int, words: str, color: RGB, back: Optional[RGB] = None, left: int = 0, right: Optional[int] = None) -> None:
        right = self.cols if right is None else right
        self.text(left + max(0, (right - left - len(words)) // 2), y, words, color, back)

    def dim(self, x: int, y: int, width: int, height: int, level: int = 30, floor: int = 2) -> None:
        """Darken a block of cells to `level` percent."""
        x0, x1 = max(0, x) * 8, min(self.cols, x + width) * 8
        if x1 <= x0:
            return
        shade, stride, image = _dim_table(level, floor), self.width * 4, self.image
        for row in range(max(0, y) * 2, min(self.rows, y + height) * 2):
            start = row * stride
            image[start + x0:start + x1] = image[start + x0:start + x1].translate(shade)
        # `floor` must not leak into the unused fourth byte.
        for row in range(max(0, y) * 2, min(self.rows, y + height) * 2):
            start = row * stride
            image[start + x0 + 3:start + x1:4] = bytes((x1 - x0) // 4)

    def block(self, x: int, y: int, width: int, height: int, color: RGB) -> None:
        """Fill a rectangle given in sub-pixels."""
        x0, x1 = max(0, x), min(self.width, x + width)
        if x1 <= x0:
            return
        row = bytes((*color, 0)) * (x1 - x0)
        for line in range(max(0, y), min(self.height, y + height)):
            start = (line * self.width + x0) * 4
            self.image[start:start + len(row)] = row

    def dot(self, x: int, y: int, color: RGB) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            self.pixels[y * self.width + x] = rgb(color)

    def glow(self, x: int, y: int, color: RGB, share: float) -> None:
        """Lerp one sub-pixel toward a colour."""
        if 0 <= x < self.width and 0 <= y < self.height:
            index = y * self.width + x
            old = self.pixels[index]
            r, g, b = old & 255, old >> 8 & 255, old >> 16 & 255
            self.pixels[index] = (int(r + (color[0] - r) * share) | int(g + (color[1] - g) * share) << 8 | int(b + (color[2] - b) * share) << 16)
