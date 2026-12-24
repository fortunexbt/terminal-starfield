"""Whole-image arithmetic on Python integers.

A pixel is one 64-bit word holding four 16-bit lanes: red, green, blue and a spare. A frame is
therefore one very long integer, and adding two integers adds two images, because no lane ever
grows past 16 bits. CPython runs that addition in C. The same trick gives shifts (move an image),
scales, blurs, clamps and blends, which is what lets a pure Python game light a full screen at
60 frames a second.

Lane values are display units: 255 is the brightest a terminal can show. Values above it are
allowed until `develop` compresses them, so overlapping lights bleed toward white.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Tuple

LANE = 0xFFFF
HIGH = 0x8000


def pixel(red: float, green: float, blue: float) -> int:
    return int(red) | int(green) << 16 | int(blue) << 32


def channels(value: int) -> Tuple[int, int, int]:
    return value & LANE, value >> 16 & LANE, value >> 32 & LANE


@lru_cache(maxsize=256)
def fill(value: int, lanes: int) -> int:
    """`value` repeated in every 16-bit lane."""
    return int.from_bytes(value.to_bytes(2, "little") * lanes, "little")


@lru_cache(maxsize=32)
def _color_lanes(pixels: int) -> int:
    """All ones except in the spare lane."""
    return int.from_bytes((b"\xff" * 6 + b"\x00" * 2) * pixels, "little")


def load(buffer) -> int:
    return int.from_bytes(buffer, "little")


def fade(image: int, lanes: int, shift: int) -> int:
    """Subtract a 2**-shift share from every lane. The remainder dies instead of lingering at 1."""
    keep = fill(LANE >> shift, lanes)
    lost = image >> shift & keep
    # Lanes too small to lose a whole unit lose their two lowest bits, so trails reach black.
    return image - lost - (image >> 1 & fill(1, lanes)) & fill(LANE ^ 1, lanes) if shift > 1 else image - lost


def share(image: int, lanes: int, shift: int) -> int:
    """Divide every lane by 2**shift."""
    return image >> shift & fill(LANE >> shift, lanes)


def above(image: int, lanes: int, floor: int) -> int:
    """max(lane - floor, 0) for every lane below 0x8000."""
    high = fill(HIGH, lanes)
    difference = (image | high) - fill(floor, lanes)
    positive = difference & high
    return difference & (positive - (positive >> 15))


def clamp_lanes(image: int, lanes: int, bits: int) -> int:
    """min(lane, 2**bits - 1) for every lane below 0x8000."""
    limit = 1 << bits
    high = fill(HIGH, lanes)
    over = (image + fill(HIGH - limit, lanes)) & high
    return (image | (over >> (15 - bits)) - (over >> 15)) & fill(limit - 1, lanes)


def blend(first: int, second: int, lanes: int, weight: int) -> int:
    """(first * (16 - weight) + second * weight) / 16 for lanes below 0x1000."""
    if weight <= 0:
        return first
    if weight >= 16:
        return second
    return (first * (16 - weight) + second * weight) >> 4 & fill(LANE >> 4, lanes)


def bloom(light: int, width: int, height: int) -> int:
    """Two dilated cross blurs: a tight core glow and a wide halo, clipped to the frame."""
    lanes = width * height * 4
    row = width * 64
    whole = (1 << lanes * 16) - 1
    near = ((light << 64) + (light >> 64) + (light << row) + (light >> row)) & whole
    near = share(near + (light << 1), lanes, 2)
    wide = ((near << 192) + (near >> 192) + (near << 2 * row) + (near >> 2 * row)) & whole
    wide = share(wide, lanes, 2)
    far = ((wide << 384) + (wide >> 384) + (wide << 5 * row) + (wide >> 5 * row)) & whole
    return share(near, lanes, 1) + share(wide, lanes, 1) + share(far, lanes, 3)


def develop(image: int, width: int, height: int, size: int) -> bytes:
    """HDR lanes to 8-bit lanes, one byte each, in R G B 0 order.

    Everything over the knee is compressed four to one, and a share of it spills into the other
    two channels, so a hot red core turns pink and then white the way film does.
    """
    lanes = width * height * 4
    # Whole-frame flashes light every lane. The spare one has to leave here empty: readers take a
    # pixel's top bits as its blue.
    color = _color_lanes(width * height)
    image = clamp_lanes(image & color, lanes, 11)
    hot = above(image, lanes, 208)
    spill = share(hot, lanes, 3)
    image = image - (hot - share(hot, lanes, 3)) + ((spill << 16) + (spill >> 16) & color)
    return clamp_lanes(image, lanes, 8).to_bytes(size, "little")[0::2]


# Planar 8-bit images, used while baking noise. One byte is one pixel.

@lru_cache(maxsize=64)
def _even_bits(count: int) -> int:
    return int.from_bytes(b"\x7f" * count, "little")


def average(first: bytes, second: bytes) -> bytes:
    count = len(first)
    a, b = int.from_bytes(first, "little"), int.from_bytes(second, "little")
    return ((a & b) + ((a ^ b) >> 1 & _even_bits(count))).to_bytes(count, "little")


def shifted(image: bytes, amount: int) -> bytes:
    """Rotate a planar image by a byte offset; x + y * width moves it in two dimensions."""
    amount %= len(image)
    return image[amount:] + image[:amount]
