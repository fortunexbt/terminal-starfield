"""Draws a battle. Far plate, then hulls, then light, all in 16-bit lanes, then one tone curve.

Light is kept apart from surfaces: shots, engines and explosions go into their own frame, which
decays instead of being cleared (that is where trails come from), is blurred for bloom, and is
added on top. Hulls are drawn at twice the horizontal resolution so their edges can use quadrant
characters. Nothing here feeds back into the simulation.
"""

from __future__ import annotations

import math
from array import array
from functools import lru_cache
from random import Random
from typing import Dict, List, Optional, Sequence, Tuple

from .campaign import Run
from .content import GUNS, SENSORS
from .mesh import Light, draw, mesh, stamp
from .sim import FIELD_X, FIELD_Y, Battle, Foe
from .sky import Place, Plate
from .spectrum import ENGINE, GUN, H_BETA, INK, SENSOR, SHIELD, black_body, line
from .swar import bloom, develop, fade, fill, load, pixel

RGB = Tuple[int, int, int]
EYE = 6.2                       # camera distance behind the ship's plane
FOLLOW_X, FOLLOW_Y, LIFT = 0.58, 0.70, 0.95      # how far the camera goes with the ship, and its height above
SHOT_COLORS: Dict[str, RGB] = {
    "bolt": (255, 156, 62), "slug": line(H_BETA, 0.16), "note": SHIELD, "ion": SENSOR, "beam": (226, 240, 255), "cargo": (255, 156, 62),
}
LAYERS = ("sky", "stars", "hulls", "light", "bloom")


@lru_cache(maxsize=1024)
def heat_color(step: int) -> RGB:
    """Cooling debris follows the black-body curve. `step` is hundreds of kelvin."""
    return black_body(max(1000, step * 100))


@lru_cache(maxsize=64)
def _kernel(radius: int) -> Tuple[Tuple[int, int, int], ...]:
    """Offsets and weights (0..16) of a soft round light."""
    found = []
    for y in range(-radius, radius + 1):
        for x in range(-radius, radius + 1):
            d = math.sqrt(x * x + y * y) / (radius + 0.5)
            if d < 1:
                weight = round(16 * (1 - d * d) ** 2.2)
                if weight:
                    found.append((x, y, weight))
    return tuple(found)


@lru_cache(maxsize=16)
def _vignette(width: int, height: int) -> int:
    """One lane of weight 0..15 per pixel in the red channel, strongest at the frame's edge."""
    data = array("Q")
    for y in range(height):
        for x in range(width):
            d = max(abs(x / (width - 1) * 2 - 1) ** 3, abs(y / (height - 1) * 2 - 1) ** 3)
            level = int(15 * max(0.0, d - 0.35) / 0.65)
            data.append(level * 2 | level >> 1 << 32)
    return load(data.tobytes())


class Scene:
    """Holds everything visual that outlives a frame. One per view."""

    def __init__(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows
        self.width, self.height = cols, rows * 2
        self.lanes = self.width * self.height * 4
        self.size = self.lanes * 2
        self.rng = Random(7)
        self.plate: Optional[Plate] = None
        self.trails = 0
        self.sparks: List[list] = []
        self.rings: List[list] = []
        self.flashes: List[list] = []
        self.arcs: List[list] = []
        self.shake = self.hurt = self.nova = 0.0
        self.bank = self.pitch = 0.0
        self.travel = 0.0
        self.warp = 0.0
        self.turn = 0.3
        self.seen: Optional[Battle] = None
        self.camera = (0.0, -1.0)
        star = Random(3)
        self.streaks = [(star.uniform(-1, 1), star.uniform(-1, 1), star.random(), star.random()) for _ in range(150)]
        portrait = self.width < self.height * 0.9
        self.focal = self.width * 1.06 if portrait else min(self.width * 0.74, self.height * 1.22)
        # The view is centred above the controls at the bottom of the screen.
        self.centre_y = self.height * (0.43 if portrait else 0.44)
        self.ship_scale = 1.28 if portrait else 1.0
        self.focus: List[Tuple[int, int, int, int]] = []        # cells around the ship and its target

    # Geometry

    def project(self, x: float, y: float, z: float) -> Tuple[float, float, float]:
        near = self.focal / (z + EYE)
        return (self.width / 2 + (x - self.camera[0]) * near + self._jolt[0], self.centre_y + (y - self.camera[1]) * near + self._jolt[1], near)

    _jolt = (0.0, 0.0)

    def steer_at(self, x: float, y: float) -> Tuple[float, float]:
        """The point on the ship's plane that puts the ship under picture pixel (x, y)."""
        near = self.focal / EYE
        return (x - self.width / 2) / near / (1 - FOLLOW_X), ((y - self.centre_y) / near - LIFT) / (1 - FOLLOW_Y)

    def place(self, place: Place) -> Plate:
        if self.plate is None or self.plate.place != place:
            self.plate = Plate(place, self.width, self.height)
        return self.plate

    def _light(self) -> Light:
        plate = self.plate
        assert plate is not None
        x, y, z = plate.light
        star = plate.star_color
        return Light((x, y, -z), tuple(0.98 * c / 255 for c in star), (0.17, 0.155, 0.22))   # type: ignore[arg-type]

    # Emissive drawing. `glow` arrays hold one 64-bit pixel per square picture pixel.

    def _dab(self, board, x: float, y: float, value: int) -> None:
        """A point of light, split between the two pixels it straddles horizontally."""
        ix, iy = int(x), int(y)
        if 0 <= ix < self.width and 0 <= iy < self.height and x >= 0 and y >= 0:
            board[iy * self.width + ix] += value

    def _halo(self, board, x: float, y: float, radius: float, color: Sequence[float], level: float) -> None:
        value = pixel(*(min(900.0, c * level) for c in color))
        width, height = self.width, self.height
        cx, cy = int(x), int(y)
        if radius < 0.8:
            self._dab(board, x, y, value)
            return
        for dx, dy, weight in _kernel(min(40, int(radius + 0.5))):
            px, py = cx + dx, cy + dy
            if 0 <= px < width and 0 <= py < height:
                board[py * width + px] += value * weight >> 4 & 0x0FFF0FFF0FFF

    def _streak(self, board, x0: float, y0: float, x1: float, y1: float, color: Sequence[float], head: float, tail: float) -> None:
        """A line of light from tail (x0, y0) to head (x1, y1)."""
        width, height = self.width, self.height
        steps = min(120, max(1, int(max(abs(x1 - x0), abs(y1 - y0)) + 0.999)))
        for i in range(steps + 1):
            t = i / steps
            x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            if 0 <= x < width and 0 <= y < height:
                level = tail + (head - tail) * t
                board[int(y) * width + int(x)] += int(color[0] * level) | int(color[1] * level) << 16 | int(color[2] * level) << 32

    def _circle(self, board, x: float, y: float, rx: float, ry: float, color: Sequence[float], level: float, dots: int = 0, turn: float = 0.0) -> None:
        width, height = self.width, self.height
        value = pixel(*(min(1200.0, c * level) for c in color))
        count = dots or max(10, min(260, int((rx + ry) * 3.3)))
        for i in range(count):
            angle = turn + i * math.tau / count
            px, py = x + math.cos(angle) * rx, y + math.sin(angle) * ry
            if 0 <= px < width and 0 <= py < height:
                board[int(py) * width + int(px)] += value

    # Things that happened

    def _burst(self, x: float, y: float, z: float, count: int, speed: float, heat: float, life: float) -> None:
        rng = self.rng
        for _ in range(count):
            angle, lift = rng.uniform(0, math.tau), rng.uniform(-1, 1)
            flat = math.sqrt(1 - lift * lift)
            pace = speed * rng.uniform(0.25, 1.0)
            self.sparks.append([x, y, z, math.cos(angle) * flat * pace, math.sin(angle) * flat * pace, lift * pace - 5.0,
                                life * rng.uniform(0.35, 1.0), life, heat * rng.uniform(0.7, 1.15)])
        if len(self.sparks) > 420:
            del self.sparks[:len(self.sparks) - 420]

    def absorb(self, events: Sequence[tuple]) -> None:
        """Turn simulation events into light."""
        for event in events:
            name = event[0]
            if name == "kill":
                _, kind, x, y, z, radius = event
                big = kind in ("magpie", "succession", "conductor")
                self._burst(x, y, z, 260 if big else int(26 + 16 * radius), 26 if big else 9 + 5 * radius, 74, 2.4 if big else 1.15)
                self.flashes.append([x, y, z, 0.0, 1.1 if big else 0.5, radius * (3.4 if big else 1.7)])
                self.rings.append([x, y, z, 0.0, 1.3 if big else 0.6, radius * (9 if big else 3.4), (255, 220, 186)])
                self.shake = max(self.shake, 1.0 if big else min(0.6, 14 / (z + 14)))
                if big:
                    for _ in range(5):
                        self.flashes.append([x + self.rng.uniform(-4, 4), y + self.rng.uniform(-2, 2), z, -self.rng.uniform(0.1, 0.9), 0.7, radius * 1.6])
            elif name == "hit":
                self._burst(event[1], event[2], event[3], 5 if event[4] else 2, 11, 60, 0.35)
            elif name == "block":
                self.rings.append([event[1], event[2], event[3], 0.0, 0.28, 1.7, SHOT_COLORS["slug"]])
            elif name == "burst":
                self._burst(event[1], event[2], event[3], 26, 15, 66, 0.8)
                self.flashes.append([event[1], event[2], event[3], 0.0, 0.4, 2.6])
            elif name == "nova":
                self.nova = 1.0
                self.rings.append([event[1], event[2], 0.0, 0.0, 0.95, 62.0, (214, 232, 255)])
                self.shake = max(self.shake, 0.8)
            elif name == "vent":
                self.rings.append([event[1], event[2], 0.0, 0.0, 0.5, 14.0, GUN])
            elif name == "hurt":
                self.hurt = min(1.0, 0.35 + (event[2] + event[3]) / 22)
                self.shake = max(self.shake, 0.35 + event[3] / 26)
            elif name == "arc":
                self.arcs.append([event[1:4], event[4:7], 0.0])
            elif name == "beam":
                self.arcs.append([event[1:4], (event[4], event[5], 0.0), -1.0])
            elif name == "graze":
                self._burst(event[1], event[2], 0.4, 5, 7, 88, 0.3)
            elif name == "take":
                self.rings.append([self.camera[0], self.camera[1] + 1.0, 0.0, 0.0, 0.35, 2.2, ENGINE])
            elif name == "stage":
                self.rings.append([event[3], event[4], event[5], 0.0, 0.9, 26.0, (255, 240, 220)])
                self.shake = 0.9

    # The frame

    def render(self, run: Run, dt: float, layers: Sequence[str] = LAYERS, coarse: bool = False, showcase: str = "") -> bytes:
        """Draw the run's current battle, or the quiet sky between battles. Returns RGB0 bytes, two pixels per cell each way."""
        width, height = self.width, self.height
        battle = run.battle if run.phase == "battle" else None
        plate = self.place(place_for(run))
        ship = run.ship
        if battle is not self.seen:
            self.seen = battle
            self.sparks.clear()
            self.flashes.clear()
            self.rings.clear()
            self.warp = 1.0
        if battle is not None and battle.events:
            self.absorb(battle.events)
        self.travel += dt * (0.30 + 2.2 * self.warp ** 2)
        self.warp = max(0.0, self.warp - dt * 0.9)
        self.turn += dt * 0.004
        self.shake = max(0.0, self.shake - dt * 1.9)
        self.hurt = max(0.0, self.hurt - dt * 2.3)
        self.nova = max(0.0, self.nova - dt * 1.7)
        jolt = self.shake * self.shake * height * 0.035
        self._jolt = (self.rng.uniform(-jolt, jolt), self.rng.uniform(-jolt, jolt)) if jolt > 0.4 and not coarse else (0.0, 0.0)
        ship_x, ship_y = (ship.x, ship.y) if battle else (0.0, 0.0)
        self.camera = (ship_x * FOLLOW_X, ship_y * FOLLOW_Y - LIFT)
        if self.trails:
            self.trails = fade(self.trails, self.lanes, 1 if dt > 0.025 else 2)

        # Far field
        plate.spin(self.turn)
        pan_x, pan_y = ship_x / FIELD_X * 0.62 + self._jolt[0] / plate.margin_x, ship_y / FIELD_Y * 0.62 + self._jolt[1] / plate.margin_y
        if coarse:
            # On a slow line the sky moves in whole cells, so the encoder can have the terminal scroll it.
            pan_x, pan_y = round(pan_x * plate.margin_x) / plate.margin_x, round(pan_y * plate.margin_y / 2) * 2 / plate.margin_y
        if "sky" in layers:
            sky = array("Q", plate.window(pan_x, pan_y).to_bytes(self.size, "little"))
        else:
            sky = array("Q", [pixel(9, 7, 12)]) * (width * height)
        board = array("Q", bytes(self.size))
        if "stars" in layers:
            self._stars(sky, board)
        fine = array("Q", bytes(self.size * 2))
        fine[0::2] = sky
        fine[1::2] = sky

        light = self._light()
        if battle is not None:
            if "hulls" in layers:
                self._foes(fine, board, battle, light)
            if "light" in layers:
                self._fire(board, battle)
            if "hulls" in layers and battle.outcome != "lost":
                self._ship(fine, board, battle, light, dt)
        if showcase:
            self._showcase(fine, board, showcase, light, dt)
        self._effects(board, dt, "light" in layers)
        glow = load(board.tobytes())
        self.trails += glow
        shining = self.trails
        if "bloom" in layers:
            shining = shining + bloom(self.trails, width, height)
        if self.hurt > 0.02:
            shining += _vignette(width, height) * int(self.hurt * 7)
        if self.nova > 0.02:
            level = int(150 * self.nova ** 2)
            shining += fill(level, self.lanes)
        double = bytearray(self.size * 2)
        spread = memoryview(double).cast("Q")
        packed = array("Q", (shining & (1 << self.lanes * 16) - 1).to_bytes(self.size, "little"))
        spread[0::2] = packed
        spread[1::2] = packed
        if battle is not None and "light" in layers:
            self._marks(spread, battle)
        total = load(fine.tobytes()) + load(double)
        return develop(total, width * 2, height, self.size * 2)

    def _stars(self, sky, board) -> None:
        width, height = self.width, self.height
        reach = self.focal * 0.95
        cx, cy = width / 2 - self.camera[0] * 1.6, self.centre_y - self.camera[1] * 1.6
        stretch = 0.018 + 0.22 * self.warp ** 2
        for x, y, z, tint in self.streaks:
            depth = (z - self.travel * 0.42) % 1.0 + 0.03
            far = depth + stretch
            x1, y1 = cx + x * reach / depth * 0.5, cy + y * reach / depth * 0.5
            if not (-4 < x1 < width + 4 and -4 < y1 < height + 4):
                continue
            level = (1.03 - depth) ** 2
            color = heat_color(34 + int(tint * 80))
            self._streak(sky, cx + x * reach / far * 0.5, cy + y * reach / far * 0.5, x1, y1, color, level * 0.8, level * 0.12)

    def _foes(self, fine, board, battle: Battle, light: Light) -> None:
        limits = (self.width, self.height)
        things: List[Tuple[float, object]] = [(foe.z, foe) for foe in battle.foes]
        things += [(shot.z, shot) for shot in battle.shots if shot.kind == "cargo"]
        things += [(drop.z, drop) for drop in battle.drops]
        things.sort(key=lambda item: -item[0])
        time = battle.time
        for z, thing in things:
            if z < 0.4 or z > 104:
                continue
            x, y, near = self.project(thing.x, thing.y, z)    # type: ignore[attr-defined]
            # Haze: distant hulls take on the colour of the gas between you and them.
            fog = max(0.35, 1.0 - max(0.0, z - 30) / 110)
            tint = (fog, fog, fog)
            if isinstance(thing, Foe):
                kind = thing.kind
                model = mesh(kind, thing.ident % 6 if kind == "rock" else 0)
                if kind in ("rock", "crate"):
                    yaw, pitch, roll = thing.phase * 0.9 + thing.seed * 6, thing.phase * 0.7, thing.phase * 0.5
                else:
                    roll = max(-1.1, min(1.1, thing.vx * 0.055))
                    yaw = math.pi + max(-0.9, min(0.9, thing.vx * 0.05)) + (0 if thing.vz <= 14 else math.pi)
                    pitch = max(-0.5, min(0.5, thing.vy * -0.05)) - 0.10
                    if kind in ("mote", "conductor"):
                        roll = thing.phase * (0.9 if kind == "mote" else 0.35)
                    elif kind == "warden":
                        roll = thing.phase * 0.6
                sprite = draw(model, x, y, near * 0.92, yaw, pitch, roll, light, limits, flash=0.85 if thing.flash > 0.03 else 0.0, tint=tint)
                stamp(fine, self.width * 2, sprite)     # type: ignore[arg-type]
                self._engines(board, model, thing, x, y, near, yaw, roll, fog)
                if thing.kind == "lancer" and thing.state == "charge":
                    self._sight(board, thing)
                if thing.kind == "magpie" and thing.state in ("wind", "charge"):
                    tx, ty, scale = self.project(thing.x, thing.y, 0)
                    self._circle(board, tx, ty, 3.1 * scale, 3.1 * scale, ENGINE, 0.5 + 0.5 * math.sin(time * 26), 26, time * 2)
                if battle.shielded(thing) and near * thing.spec.radius > 2:
                    self._circle(board, x, y, near * thing.spec.radius * 1.15, near * thing.spec.radius * 1.15, SHOT_COLORS["slug"], 0.13)
            elif hasattr(thing, "total"):
                stamp(fine, self.width * 2, draw(mesh("crate"), x, y, near, time * 2, time * 1.6, 0, light, limits, tint=tint))     # type: ignore[arg-type]
            else:
                color = {"salvage": ENGINE, "repair": SHIELD, "seeker": SENSOR}[thing.kind]     # type: ignore[attr-defined]
                self._halo(board, x, y, max(1.0, near * 0.8), color, 0.55 + 0.25 * math.sin(time * 9))
                self._dab(board, x, y, pixel(500, 480, 440))

    def _engines(self, board, model, foe: Foe, x: float, y: float, near: float, yaw: float, roll: float, fog: float) -> None:
        if foe.kind in ("rock", "crate"):
            return
        push = 0.55 + min(1.0, abs(foe.vz) * 0.03)
        if foe.state == "exposed":
            push = 2.2 + math.sin(foe.phase * 30) * 0.5
        c, s = math.cos(yaw), math.sin(yaw)
        for ex, ey, ez, size in model.engines:
            px = (ex * c + ez * s) * near * model.size
            depth = ez * c - ex * s
            # Seen from the front the plume is behind the hull, so it is only a rim of light.
            level = push * (1.0 if depth < 0 else 0.45) * fog
            self._halo(board, x + px * math.cos(roll) - ey * near * model.size * math.sin(roll), y + ey * near * model.size + px * math.sin(roll),
                       max(0.6, size * near * model.size * 1.5), model.glow, level)

    def _sight(self, board, foe: Foe) -> None:
        x0, y0, _ = self.project(foe.x, foe.y, foe.z)
        x1, y1, near = self.project(foe.tx, foe.ty, 0.0)
        strength = min(1.0, foe.clock / 1.45)
        color = SHOT_COLORS["slug"]
        steps = 34
        for i in range(steps):
            # Dots along the line, evenly spaced in depth, closing up as the shot nears.
            t = ((i + foe.clock * 9) % steps) / steps
            z = foe.z * (1 - t)
            px, py, _ = self.project(foe.x + (foe.tx - foe.x) * t, foe.y + (foe.ty - foe.y) * t, z)
            self._dab(board, px, py, pixel(*(c * (0.25 + 0.75 * strength) for c in color)))
        self._circle(board, x1, y1, near * (0.85 + 1.6 * (1 - strength)), near * (0.85 + 1.6 * (1 - strength)), color, 0.35 + 0.65 * strength, 18)
        self._halo(board, x0, y0, 1 + 3 * strength, color, 1.4 * strength)

    def _fire(self, board, battle: Battle) -> None:
        for bolt in battle.bolts:
            x1, y1, near = self.project(bolt.x, bolt.y, bolt.z)
            x0, y0, _ = self.project(bolt.x, bolt.y, bolt.z + 5.0 + bolt.z * 0.12)
            level = 1.9 if bolt.critical else 1.25
            self._streak(board, x1, y1, x0, y0, (255, 150, 132) if not bolt.critical else (255, 214, 190), level, level * 0.5)
        for shot in battle.shots:
            if shot.kind in ("cargo", "beam") or shot.left > shot.total * 1.0:
                continue
            x, y, near = self.project(shot.x, shot.y, shot.z)
            color = SHOT_COLORS[shot.kind]
            back = min(1.0, shot.left / shot.total + 0.07)
            bx, by, _ = self.project(shot.sx + (shot.tx - shot.sx) * (1 - back), shot.sy + (shot.ty - shot.sy) * (1 - back), shot.sz * back)
            self._streak(board, bx, by, x, y, color, 1.2, 0.15)
            self._halo(board, x, y, near * (0.36 if shot.kind == "ion" else 0.24), color, 1.5)
            self._dab(board, x, y, pixel(420, 420, 420))
        for seeker in battle.seekers:
            x, y, near = self.project(seeker.x, seeker.y, seeker.z)
            self._halo(board, x, y, max(1.0, near * 0.22), SENSOR, 2.0)
            self._burst(seeker.x, seeker.y, seeker.z, 1, 2, 40, 0.4)

    def _marks(self, fine, battle: Battle) -> None:
        """Landing marks: where each shot will cross the ship's plane, closing as it arrives."""
        warning = battle.warning()
        width, height = self.width * 2, self.height
        ship = battle.ship
        for shot in battle.shots:
            if shot.left > warning or shot.kind == "beam":
                continue
            x, y, near = self.project(shot.tx, shot.ty, 0.0)
            closing = shot.left / warning
            reach = (shot.radius + 1.5 * closing) * near
            danger = (shot.tx - ship.x) ** 2 + (shot.ty - ship.y) ** 2 < (shot.radius + 0.5) ** 2
            level = (0.18 + 0.62 * (1 - closing)) * (1.5 if danger else 0.8)
            color = SHOT_COLORS[shot.kind]
            value = pixel(*(c * level for c in color))
            count = 12 if near < 14 else 20
            for i in range(count):
                angle = i * math.tau / count + closing * 1.5
                px, py = int((x + math.cos(angle) * reach) * 2), int(y + math.sin(angle) * reach)
                if 0 <= px < width and 0 <= py < height:
                    fine[py * width + px] += value
                    if px + 1 < width:
                        fine[py * width + px + 1] += value
        self._sights(fine, battle)

    def _sights(self, fine, battle: Battle) -> None:
        ship, target = battle.ship, battle.target
        if battle.outcome:
            return
        width, height = self.width * 2, self.height
        depth = target.z if target is not None else 46.0
        x, y, near = self.project(ship.x, ship.y, depth)
        self._watch(x, y, max(5.0, target.spec.radius * near * 1.3 if target is not None else 5.0))
        aligned = target is not None and battle.offset < target.spec.radius + 0.85
        color = GUN if aligned else INK
        value = pixel(*(c * (1.25 if aligned else 0.72) for c in color))

        def tick(px: float, py: float, long: int, tall: int) -> None:
            for dy in range(tall):
                for dx in range(long):
                    ix, iy = int(px) + dx, int(py) + dy
                    if 0 <= ix < width and 0 <= iy < height:
                        fine[iy * width + ix] += value

        gap = 3 if aligned else 5
        tick(x * 2 - gap * 2 - 4, y, 5, 1)
        tick(x * 2 + gap * 2 + 1, y, 5, 1)
        tick(x * 2, y - gap - 1, 1, 2)
        tick(x * 2, y + gap, 1, 2)
        tick(x * 2, y, 1, 1)
        if target is not None and battle.lock > 0.02 and ship.seekers > 0:
            tx, ty, scale = self.project(target.x, target.y, target.z)
            reach = max(4.0, target.spec.radius * scale * 1.5) + 7 * (1 - battle.lock)
            lock = pixel(*(c * (1.1 if battle.lock >= 1 else 0.4) for c in SENSOR))
            for sx in (-1, 1):
                for sy in (-1, 1):
                    for i in range(4 if battle.lock >= 1 else 2):
                        for px, py in ((tx * 2 + sx * (reach * 2 - i), ty + sy * reach), (tx * 2 + sx * reach * 2, ty + sy * (reach - i * 0.5))):
                            if 0 <= px < width and 0 <= py < height:
                                fine[int(py) * width + int(px)] += lock

    def _watch(self, x: float, y: float, reach: float) -> None:
        self.focus.append((int(x - reach), int((y - reach) / 2), int(reach * 2) + 1, int(reach) + 1))

    def _ship(self, fine, board, battle: Battle, light: Light, dt: float) -> None:
        ship = battle.ship
        ease = min(1.0, dt * 9)
        self.bank += (max(-0.95, min(0.95, ship.vx * 0.085)) - self.bank) * ease
        self.pitch += (max(-0.4, min(0.4, ship.vy * 0.045)) - self.pitch) * ease
        x, y, near = self.project(ship.x, ship.y, 0.0)
        scale = near * self.ship_scale
        self.focus = []
        self._watch(x, y, scale * 1.35)
        model = mesh(ship.spec.id)
        roll = self.bank
        if ship.dash_time > 0:
            roll += (0.17 - ship.dash_time) / 0.17 * math.tau * (1 if ship.dash_x >= 0 else -1)
            for ghost in range(1, 4):
                self._halo(board, x - ship.dash_x * ghost * near * 0.6, y - ship.dash_y * ghost * near * 0.6, near * 0.6, ENGINE, 0.32 / ghost)
        muzzle = 0.20 if ship.fire_clock > 0.09 and battle.fired else 0.0
        warm = Light(light.direction, light.color, tuple(a + 0.26 for a in light.ambient))    # type: ignore[arg-type]
        sprite = draw(model, x, y, scale * 0.94, self.bank * 0.35, 0.16 + self.pitch, roll, warm, (self.width, self.height),
                      flash=0.7 if self.hurt > 0.72 else muzzle * 0.3)
        stamp(fine, self.width * 2, sprite)     # type: ignore[arg-type]
        push = 0.75 + 0.13 * ship.level(2) + 0.25 * math.sin(battle.time * 41) * 0.4 + (1.3 if ship.dash_time > 0 else 0)
        c, s = math.cos(roll), math.sin(roll)
        for ex, ey, _, size in model.engines:
            px, py = (ex * c - ey * s) * scale * model.size, (ex * s + ey * c) * scale * model.size
            self._halo(board, x + px, y + py + 0.10 * scale, max(1.2, size * scale * 1.05), model.glow, push * 0.62)
            self._dab(board, x + px, y + py + 0.10 * scale, pixel(420, 430, 460))
        if muzzle:
            for side in (-1, 1):
                self._halo(board, x + side * 0.55 * scale, y - 0.1 * scale, 1.6, GUN, 0.8)
        cap = max(1.0, ship.shield_cap())
        if self.hurt > 0.05 and ship.shield > 0:
            self._circle(board, x, y, near * 1.5, near * 1.15, SHIELD, 0.7 * self.hurt, 60)
        elif ship.shield / cap > 0.98 and ship.level(1) >= 3:
            self._circle(board, x, y, near * 1.5, near * 1.15, SHIELD, 0.09, 44, battle.time)
        if ship.overheated:
            self._halo(board, x, y - 0.1 * near, near * 0.9, GUN, 0.35 + 0.2 * math.sin(battle.time * 30))

    def _showcase(self, fine, board, hull: str, light: Light, dt: float) -> None:
        """The chosen hull, turning slowly in front of the title's sky."""
        self.pose += dt * 0.32
        portrait = self.width < self.height * 0.9
        x, y = (self.width * 0.5, self.height * 0.36) if portrait else (self.width * 0.72, self.height * 0.56)
        scale = min(self.width * (0.30 if portrait else 0.15), self.height * 0.30)
        yaw, pitch, roll = 0.65 + math.sin(self.pose) * 0.75, 0.30 + math.sin(self.pose * 0.7) * 0.10, -0.24 + math.sin(self.pose * 0.9) * 0.16
        model = mesh(hull)
        warm = Light(light.direction, light.color, tuple(a + 0.22 for a in light.ambient))    # type: ignore[arg-type]
        stamp(fine, self.width * 2, draw(model, x, y, scale, yaw, pitch, roll, warm, (self.width, self.height)))     # type: ignore[arg-type]

    pose = 0.0

    def _effects(self, board, dt: float, visible: bool) -> None:
        alive = []
        for spark in self.sparks:
            spark[6] -= dt
            if spark[6] <= 0:
                continue
            spark[0] += spark[3] * dt
            spark[1] += spark[4] * dt
            spark[2] += spark[5] * dt
            alive.append(spark)
            if visible and spark[2] > -4:
                left = spark[6] / spark[7]
                x, y, near = self.project(spark[0], spark[1], spark[2])
                if 0 <= x < self.width and 0 <= y < self.height:
                    color = heat_color(int(spark[8] * (0.22 + 0.78 * left)))
                    level = min(1.5, 0.25 + 1.4 * left) * min(1.0, 0.35 + near * 0.12)
                    board[int(y) * self.width + int(x)] += int(color[0] * level) | int(color[1] * level) << 16 | int(color[2] * level) << 32
        self.sparks = alive
        flashes = []
        for flash in self.flashes:
            flash[3] += dt
            if flash[3] < flash[4]:
                flashes.append(flash)
                if visible and flash[3] >= 0:
                    t = flash[3] / flash[4]
                    x, y, near = self.project(flash[0], flash[1], max(-3.0, flash[2]))
                    radius = flash[5] * near * (0.35 + 0.65 * math.sqrt(t))
                    # A fireball is white hot for a moment, then falls through orange to a dull red.
                    self._halo(board, x, y, min(34.0, radius), heat_color(int(16 + 70 * (1 - t) ** 2)), 1.5 * (1 - t) ** 1.6)
        self.flashes = flashes
        rings = []
        for ring in self.rings:
            ring[3] += dt
            if ring[3] < ring[4]:
                rings.append(ring)
                if visible:
                    t = ring[3] / ring[4]
                    x, y, near = self.project(ring[0], ring[1], ring[2])
                    reach = ring[5] * near * (1 - (1 - t) ** 2)
                    if reach < self.width * 1.4:
                        self._circle(board, x, y, reach, reach * 0.92, ring[6], 1.1 * (1 - t) ** 1.5)
        self.rings = rings
        arcs = []
        for arc in self.arcs:
            beam = arc[2] < 0
            arc[2] += dt if not beam else 0.0
            (x0, y0, z0), (x1, y1, z1) = arc[0], arc[1]
            ax, ay, _ = self.project(x0, y0, z0)
            bx, by, _ = self.project(x1, y1, z1)
            if beam:
                for offset in (-1, 0, 1):
                    self._streak(board, ax + offset * 0.4, ay, bx + offset, by, SHOT_COLORS["beam"], 3.0, 1.2)
                arc[2] = 1.0
                continue
            if arc[2] < 0.16:
                arcs.append(arc)
                px, py = ax, ay
                for i in range(1, 6):
                    t = i / 5
                    jitter = 0 if i == 5 else 2.5
                    nx, ny = ax + (bx - ax) * t + self.rng.uniform(-jitter, jitter), ay + (by - ay) * t + self.rng.uniform(-jitter, jitter)
                    self._streak(board, px, py, nx, ny, SHIELD, 1.4, 1.4)
                    px, py = nx, ny
        self.arcs = arcs


def place_for(run: Run) -> Place:
    """The sky over the run's current stop. The world grows as you cross the sector."""
    sector = run.sector
    column = run.node.column if run.node is not None else 0
    return Place(sector.seed, sector.star, sector.nebula, sector.world, min(1.0, 0.15 + 0.2 * column))
