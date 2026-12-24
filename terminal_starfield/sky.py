"""The far field: nebula, stars, sun and world, baked into one plate that the camera pans across.

Nothing here loops over pixels in Python except the disc of a world. Noise is grown by doubling a
small random image, and products are taken as sums of logarithms through 256-byte tables, so a
whole plate costs a few tens of milliseconds.
"""

from __future__ import annotations

import math
import random
from array import array
from dataclasses import dataclass
from functools import lru_cache
from operator import itemgetter
from typing import Callable, List, Optional, Sequence, Tuple

from .spectrum import H_ALPHA, H_BETA, O_III, S_II, STAR_CLASSES, black_body, line
from .swar import average, fill, load, pixel, shifted

RGB = Tuple[int, int, int]


def table(function: Callable[[float], float]) -> bytes:
    """A 256-entry transfer curve over 0..1."""
    return bytes(min(255, max(0, round(255 * function(index / 255)))) for index in range(256))


def smooth(low: float, high: float) -> Callable[[float], float]:
    def curve(value: float) -> float:
        t = min(1.0, max(0.0, (value - low) / (high - low)))
        return t * t * (3 - 2 * t)
    return curve


_FLOOR = 1 / 255
LOG = table(lambda v: 1 + math.log(max(v, _FLOOR)) / 5.5413)
# average() of two logs is half their sum, so the way back squares it.
UNLOG_SQUARE = table(lambda v: 0 if v < 0.004 else math.exp((v - 1) * 5.5413 * 2))
RIDGE = table(lambda v: 1 - abs(2 * v - 1) * 1.9)


def multiply(first: bytes, second: bytes) -> bytes:
    return average(first.translate(LOG), second.translate(LOG)).translate(UNLOG_SQUARE)


def soften(image: bytes, width: int, rounds: int = 1) -> bytes:
    for step in range(rounds):
        image = average(average(image, shifted(image, 1)), average(shifted(image, -width), shifted(image, 1 - width)))
        # Alternate direction so repeated blurs do not walk the image sideways.
        image = shifted(image, width - 1) if step % 2 else image
    return image


def double(image: bytes, width: int) -> bytes:
    """Bilinear upsample by two in both directions, wrapping at the edges."""
    wide = bytearray(len(image) * 2)
    wide[0::2] = image
    wide[1::2] = average(image, shifted(image, 1))
    image, width = bytes(wide), width * 2
    between = average(image, shifted(image, width))
    rows = []
    for start in range(0, len(image), width):
        rows.append(image[start:start + width])
        rows.append(between[start:start + width])
    return b"".join(rows)


def shear(image: bytes, width: int, offsets: Sequence[int]) -> bytes:
    """Slide each row by its own amount. Smooth offsets turn round noise into streaming gas."""
    rows = []
    for index, start in enumerate(range(0, len(image), width)):
        rows.append(shifted(image[start:start + width], offsets[index]))
    return b"".join(rows)


def _drift(rng: random.Random, count: int, reach: float) -> List[int]:
    waves = [(rng.uniform(0.5, 2.6) * math.tau / count, rng.uniform(0, math.tau), rng.uniform(0.3, 1)) for _ in range(3)]
    return [round(reach * sum(a * math.sin(i * f + p) for f, p, a in waves)) for i in range(count)]


def noise(rng: random.Random, width: int, height: int, octaves: int, ridged: bool = False, flow: float = 0.0) -> bytes:
    """Fractal noise at 2**k sizes. Each octave has half the amplitude of the one before."""
    step = 1 << (octaves - 1)
    w, h = max(4, -(-width // step)), max(4, -(-height // step))
    total: Optional[bytes] = None
    layers = []
    for _ in range(octaves):
        layers.append((w, h))
        w, h = w * 2, h * 2
    # Build from the finest octave down is impossible with doubling, so grow one image and
    # average each finer octave in with halved contrast.
    halved = [table(lambda v, k=k: 0.5 + (v - 0.5) * (0.62 ** k) * 1.7) for k in range(octaves)]
    for index, (w, h) in enumerate(layers):
        grain = soften(bytes(rng.getrandbits(8) for _ in range(w * h)) if w * h < 512 else rng.getrandbits(8 * w * h).to_bytes(w * h, "little"), w, 1)
        if ridged:
            grain = grain.translate(RIDGE)
        if total is None:
            total = grain.translate(STRETCH)
        else:
            total = double(total, w // 2)
            total = add_detail(total, grain.translate(halved[index]))
        if flow and index < octaves - 1:
            total = shear(total, w, _drift(rng, h, flow * w * 0.07))
        total = soften(total, w, 2)
    grown = layers[-1][0]
    assert total is not None
    return b"".join(total[row * grown:row * grown + width] for row in range(height))


STRETCH = table(lambda v: 0.5 + (v - 0.5) * 1.5)
_GAIN = table(lambda v: 0.5 + (v - 0.5) * 2.0)


def add_detail(base: bytes, detail: bytes) -> bytes:
    """base + detail - 0.5, as an average with its contrast restored."""
    return average(base, detail).translate(_GAIN)


def optical_depth(density: bytes, width: int, dx: float, dy: float) -> bytes:
    """Mean density along a ray from each pixel toward the star, by averaging shifted copies."""
    samples = [shifted(density, round(dx * k) + round(dy * k) * width) for k in (1, 3, 6, 10, 15, 21, 28, 36)]
    while len(samples) > 1:
        samples = [average(a, b) for a, b in zip(samples[::2], samples[1::2])]
    return samples[0]


@dataclass(frozen=True)
class NebulaSpec:
    name: str
    near: RGB       # lit gas close to the star
    body: RGB       # the bulk of the emission
    rim: RGB        # dense, shadowed edges
    amount: float   # how much sky it covers


def _dim(color: RGB, level: float) -> RGB:
    return tuple(round(c * level) for c in color)  # type: ignore[return-value]


NEBULAE = {
    # Ionisation falls with distance from a hot star: oxygen glows inside, hydrogen around it,
    # sulphur at the rim. Reflection nebulae only scatter blue starlight.
    "emission": NebulaSpec("Emission nebula", _dim(line(O_III, 0.18), 0.62), _dim(line(H_ALPHA, 0.10), 0.66), _dim(line(S_II, 0.05), 0.34), 0.55),
    "oxygen": NebulaSpec("Supernova remnant", _dim(line(H_BETA, 0.22), 0.66), _dim(line(O_III, 0.12), 0.46), _dim(line(H_ALPHA, 0.06), 0.55), 0.48),
    "reflection": NebulaSpec("Reflection nebula", (150, 178, 232), (66, 92, 170), (44, 30, 66), 0.50),
    "dust": NebulaSpec("Dark cloud", (222, 164, 104), (128, 72, 52), (46, 24, 30), 0.62),
}


@dataclass(frozen=True)
class WorldSpec:
    name: str
    ramp: Tuple[Tuple[float, RGB], ...]
    bands: float = 0.0
    cloud: float = 0.0
    air: RGB = (0, 0, 0)
    rings: bool = False
    lights: Optional[RGB] = None
    glow: bool = False


WORLDS = {
    "ocean": WorldSpec("Ocean world", ((0, (10, 28, 66)), (.44, (24, 78, 128)), (.49, (104, 128, 88)), (.7, (142, 118, 76)), (1, (214, 208, 196))),
                       cloud=0.62, air=(84, 142, 235), lights=(255, 190, 110)),
    "giant": WorldSpec("Gas giant", ((0, (112, 66, 44)), (.3, (196, 140, 92)), (.5, (236, 206, 160)), (.72, (170, 104, 70)), (1, (246, 232, 206))),
                       bands=1.0, air=(214, 170, 120), rings=True),
    "ice": WorldSpec("Ice giant", ((0, (38, 84, 122)), (.45, (96, 160, 178)), (.7, (150, 204, 204)), (1, (226, 244, 238))),
                     bands=0.7, air=(120, 200, 220), rings=True),
    "ember": WorldSpec("Lava world", ((0, (255, 158, 56)), (.30, (226, 68, 30)), (.40, (52, 26, 28)), (.7, (74, 58, 58)), (1, (128, 110, 104))),
                       air=(226, 84, 40), glow=True),
    "barren": WorldSpec("Barren moon", ((0, (62, 56, 58)), (.45, (124, 114, 108)), (.6, (156, 146, 136)), (1, (212, 204, 192)))),
    "rust": WorldSpec("Desert world", ((0, (84, 38, 28)), (.4, (164, 82, 48)), (.65, (206, 130, 80)), (1, (240, 212, 178))),
                      cloud=0.18, air=(216, 150, 116)),
}


def _ramp(spec: WorldSpec, channel: int) -> bytes:
    def curve(value: float) -> float:
        for (low, first), (high, second) in zip(spec.ramp, spec.ramp[1:]):
            if value <= high:
                return (first[channel] + (second[channel] - first[channel]) * (value - low) / (high - low)) / 255
        return spec.ramp[-1][1][channel] / 255
    return table(curve)


class World:
    """A lit sphere. Geometry and light are solved once; turning it only shifts texture lookups."""

    TEX_W, TEX_H = 256, 128

    def __init__(self, kind: str, seed: int, radius: float, sun: Tuple[float, float, float], star: RGB) -> None:
        spec = self.spec = WORLDS[kind]
        self.radius = radius
        rng = random.Random(seed)
        w, h = self.TEX_W, self.TEX_H
        surface = noise(rng, w, h, 6, flow=1.0 if spec.bands else 0.35).translate(table(lambda v: 0.5 + (v - 0.5) * 1.5))
        if spec.bands:
            rows = [rng.random() for _ in range(18)]
            stripes = []
            for y in range(h):
                position = y / h * (len(rows) - 1)
                low = int(position)
                t = position - low
                t = t * t * (3 - 2 * t)
                stripes.append(rows[low] + (rows[low + 1] - rows[low]) * t)
            flat = b"".join(bytes([round(255 * s)]) * w for s in stripes)
            wavy = shear(b"".join(flat[x::w] for x in range(w)), h, [round(2.6 * math.sin(x * math.tau * 5 / w) + 1.4 * math.sin(x * math.tau * 11 / w + 1)) for x in range(w)])
            flat = b"".join(wavy[y::h] for y in range(h))
            surface = average(flat, average(flat, surface))
        if kind in ("barren", "ember"):
            surface = self._craters(rng, bytearray(surface), 70 if kind == "barren" else 14)
        cloud = noise(rng, w, h, 6, flow=1.2).translate(table(smooth(0.74 - spec.cloud * 0.45, 0.98 - spec.cloud * 0.35))) if spec.cloud else None
        self.surface = b"".join(surface[y * w:y * w + w] * 2 for y in range(h))
        self.cloud = b"".join(cloud[y * w:y * w + w] * 2 for y in range(h)) if cloud else None
        self._solve(sun, star)

    def _craters(self, rng: random.Random, surface: bytearray, count: int) -> bytes:
        w, h = self.TEX_W, self.TEX_H
        for _ in range(count):
            cx, cy = rng.randrange(w), rng.randrange(10, h - 10)
            size = 1.5 + 9 * rng.random() ** 4
            for y in range(int(-size - 1), int(size + 2)):
                if not 0 <= cy + y < h:
                    continue
                for x in range(int(-size - 1), int(size + 2)):
                    d = math.sqrt(x * x + y * y) / size
                    if d < 1.25:
                        index = (cy + y) * w + (cx + x) % w
                        change = -34 if d < 0.8 else 46 if d < 1.05 else 14
                        surface[index] = min(255, max(0, surface[index] + change))
        return bytes(surface)

    def _solve(self, sun: Tuple[float, float, float], star: RGB) -> None:
        spec, radius = self.spec, self.radius
        w, h = self.TEX_W, self.TEX_H
        tilt = 0.34
        ct, st = math.cos(tilt), math.sin(tilt)
        lx, ly, lz = sun
        self.rows: List[Tuple[int, int, int]] = []   # y, x0, length
        lookup: List[int] = []
        light = bytearray()
        haze = bytearray()
        night = bytearray()
        reach = math.ceil(radius)
        for y in range(-reach, reach + 1):
            ny = (y + 0.5) / radius
            span = 1 - ny * ny
            if span <= 0:
                continue
            half = math.sqrt(span) * radius
            x0, x1 = math.ceil(-half - 0.5), math.floor(half - 0.5)
            if x1 < x0:
                continue
            self.rows.append((y, x0, x1 - x0 + 1))
            for x in range(x0, x1 + 1):
                nx = (x + 0.5) / radius
                nz = math.sqrt(max(0.0, span - nx * nx))
                facing = nx * lx + ny * ly + nz * lz
                tx, ty = nx * ct + ny * st, ny * ct - nx * st
                row = min(h - 1, int((math.asin(max(-1.0, min(1.0, ty))) / math.pi + 0.5) * h))
                column = int((math.atan2(tx, nz) / math.tau + 0.5) * w) % w
                lookup.append(row * 2 * w + column)
                day = min(1.0, max(0.0, facing * 1.12 + 0.05))
                shade = day ** 0.72 * (0.72 + 0.28 * nz)
                if spec.rings:
                    # The rings throw a soft band of shadow on the side away from the star.
                    band = ny * 1.0 - nx * 0.22 + 0.24
                    shade *= 1 - 0.55 * smooth(0.17, 0.05)(abs(band))
                light.append(round(255 * (0.018 + 0.982 * shade)))
                # Air is brightest where the line of sight grazes the lit limb.
                haze.append(round(255 * min(1.0, (1 - nz) ** 2.4 * max(0.0, facing + 0.22) * 1.5)))
                night.append(round(255 * min(1.0, max(0.0, -facing * 5 - 0.1)) * nz))
        self.pick = itemgetter(*lookup)
        self.light = bytes(light)
        self.haze = bytes(haze)
        self.night = bytes(night)
        self.count = len(lookup)
        self.ramps = []
        for channel in range(3):
            tint = 0.35 + 0.65 * star[channel] / 255
            curve = _ramp(spec, channel)
            self.ramps.append(bytes(round(value * tint) for value in curve))
        self.white = [round(250 * (0.35 + 0.65 * star[c] / 255)) for c in range(3)]
        self.haze_tables = [table(lambda v, c=c: v * spec.air[c] / 255) for c in range(3)]
        self.night_tables = [table(lambda v, c=c: v * (spec.lights[c] if spec.lights else 0) / 255) for c in range(3)]

    def disc(self, turn: float) -> List[Tuple[int, int, array]]:
        """Pixel rows of the lit disc, relative to its centre."""
        w = self.TEX_W
        offset = int(turn * w) % w
        ground = bytes(self.pick(memoryview(self.surface)[offset:]))
        planes = []
        cover = shade = None
        if self.cloud:
            drift = int(turn * w * 1.6) % w
            cover = bytes(self.pick(memoryview(self.cloud)[drift:]))
            shade = cover.translate(table_invert())
        glow = ground.translate(_MOLTEN) if self.spec.glow else None
        lights = None
        if self.spec.lights:
            towns = multiply(ground.translate(_COAST), bytes(self.pick(memoryview(self.surface)[(offset * 1 + 91) % w:])).translate(_SPARSE))
            lights = multiply(towns, self.night)
        for channel in range(3):
            base = ground.translate(self.ramps[channel])
            if cover:
                base = multiply(base, shade)
                base = saturating_add(base, cover.translate(_scale(self.white[channel])))
            lit = multiply(base, self.light)
            lit = saturating_add(lit, self.haze.translate(self.haze_tables[channel]))
            if glow:
                lit = saturating_add(lit, glow.translate(_scale((230, 74, 22)[channel])))
            if lights:
                lit = saturating_add(lit, lights.translate(self.night_tables[channel]))
            planes.append(lit)
        packed = bytearray(self.count * 8)
        for channel in range(3):
            packed[channel * 2::8] = planes[channel]
        cells = memoryview(packed).cast("Q")
        rows, start = [], 0
        for y, x0, length in self.rows:
            rows.append((y, x0, array("Q", cells[start:start + length])))
            start += length
        return rows


_MOLTEN = table(lambda v: max(0.0, 1 - v / 0.36) ** 0.7)
_COAST = table(smooth(0.49, 0.53))
_SPARSE = table(lambda v: 1.0 if int(v * 255) % 11 < 3 and v > 0.45 else 0.0)


@lru_cache(maxsize=64)
def _scale(level: int) -> bytes:
    return bytes(round(index * level / 255) for index in range(256))


@lru_cache(maxsize=1)
def table_invert() -> bytes:
    return bytes(255 - index for index in range(256))


@lru_cache(maxsize=32)
def _byte_masks(count: int) -> Tuple[int, int]:
    return int.from_bytes(b"\x7f" * count, "little"), int.from_bytes(b"\x80" * count, "little")


def saturating_add(first: bytes, second: bytes) -> bytes:
    """min(a + b, 255) in every byte."""
    count = len(first)
    low, high = _byte_masks(count)
    a, b = int.from_bytes(first, "little"), int.from_bytes(second, "little")
    total = (a & low) + (b & low)
    carry = ((a & b) | ((a | b) & total)) & high
    total ^= (a ^ b) & high
    return (total | (carry << 1) - (carry >> 7)).to_bytes(count + 1, "little")[:count]


@dataclass(frozen=True)
class Place:
    """Everything needed to draw one stop on the chart. Derived from the run's seed."""

    seed: int
    star: int            # index into STAR_CLASSES
    nebula: str
    world: str
    approach: float      # 0 far away .. 1 filling the view

    @property
    def star_class(self) -> str:
        return STAR_CLASSES[self.star][0]

    @property
    def kelvin(self) -> int:
        return STAR_CLASSES[self.star][1]


class Plate:
    """The baked far field for one place, larger than the view so the camera can look around."""

    def __init__(self, place: Place, width: int, height: int) -> None:
        self.place, self.view = place, (width, height)
        self.margin_x, self.margin_y = max(8, width // 6), max(6, height // 7)
        self.width = width + 2 * self.margin_x + 1
        self.height = height + 2 * self.margin_y + 1
        rng = random.Random(place.seed)
        self.star_color = black_body(place.kelvin)
        side = rng.choice((-1, 1))
        # Position of the star on the plate as a share of the view, and the light it casts.
        self.sun_x = self.margin_x + width * (0.5 + side * rng.uniform(0.25, 0.36))
        self.sun_y = self.margin_y + height * rng.uniform(0.16, 0.30)
        lx, ly, lz = side * 0.72, -0.44, 0.34
        norm = math.sqrt(lx * lx + ly * ly + lz * lz)
        self.light = (lx / norm, ly / norm, lz / norm)
        self.pixels = bytearray(self.width * self.height * 8)
        self._gas(rng, side)
        self._stars(rng)
        self._sun()
        radius = min(width * 0.62, height) * (0.20 + 0.40 * place.approach)
        self.world_x = self.margin_x + width * (0.5 - side * rng.uniform(0.27, 0.33))
        self.world_y = self.margin_y + height * rng.uniform(0.34, 0.42)
        self.world = World(place.world, rng.randrange(2 ** 31), radius, self.light, self.star_color)
        self._air()
        self._ring_back()
        self.turn = -1
        self.spin(rng.random())

    # Baking

    def _gas(self, rng: random.Random, side: int) -> None:
        w, h, spec = self.width, self.height, NEBULAE[self.place.nebula]
        gas = noise(rng, w, h, 7, flow=1.0)
        filaments = noise(rng, w, h, 6, ridged=True, flow=1.1)
        cover = spec.amount
        body = add_detail(gas, filaments.translate(table(lambda v: 0.5 + (v - 0.42) * 0.9)))
        density = body.translate(table(smooth(0.76 - cover * 0.60, 1.20 - cover * 0.42)))
        dx, dy = self.light[0], self.light[1]
        depth = optical_depth(density, w, dx * 0.8, dy * 0.8)
        lit = depth.translate(table(lambda v: math.exp(-3.4 * v)))
        # A cloud front is where the gas thins toward the star. Starlight lands there first.
        toward = shifted(density, round(dx * 3) + round(dy * 3) * w)
        front = average(density, toward.translate(table_invert())).translate(table(smooth(0.54, 0.80)))
        near = lit.translate(table(smooth(0.30, 0.95)))
        middle = lit.translate(table(lambda v: math.exp(-((v - 0.40) / 0.26) ** 2)))
        rim = lit.translate(table(lambda v: 0.30 + 0.5 * smooth(0.0, 0.3)(v)))
        wisps = multiply(density, body.translate(table(smooth(0.18, 0.92))))
        layers = [(multiply(wisps, near), spec.near), (multiply(wisps, middle), spec.body), (multiply(density, rim), spec.rim),
                  (multiply(multiply(front, density), near), spec.near), (multiply(front, middle), spec.body)]
        for channel in range(3):
            plane = bytes([(9, 7, 12)[channel]]) * (w * h)
            for shape, color in layers:
                plane = saturating_add(plane, shape.translate(_scale(round(color[channel] * 0.86))))
            self.pixels[channel * 2::8] = plane
        self.density = density

    def _stars(self, rng: random.Random) -> None:
        pixels = memoryview(self.pixels).cast("Q")
        for _ in range(self.width * self.height // 46):
            index = rng.randrange(len(pixels))
            # Dust in front of a star dims it.
            clear = 1 - self.density[index] / 255 * 0.85
            brightness = (rng.random() ** 5 * 230 + 26) * clear
            color = black_body(round(rng.choice((3300, 4200, 5200, 6100, 7800, 11000, 20000)), -2))
            pixels[index] += pixel(*(c * brightness / 255 for c in color))

    def _add(self, x: int, y: int, value: int) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            memoryview(self.pixels).cast("Q")[y * self.width + x] += value

    def _sun(self) -> None:
        size = min(self.view) / 88
        core = 2.6 * size
        reach = int(26 * size)
        for y in range(-reach, reach + 1):
            for x in range(-reach, reach + 1):
                r = math.sqrt(x * x + y * y)
                if r > reach:
                    continue
                level = 700 if r < core else 260 * math.exp(-(r - core) / (2.6 * size)) + 60 * math.exp(-(r - core) / (9 * size)) * (1 - r / reach)
                # Six spikes and a fainter horizontal pair, from hexagonal mirror segments.
                angle = math.atan2(y, x)
                spike = max(0.0, 1 - abs(((angle - math.pi / 6) / (math.pi / 3) + 0.5) % 1 - 0.5) * (math.pi / 3) * max(r, 1) / (0.75 * size))
                level += 190 * spike * math.exp(-r / (8 * size))
                if level >= 1:
                    self._add(int(self.sun_x) + x, int(self.sun_y) + y, pixel(*(c * level / 255 for c in self.star_color)))

    def _air(self) -> None:
        world = self.world
        air, radius = world.spec.air, world.radius
        if air == (0, 0, 0):
            return
        reach = math.ceil(radius * 1.16) + 2
        thick = max(1.6, radius * 0.055)
        for y in range(-reach, reach + 1):
            for x in range(-reach, reach + 1):
                r = math.sqrt((x + .5) ** 2 + (y + .5) ** 2)
                if radius - 1 <= r <= reach:
                    facing = ((x + .5) * self.light[0] + (y + .5) * self.light[1]) / r
                    level = math.exp(-(r - radius) / thick) * max(0.0, facing + 0.42) * 0.72
                    if level > 0.01:
                        self._add(int(self.world_x) + x, int(self.world_y) + y, pixel(*(c * level for c in air)))

    def _ring_rows(self, front: bool) -> List[Tuple[int, int, int]]:
        radius = self.world.radius
        found = []
        reach = math.ceil(radius * 2.25)
        slope, squash = -0.22, 0.17
        color = self.world.spec.ramp[2][1]
        for y in range(-math.ceil(radius * 0.95), math.ceil(radius * 0.95)):
            for x in range(-reach, reach):
                v = (y + .5) - (x + .5) * slope
                if (v > 0) != front:
                    continue
                r = math.sqrt((x + .5) ** 2 + (v / squash) ** 2) / radius
                if not 1.32 < r < 2.2:
                    continue
                if 1.78 < r < 1.85:   # a gap swept clear by a moon
                    continue
                level = (0.30 + 0.42 * abs(math.sin(r * 23) * math.sin(r * 57 + 1))) * smooth(1.32, 1.45)(r) * smooth(2.2, 2.05)(r)
                # The world's shadow falls across the rings on the far side from the star.
                along = (x + .5) * self.light[0] + v / squash * 0.15
                across = abs((v / squash) * self.light[0] * 0.4 + y * 0.2)
                if along < 0 and across < radius * 0.6 and not front:
                    level *= 0.22
                found.append((x, y, pixel(*(c * level for c in color))))
        return found

    def _ring_back(self) -> None:
        self.ring_front: List[Tuple[int, int, int]] = []
        if self.world.spec.rings:
            for x, y, value in self._ring_rows(False):
                self._add(int(self.world_x) + x, int(self.world_y) + y, value)
            radius = self.world.radius
            for x, y, value in self._ring_rows(True):
                if x * x + y * y < (radius + 1) ** 2:
                    self.ring_front.append((x, y, value))
                else:
                    self._add(int(self.world_x) + x, int(self.world_y) + y, value)

    # Per frame

    def spin(self, turn: float) -> bool:
        """Turn the world. Cheap when it has not moved by a texel."""
        step = int(turn * World.TEX_W)
        if step == self.turn:
            return False
        self.turn = step
        pixels = memoryview(self.pixels).cast("Q")
        ox, oy = int(self.world_x), int(self.world_y)
        for y, x0, row in self.world.disc(turn):
            left, right = max(0, ox + x0), min(self.width, ox + x0 + len(row))
            if 0 <= oy + y < self.height and left < right:
                base = (oy + y) * self.width
                pixels[base + left:base + right] = row[left - ox - x0:right - ox - x0]
        for x, y, value in self.ring_front:
            if 0 <= ox + x < self.width and 0 <= oy + y < self.height:
                index = (oy + y) * self.width + ox + x
                pixels[index] = (pixels[index] >> 1 & 0x7FFF7FFF7FFF) + value
        return True

    def window(self, x: float, y: float) -> int:
        """The view at a sub-pixel pan offset, -1..1 across the margin, as one integer."""
        width, height = self.view
        fx = self.margin_x + max(-1.0, min(1.0, x)) * (self.margin_x - 1)
        fy = self.margin_y + max(-1.0, min(1.0, y)) * (self.margin_y - 1)
        ix, iy = int(fx), int(fy)
        stride, take = self.width * 8, width * 8
        source, start = self.pixels, iy * self.width * 8 + ix * 8
        here = [bytes(source[start + r * stride:start + r * stride + take + 8]) for r in range(height + 1)]
        # Four neighbours weighted by sixteenths: bilinear filtering on whole images.
        wx, wy = int((fx - ix) * 16), int((fy - iy) * 16)
        lanes = width * height * 4
        base = load(b"".join(row[:take] for row in here[:height]))
        if wx:
            base = base * (16 - wx) + load(b"".join(row[8:] for row in here[:height])) * wx
        if wy:
            below = load(b"".join(row[:take] for row in here[1:]))
            if wx:
                below = below * (16 - wx) + load(b"".join(row[8:] for row in here[1:])) * wx
                keep = fill(0x0FFF, lanes)
                base, below = base >> 4 & keep, below >> 4 & keep
            base = base * (16 - wy) + below * wy
        if wx or wy:
            base = base >> 4 & fill(0x0FFF, lanes)
        return base
