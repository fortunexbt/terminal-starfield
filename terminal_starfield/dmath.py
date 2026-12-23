"""Arithmetic that gives the same bits on every machine.

A replay is a seed and a list of inputs, so the simulation has to reproduce exactly on macOS,
Linux and WebAssembly. IEEE 754 fixes +, -, *, / and sqrt. It does not fix sin, exp or hypot,
which differ in the last digit between C libraries. The simulation uses only these functions.
"""

from __future__ import annotations

from math import floor, sqrt
from random import Random

TAU = 6.283185307179586
HALF_PI = 1.5707963267948966


def sin(angle: float) -> float:
    turn = angle / TAU
    x = (turn - floor(turn + 0.5)) * TAU
    if x > HALF_PI:
        x = 3.141592653589793 - x
    elif x < -HALF_PI:
        x = -3.141592653589793 - x
    s = x * x
    return x * (1.0 + s * (-0.16666666641626524 + s * (0.008333329385889463
               + s * (-0.0001984126984 + s * (2.7557319e-06 + s * -2.5e-08)))))


def cos(angle: float) -> float:
    return sin(angle + HALF_PI)


def length(x: float, y: float) -> float:
    return sqrt(x * x + y * y)


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


class Rng:
    """Draws built only on `random.Random.random`, the one method Python promises to keep stable."""

    __slots__ = ("random",)

    def __init__(self, seed: int) -> None:
        self.random = Random(seed).random

    def between(self, low: float, high: float) -> float:
        return low + (high - low) * self.random()

    def below(self, count: int) -> int:
        return int(self.random() * count)

    def chance(self, share: float) -> bool:
        return self.random() < share

    def pick(self, items):
        return items[int(self.random() * len(items))]

    def shuffled(self, items) -> list:
        deck = list(items)
        for index in range(len(deck) - 1, 0, -1):
            other = int(self.random() * (index + 1))
            deck[index], deck[other] = deck[other], deck[index]
        return deck
