"""Colour from physics: emission lines, black bodies and the sun's absorption lines.

The interface has four hues, and each is the colour of a real emission line. Star colours come
from Planck's law. Both go through the CIE 1931 observer (the multi-lobe fit by Wyman, Sloan and
Shirley, 2013) into linear sRGB.
"""

from __future__ import annotations

from functools import lru_cache
from math import exp
from typing import Tuple

RGB = Tuple[int, int, int]


def _lobe(x: float, centre: float, left: float, right: float) -> float:
    spread = left if x < centre else right
    return exp(-0.5 * ((x - centre) * spread) ** 2)


def _observer(nm: float) -> Tuple[float, float, float]:
    return (
        0.362 * _lobe(nm, 442.0, 0.0624, 0.0374) + 1.056 * _lobe(nm, 599.8, 0.0264, 0.0323)
        - 0.065 * _lobe(nm, 501.1, 0.0490, 0.0382),
        0.821 * _lobe(nm, 568.8, 0.0213, 0.0247) + 0.286 * _lobe(nm, 530.9, 0.0613, 0.0322),
        1.217 * _lobe(nm, 437.0, 0.0845, 0.0278) + 0.681 * _lobe(nm, 459.0, 0.0385, 0.0725),
    )


def _to_rgb(x: float, y: float, z: float) -> Tuple[float, float, float]:
    return (3.2406 * x - 1.5372 * y - 0.4986 * z,
            -0.9689 * x + 1.8758 * y + 0.0415 * z,
            0.0557 * x - 0.2040 * y + 1.0570 * z)


def _display(rgb, white: float) -> RGB:
    """Mix in just enough white to bring an out-of-gamut colour inside sRGB, then gamma encode."""
    floor = min(0.0, min(rgb))
    lifted = [channel - floor for channel in rgb]
    peak = max(lifted) or 1.0
    encoded = []
    for channel in lifted:
        value = channel / peak * (1.0 - white) + white
        encoded.append(round(255 * (1.055 * value ** (1 / 2.4) - 0.055 if value > 0.0031308 else 12.92 * value)))
    return tuple(encoded)  # type: ignore[return-value]


@lru_cache(maxsize=1024)
def line(nm: float, white: float = 0.02) -> RGB:
    """The colour of monochromatic light, at full brightness."""
    return _display(_to_rgb(*_observer(nm)), white)


@lru_cache(maxsize=256)
def black_body(kelvin: float) -> RGB:
    total = [0.0, 0.0, 0.0]
    for nm in range(380, 781, 10):
        metres = nm * 1e-9
        power = 1.0 / (metres ** 5 * (exp(0.014387769 / (metres * kelvin)) - 1.0))
        for index, weight in enumerate(_observer(nm)):
            total[index] += weight * power
    return _display(_to_rgb(*total), 0.0)


# Wavelengths in nanometres (air). Order on screen is order in the spectrum.
H_GAMMA, H_BETA, O_III, SODIUM, H_ALPHA, S_II = 434.0, 486.1, 500.7, 589.0, 656.3, 671.6
BLUE_END, RED_END = 400.0, 690.0

# Strong absorption lines in sunlight with their usual letters and a relative depth.
FRAUNHOFER = (
    (393.4, "K", 1.0), (396.8, "H", 0.95), (410.2, "h", 0.55), (430.8, "G", 0.7), (434.0, "Hγ", 0.5),
    (438.4, "e", 0.45), (486.1, "F", 0.75), (495.8, "c", 0.35), (516.7, "b4", 0.6), (518.4, "b1", 0.65),
    (527.0, "E", 0.6), (589.0, "D2", 0.75), (589.6, "D1", 0.7), (627.7, "a", 0.3), (656.3, "C", 0.9),
    (686.7, "B", 0.7),
)

# Spectral class, temperature in kelvin, and how often a sector gets one (not the real census:
# three quarters of real stars are class M).
STAR_CLASSES = (
    ("O7", 36000, 1), ("B3", 18500, 2), ("A1", 9300, 2), ("F5", 6550, 2),
    ("G2", 5770, 2), ("K4", 4600, 3), ("M3", 3400, 3),
)



def ink(nm: float, white: float, level: float) -> RGB:
    return tuple(round(channel * level) for channel in line(nm, white))  # type: ignore[return-value]


INK: RGB = (238, 229, 214)
DIM: RGB = (156, 145, 140)
FAINT: RGB = (92, 84, 88)
NIGHT: RGB = (9, 7, 12)
# Each ship system is drawn in the colour of its line.
SENSOR = ink(H_GAMMA, 0.16, 0.98)
SHIELD = ink(O_III, 0.07, 0.86)
ENGINE = ink(SODIUM, 0.05, 1.0)
GUN = ink(H_ALPHA, 0.05, 1.0)
