"""Hulls. Each ship is a few lofted bodies and slabs, lit per face and drawn at twice the picture's resolution.

Model space: x right, y down, z forward (the way the nose points). One unit is roughly the ship's
half width, and `Mesh.size` scales it to the world.
"""

from __future__ import annotations

import math
from array import array
from dataclasses import dataclass, field
from functools import lru_cache
from operator import add
from typing import Dict, List, Sequence, Tuple

from .spectrum import ENGINE, GUN, H_BETA, SENSOR, SHIELD, line

Vertex = Tuple[float, float, float]
RGB = Tuple[int, int, int]

@dataclass
class Mesh:
    size: float = 1.0
    vertices: List[Vertex] = field(default_factory=list)
    faces: List[Tuple[Tuple[int, ...], RGB, float]] = field(default_factory=list)   # indices, colour, own light
    normals: List[Vertex] = field(default_factory=list)
    engines: List[Tuple[float, float, float, float]] = field(default_factory=list)  # x, y, z, size
    glow: RGB = (120, 190, 255)

    def _face(self, indices: Sequence[int], color: RGB, light: float = 0.0) -> None:
        self.faces.append((tuple(indices), color, light))

    def loft(self, sections: Sequence[Tuple[float, float, float, float, float]], color: RGB, sides: int = 6, top: RGB = None,
             light: float = 0.0, turn: float = 0.0, mirror: bool = False) -> "Mesh":
        """A tube through (z, cx, cy, rx, ry) rings, nose or tail closed with a cap."""
        for sign in ((1, -1) if mirror else (1,)):
            rings = []
            for z, cx, cy, rx, ry in sections:
                start = len(self.vertices)
                for k in range(sides):
                    angle = (k + 0.5) * math.tau / sides + turn
                    self.vertices.append((sign * (cx + math.cos(angle) * rx), cy + math.sin(angle) * ry, z))
                rings.append(list(range(start, start + sides)))
            for near, far in zip(rings, rings[1:]):
                for k in range(sides):
                    n = (k + 1) % sides
                    quad = (near[k], near[n], far[n], far[k])
                    middle = math.sin((k + 1) * math.tau / sides + turn)
                    self._face(quad if sign > 0 else quad[::-1], top if top and middle < -0.3 else color, light)
            self._face(rings[0][::-1] if sign > 0 else rings[0], color, light)
            self._face(rings[-1] if sign > 0 else rings[-1][::-1], color, light)
        return self

    def slab(self, outline: Sequence[Tuple[float, float]], y: Sequence[float], thick: float, color: RGB, under: RGB = None,
             light: float = 0.0, mirror: bool = True) -> "Mesh":
        """A flat plate from an (x, z) outline, with a height per corner. Wings and fins."""
        for sign in ((1, -1) if mirror else (1,)):
            start, count = len(self.vertices), len(outline)
            for (x, z), h in zip(outline, y):
                self.vertices.append((sign * x, h - thick / 2, z))
            for (x, z), h in zip(outline, y):
                self.vertices.append((sign * x, h + thick / 2, z))
            upper = list(range(start, start + count))
            lower = list(range(start + count, start + 2 * count))
            for indices, tint in ((upper, color), (lower[::-1], under or color)):
                self._face(indices if sign > 0 else indices[::-1], tint, light)
            for k in range(count):
                n = (k + 1) % count
                quad = (upper[n], upper[k], lower[k], lower[n])
                self._face(quad if sign > 0 else quad[::-1], under or color, light)
        return self

    def finish(self) -> "Mesh":
        """Point every normal away from the body it belongs to."""
        self.normals = []
        fixed = []
        for indices, color, light in self.faces:
            points = [self.vertices[i] for i in indices]
            nx = ny = nz = 0.0
            for (ax, ay, az), (bx, by, bz) in zip(points, points[1:] + points[:1]):
                nx += (ay - by) * (az + bz)
                ny += (az - bz) * (ax + bx)
                nz += (ax - bx) * (ay + by)
            size = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            self.normals.append((nx / size, ny / size, nz / size))
            fixed.append((indices, color, light))
        self.faces = fixed
        return self


def _shade(color: RGB, level: float) -> RGB:
    return tuple(min(255, round(c * level)) for c in color)  # type: ignore[return-value]


def _box(mesh: Mesh, x: float, y: float, z: float, w: float, h: float, d: float, color: RGB, light: float = 0.0, mirror: bool = False) -> None:
    root = math.sqrt(2)
    mesh.loft([(z - d / 2, x, y, w / 2 * root, h / 2 * root), (z + d / 2, x, y, w / 2 * root, h / 2 * root)], color, 4, light=light, mirror=mirror)


BONE = (206, 198, 186)
SLATE = (94, 98, 116)
DARK = (54, 52, 62)
RUST = (168, 88, 54)
OCHRE = (196, 142, 72)
PLATE = (120, 104, 94)
NAVY = (88, 108, 142)
PALE = (176, 190, 204)
BRASS = (190, 158, 96)
SHELL = (72, 78, 96)
NACRE = (170, 150, 200)
HOT = line(H_BETA, 0.3)


def _vanguard() -> Mesh:
    m = Mesh(1.0)
    m.loft([(-1.0, 0, 0, .30, .20), (-.5, 0, -.02, .36, .25), (.4, 0, 0, .26, .19), (1.5, 0, .05, .05, .04)], BONE, 8, top=(228, 222, 210))
    m.loft([(-.35, 0, -.22, .13, .10), (.1, 0, -.24, .14, .12), (.62, 0, -.14, .05, .04)], (70, 92, 128), 6, light=.18)
    m.slab([(.26, -.55), (1.55, -.95), (1.62, -.55), (.30, .55)], (.02, .20, .20, .02), .07, BONE, SLATE)
    m.slab([(1.05, -.82), (1.22, -.87), (1.26, -.62), (1.08, -.42)], (.125, .15, .155, .13), .09, GUN, GUN)
    m.loft([(-1.12, .42, .02, .15, .14), (-.2, .42, .02, .17, .16), (.25, .42, .02, .07, .07)], SLATE, 6, mirror=True)
    m.slab([(.40, -1.05), (.62, -1.2), (.62, -.85), (.42, -.25)], (-.08, -.62, -.60, -.12), .05, PALE, SLATE)
    m.engines = [(.42, .02, -1.15, .15), (-.42, .02, -1.15, .15)]
    m.glow = (132, 196, 255)
    return m


def _wraith() -> Mesh:
    m = Mesh(1.0)
    m.loft([(-.9, 0, 0, .17, .15), (-.2, 0, -.02, .22, .18), (1.9, 0, .02, .03, .03)], (150, 146, 168), 6, top=(196, 190, 212))
    m.slab([(.12, .5), (.55, -.2), (1.45, -1.25), (1.05, -1.1), (.15, -.7)], (0, -.02, -.34, -.24, 0), .05, (128, 122, 150), DARK)
    m.slab([(.14, -.1), (.9, -.95), (.7, -1.0), (.14, -.7)], (.06, .42, .36, .06), .05, (104, 98, 126), DARK)
    m.loft([(-.1, 0, -.17, .08, .06), (.5, 0, -.12, .05, .04)], SENSOR, 4, light=.5)
    m.engines = [(0, 0, -.95, .19), (.62, -.12, -1.0, .07), (-.62, -.12, -1.0, .07)]
    m.glow = (186, 150, 255)
    return m


def _aegis() -> Mesh:
    m = Mesh(1.08)
    m.loft([(-1.0, 0, 0, .52, .36), (-.3, 0, 0, .60, .42), (.5, 0, .04, .48, .32), (1.0, 0, .10, .18, .14)], OCHRE, 8, top=(222, 176, 104))
    m.loft([(-.9, .88, .05, .26, .30), (.5, .88, .05, .28, .32), (.8, .88, .05, .14, .18)], PLATE, 6, mirror=True)
    m.slab([(.45, -.5), (.8, -.5), (.8, .3), (.45, .3)], (0, .04, .04, 0), .16, DARK, DARK)
    m.loft([(.1, 0, -.40, .17, .12), (.55, 0, -.32, .10, .07)], (84, 124, 132), 6, light=.2)
    _box(m, 0, -.52, -.55, .16, .3, .5, SLATE)
    m.engines = [(.88, .05, -.98, .2), (-.88, .05, -.98, .2), (0, 0, -1.08, .24)]
    m.glow = (150, 240, 214)
    return m


def _jackal() -> Mesh:
    m = Mesh(1.2)
    m.loft([(-.8, 0, 0, .22, .18), (.1, 0, 0, .26, .20), (1.1, 0, .06, .05, .05)], RUST, 6, top=(204, 118, 72))
    m.slab([(.18, -.4), (.95, .55), (1.05, .95), (.75, .35), (.2, .35)], (0, .22, .26, .18, 0), .12, OCHRE, PLATE)
    m.slab([(.12, -.7), (.62, -.95), (.55, -.5), (.12, -.1)], (-.05, -.46, -.42, -.05), .05, PLATE, DARK)
    m.loft([(.2, 0, -.18, .08, .06), (.55, 0, -.08, .05, .04)], ENGINE, 4, light=.7)
    m.engines = [(0, 0, -.85, .2)]
    m.glow = (255, 150, 70)
    return m


def _hookship() -> Mesh:
    m = Mesh(1.3)
    m.loft([(-.8, 0, -.1, .34, .24), (.4, 0, -.1, .30, .22), (.75, 0, -.05, .16, .12)], PLATE, 6, top=(158, 138, 120))
    m.slab([(.3, .2), (.62, .5), (.5, 1.35), (.36, 1.4), (.42, .7), (.2, .5)], (.1, .16, .26, .28, .16, .1), .12, RUST, DARK)
    m.loft([(-.6, .55, -.1, .16, .16), (.2, .55, -.1, .16, .16)], OCHRE, 6, mirror=True)
    m.loft([(.3, 0, -.3, .10, .07), (.6, 0, -.2, .06, .05)], ENGINE, 4, light=.7)
    m.engines = [(.55, -.1, -.65, .16), (-.55, -.1, -.65, .16)]
    m.glow = (255, 170, 80)
    return m


def _bruiser() -> Mesh:
    m = Mesh(2.0)
    m.loft([(-.9, 0, 0, .44, .34), (.3, 0, 0, .52, .40), (.8, 0, .06, .30, .24)], RUST, 6, top=(196, 104, 62))
    _box(m, .72, .1, .1, .30, .42, 1.3, PLATE, mirror=True)
    _box(m, .72, .1, .82, .16, .22, .3, DARK, mirror=True)
    m.loft([(-.3, 0, -.46, .24, .12), (.2, 0, -.44, .2, .10)], OCHRE, 6)
    m.slab([(.2, -.9), (.85, -1.0), (.85, -.6), (.2, -.4)], (-.2, -.62, -.6, -.22), .07, OCHRE, DARK)
    m.loft([(.6, 0, -.12, .16, .06), (.82, 0, -.04, .12, .05)], GUN, 4, light=.8)
    m.engines = [(.72, .1, -.62, .15), (-.72, .1, -.62, .15), (0, 0, -.98, .28)]
    m.glow = (255, 140, 60)
    return m


def _lineman() -> Mesh:
    m = Mesh(1.2)
    m.loft([(-.9, 0, 0, .18, .26), (.2, 0, 0, .20, .30), (1.0, 0, 0, .05, .10)], NAVY, 4, top=PALE)
    m.slab([(.15, -.5), (1.0, -.5), (1.0, .15), (.15, .4)], (0, 0, 0, 0), .10, NAVY, SLATE)
    m.slab([(.98, -.7), (1.10, -.7), (1.10, .7), (.98, .5)], (-.02, -.02, -.02, -.02), .5, PALE, PALE)
    m.loft([(.3, 0, -.24, .06, .05), (.7, 0, -.14, .04, .03)], HOT, 4, light=.8)
    m.engines = [(0, 0, -.95, .16)]
    m.glow = HOT
    return m


def _warden() -> Mesh:
    m = Mesh(1.8)
    m.loft([(-.7, 0, 0, .30, .44), (.2, 0, 0, .36, .52), (.8, 0, 0, .16, .24)], PALE, 6, top=(208, 218, 228))
    for k in range(6):
        a, b = k * math.tau / 6, (k + 0.82) * math.tau / 6
        inner, outer = .74, .98
        start = len(m.vertices)
        for z in (.0, .22):
            for angle, r in ((a, inner), (a, outer), (b, outer), (b, inner)):
                m.vertices.append((math.cos(angle) * r, math.sin(angle) * r, z))
        s = start
        for quad in ((0, 1, 2, 3), (7, 6, 5, 4), (1, 5, 6, 2), (3, 7, 4, 0)):
            m._face([s + i for i in quad], BRASS, .25)
    m.loft([(.55, 0, 0, .16, .22), (.86, 0, 0, .10, .14)], SHIELD, 6, light=.9)
    m.engines = [(0, 0, -.75, .22)]
    m.glow = HOT
    return m


def _lancer() -> Mesh:
    m = Mesh(1.5)
    m.loft([(-.8, 0, 0, .24, .24), (.0, 0, 0, .26, .26), (.4, 0, 0, .12, .12), (1.8, 0, 0, .06, .06)], NAVY, 6, top=PALE)
    m.slab([(.2, -.7), (.8, -.9), (.8, -.5), (.2, 0)], (0, -.4, -.4, 0), .07, PALE, SLATE)
    m.slab([(.2, -.7), (.8, -.9), (.8, -.5), (.2, 0)], (0, .4, .4, 0), .07, NAVY, SLATE)
    m.loft([(1.7, 0, 0, .10, .10), (1.85, 0, 0, .10, .10)], GUN, 4, light=.9)
    m.engines = [(0, 0, -.86, .2)]
    m.glow = HOT
    return m


def _mote() -> Mesh:
    m = Mesh(.95)
    m.loft([(-.8, 0, 0, .04, .04), (0, 0, 0, .52, .52), (.8, 0, 0, .04, .04)], SHELL, 4, turn=math.pi / 4, top=NACRE)
    m.loft([(.1, 0, 0, .30, .30), (.5, 0, 0, .16, .16)], SHIELD, 4, turn=math.pi / 4, light=.85)
    m.engines = [(0, 0, -.6, .14)]
    m.glow = SHIELD
    return m


def _leech() -> Mesh:
    m = Mesh(1.4)
    m.loft([(-.5, 0, 0, .10, .10), (-.1, 0, 0, .46, .36), (.5, 0, 0, .34, .28), (.7, 0, 0, .12, .1)], SHELL, 8, top=NACRE)
    for x, y in ((.55, .45), (.65, -.25), (.0, .62)):
        m.loft([(-.2, x * .6, y * .6, .07, .07), (.6, x * 1.25, y * 1.25, .06, .06), (1.3, x * .9, y * .9, .02, .02)], (108, 90, 140), 4, mirror=x > 0)
    m.loft([(.55, 0, 0, .18, .16), (.75, 0, 0, .10, .09)], SENSOR, 6, light=1.0)
    m.engines = [(0, 0, -.5, .16)]
    m.glow = SENSOR
    return m


def _mirror() -> Mesh:
    m = Mesh(1.4)
    m.loft([(-.5, 0, 0, .10, .14), (.1, 0, 0, .18, .24), (.9, 0, 0, .03, .04)], SHELL, 6)
    m.slab([(.16, -.2), (1.1, -.75), (1.25, .1), (.5, .5), (.16, .4)], (0, -.3, -.12, .06, 0), .12, (208, 214, 236), NACRE)
    m.slab([(.12, -.3), (.7, -.7), (.75, -.1), (.12, .2)], (.05, .6, .56, .05), .12, (184, 190, 220), NACRE)
    m.loft([(.2, 0, -.18, .09, .07), (.6, 0, -.08, .05, .04)], SHIELD, 4, light=1.0)
    m.engines = [(0, 0, -.55, .14)]
    m.glow = SHIELD
    return m


def _rock(seed: int) -> Mesh:
    import random
    rng = random.Random(seed)
    m = Mesh(1.5)
    sections = []
    for z in (-.95, -.55, 0, .5, .95):
        r = math.sqrt(max(.04, 1 - z * z)) * rng.uniform(.75, 1.1)
        sections.append((z, rng.uniform(-.1, .1), rng.uniform(-.1, .1), r, r * rng.uniform(.7, 1.0)))
    m.loft(sections, (128, 112, 104), 7, turn=rng.random())
    m.vertices = [(x * rng.uniform(.86, 1.12), y * rng.uniform(.86, 1.12), z) for x, y, z in m.vertices]
    return m


def _crate() -> Mesh:
    m = Mesh(1.1)
    _box(m, 0, 0, 0, 1.0, .8, 1.5, OCHRE)
    _box(m, 0, 0, 0, 1.08, .88, .16, DARK)
    _box(m, 0, 0, .78, .4, .3, .06, ENGINE, .9)
    return m


def _magpie() -> Mesh:
    m = Mesh(4.6)
    m.loft([(-1.1, 0, 0, .34, .30), (-.2, 0, 0, .40, .34), (.6, 0, .02, .30, .26), (1.05, 0, .08, .10, .10)], RUST, 8, top=(196, 108, 64))
    _box(m, .62, .02, -.25, .34, .36, 1.1, PLATE, mirror=True)
    _box(m, .62, -.20, -.2, .28, .10, .7, OCHRE, mirror=True)
    _box(m, 0, -.42, -.35, .34, .2, .8, OCHRE)
    m.slab([(.75, -.2), (1.3, .25), (1.35, .8), (1.12, .7), (.75, .35)], (.05, .24, .32, .3, .1), .09, BONE, DARK)
    m.slab([(.2, -.9), (.8, -1.15), (.75, -.75), (.2, -.35)], (-.25, -.72, -.7, -.3), .06, NAVY, DARK)
    _box(m, .34, .30, .55, .1, .1, .7, DARK, mirror=True)
    m.loft([(.62, 0, -.14, .13, .06), (.92, 0, -.02, .10, .05)], ENGINE, 6, light=1.0)
    m.engines = [(.62, .02, -.85, .2), (-.62, .02, -.85, .2), (0, 0, -1.15, .26)]
    m.glow = (255, 140, 56)
    return m


def _succession() -> Mesh:
    m = Mesh(5.4)
    m.loft([(-1.2, 0, 0, .24, .20), (-.5, 0, 0, .30, .26), (.5, 0, 0, .22, .20), (1.2, 0, 0, .06, .14)], NAVY, 6, top=PALE)
    m.slab([(.2, -.9), (1.0, -.7), (1.05, .1), (.2, .6)], (0, .05, .05, 0), .12, PALE, SLATE)
    m.slab([(.2, -.8), (.7, -.6), (.7, 0), (.2, .3)], (-.18, -.2, -.2, -.18), .07, NAVY, SLATE)
    for z, h in ((-.55, .5), (-.25, .36), (.05, .24)):
        _box(m, 0, -.22 - h / 2, z, .12 + h * .14, h, .22, PALE)
    for x in (.45, .72, .95):
        _box(m, x, .0, .45 - x * .4, .05, .06, .55, BRASS, .15, mirror=True)
    m.loft([(1.0, 0, .02, .07, .07), (1.24, 0, .02, .05, .05)], HOT, 6, light=1.0)
    m.engines = [(.12, 0, -1.25, .13), (-.12, 0, -1.25, .13), (.8, .05, -.85, .1), (-.8, .05, -.85, .1)]
    m.glow = HOT
    return m


def _node_mesh() -> Mesh:
    m = Mesh(1.7)
    m.loft([(-.8, 0, 0, .2, .2), (-.3, 0, 0, .48, .48), (.3, 0, 0, .48, .48), (.8, 0, 0, .14, .14)], PALE, 6, top=(212, 222, 232))
    m.loft([(.5, 0, 0, .22, .22), (.86, 0, 0, .12, .12)], SHIELD, 6, light=1.0)
    m.engines = [(0, 0, -.8, .15)]
    m.glow = HOT
    return m


def _conductor() -> Mesh:
    m = Mesh(4.4)
    m.loft([(-.6, 0, 0, .06, .06), (-.1, 0, 0, .34, .34), (.35, 0, 0, .30, .30), (.8, 0, 0, .05, .05)], SHELL, 8, top=NACRE)
    m.loft([(.36, 0, 0, .20, .20), (.62, 0, 0, .11, .11)], SHIELD, 8, light=1.0)
    for ring, (radius, tilt, count) in enumerate(((.66, .0, 9), (.98, .0, 12))):
        for k in range(count):
            a = k * math.tau / count
            b = a + math.tau / count * .62
            start = len(m.vertices)
            for z in (-.05 + ring * .1, .09 + ring * .1):
                for angle, r in ((a, radius - .06), (a, radius + .06), (b, radius + .06), (b, radius - .06)):
                    m.vertices.append((math.cos(angle) * r, math.sin(angle) * r, z))
            for quad in ((0, 1, 2, 3), (7, 6, 5, 4), (1, 5, 6, 2), (3, 7, 4, 0)):
                m._face([start + i for i in quad], (150, 136, 184) if k % 3 else SENSOR, .12 if k % 3 else .8)
    m.engines = [(0, 0, -.6, .2)]
    m.glow = SHIELD
    return m


_BUILD = {
    "vanguard": _vanguard, "wraith": _wraith, "aegis": _aegis, "jackal": _jackal, "hookship": _hookship, "bruiser": _bruiser,
    "lineman": _lineman, "warden": _warden, "lancer": _lancer, "mote": _mote, "leech": _leech, "mirror": _mirror,
    "crate": _crate, "magpie": _magpie, "succession": _succession, "node": _node_mesh, "conductor": _conductor,
}


@lru_cache(maxsize=64)
def mesh(name: str, variant: int = 0) -> Mesh:
    return (_rock(variant) if name == "rock" else _BUILD[name]()).finish()


@dataclass(frozen=True)
class Light:
    direction: Vertex               # toward the star, camera space
    color: Tuple[float, float, float]
    ambient: Tuple[float, float, float]


class Sprite:
    """A drawn hull: premultiplied half-width pixels, with samples covered (0-2) in the spare lane."""

    __slots__ = ("x", "y", "width", "rows")

    def __init__(self, x: int, y: int, width: int, rows: List[array]) -> None:
        self.x, self.y, self.width, self.rows = x, y, width, rows


def draw(model: Mesh, sx: float, sy: float, scale: float, yaw: float, pitch: float, roll: float, light: Light,
         limits: Tuple[int, int], flash: float = 0.0, perspective: float = 0.10, tint: Tuple[float, float, float] = None):
    """Rasterise a hull centred on pixel (sx, sy). Returns a Sprite, or None when off screen.

    The hull faces away from the camera at yaw 0, so an enemy is drawn at yaw pi.
    """
    cy, s_y = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cr, sr = math.cos(roll), math.sin(roll)
    # Rows of roll(z) * pitch(x) * yaw(y).
    m00, m01, m02 = cr * cy - sr * sp * s_y, -sr * cp, cr * s_y + sr * sp * cy
    m10, m11, m12 = sr * cy + cr * sp * s_y, cr * cp, sr * s_y - cr * sp * cy
    m20, m21, m22 = -cp * s_y, sp, cp * cy
    zoom = scale * model.size
    points: List[Tuple[float, float]] = []
    depth: List[float] = []
    for x, y, z in model.vertices:
        rx, ry, rz = m00 * x + m01 * y + m02 * z, m10 * x + m11 * y + m12 * z, m20 * x + m21 * y + m22 * z
        near = zoom / (1.0 + rz * perspective)
        points.append((rx * near, ry * near))
        depth.append(rz)
    left = max(0, math.floor(sx + min(p[0] for p in points)) - 1)
    right = min(limits[0], math.ceil(sx + max(p[0] for p in points)) + 2)
    top = max(0, math.floor(sy + min(p[1] for p in points)) - 1)
    bottom = min(limits[1], math.ceil(sy + max(p[1] for p in points)) + 2)
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return None
    lx, ly, lz = light.direction
    kr, kg, kb = light.color
    ar, ag, ab = light.ambient
    ox, oy = (sx - left) * 2, (sy - top) * 2
    samples = [(x * 2 + ox, y * 2 + oy) for x, y in points]
    w2, h2 = width * 2, height * 2
    visible = []
    for (indices, color, own), (nx, ny, nz) in zip(model.faces, model.normals):
        ax, ay = samples[indices[0]]
        bx, by = samples[indices[1]]
        cx, c_y = samples[indices[2]]
        if (bx - ax) * (c_y - ay) - (by - ay) * (cx - ax) <= 0:
            continue
        fx, fy, fz = m00 * nx + m01 * ny + m02 * nz, m10 * nx + m11 * ny + m12 * nz, m20 * nx + m21 * ny + m22 * nz
        key = fx * lx + fy * ly + fz * lz
        # A hard terminator reads as metal. The rim term catches edges turned away from the camera.
        key = key * 1.15 if key > 0 else 0.0
        edge = 1.0 + fz
        rim = edge * edge * 0.24 if edge > 0 else 0.0
        level = own * 1.25 + flash
        r = min(1000.0, color[0] * (ar + kr * (key + rim) + level) + flash * 160)
        g = min(1000.0, color[1] * (ag + kg * (key + rim) + level) + flash * 160)
        b = min(1000.0, color[2] * (ab + kb * (key + rim) + level) + flash * 160)
        if tint:
            r, g, b = r * tint[0], g * tint[1], b * tint[2]
        value = (int(r) >> 1) | (int(g) >> 1) << 16 | (int(b) >> 1) << 32 | 1 << 48
        visible.append((sum(depth[i] for i in indices) / len(indices), indices, value))
    visible.sort(key=lambda face: -face[0])
    board = array("Q", bytes(w2 * h2 * 8))
    for _, indices, value in visible:
        corners = [samples[i] for i in indices]
        ys = [p[1] for p in corners]
        first, last = max(0, math.ceil(min(ys) - 0.5)), min(h2 - 1, math.floor(max(ys) - 0.5))
        if last < first:
            continue
        edges = []
        px, py = corners[-1]
        for qx, qy in corners:
            if qy != py:
                if qy > py:
                    edges.append((py, qy, px, (qx - px) / (qy - py)))
                else:
                    edges.append((qy, py, qx, (px - qx) / (py - qy)))
            px, py = qx, qy
        single = array("Q", (value,))
        for row in range(first, last + 1):
            scan = row + 0.5
            low, high = 1e9, -1e9
            for y0, y1, x0, slope in edges:
                if y0 <= scan < y1:
                    x = x0 + (scan - y0) * slope
                    if x < low:
                        low = x
                    if x > high:
                        high = x
            start, stop = int(low + 0.5) if low > 0 else 0, int(high + 0.5) if high < w2 else w2
            if stop > start:
                base = row * w2
                board[base + start:base + stop] = single * (stop - start)
    # Pairs of sample rows become one row of half-width pixels, two to a square pixel.
    rows = []
    for y in range(0, h2, 2):
        rows.append(array("Q", map(add, board[y * w2:y * w2 + w2], board[(y + 1) * w2:(y + 2) * w2])))
    return Sprite(left * 2, top, w2, rows)


def stamp(target, width: int, sprite: Sprite) -> None:
    """Composite a sprite over a frame of half-width 64-bit pixels."""
    if sprite is None:
        return
    for offset, row in enumerate(sprite.rows):
        base = (sprite.y + offset) * width + sprite.x
        for index, value in enumerate(row, base):
            if value:
                cover = value >> 48
                if cover == 2:
                    target[index] = value & 0xFFFFFFFFFFFF
                else:
                    target[index] = (value & 0xFFFFFFFFFFFF) + (target[index] >> 1 & 0x3FFF3FFF3FFF)
