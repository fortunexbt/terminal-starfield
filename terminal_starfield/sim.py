"""One battle, advanced in fixed steps of 1/60 s and reproducible to the last bit.

World units: the ship flies in the plane z = 0 inside |x| <= 7, |y| <= 4.2 (y points down) and
everything hostile is ahead of it at positive z. Hostile shots always travel to a landing point on
the ship's plane, so "where will this hit" is a fact the player can be shown, not a guess.

No drawing, no clock, no libm functions beyond sqrt. See dmath.py for why.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from .content import (
    COOLING, CRITICAL, DASH_TIME, ENGINES, FIRE_RATE, GUNS, HARM, HULLS, KINDS, LOCK_TIME, MAX_PIPS, REGEN_DELAY, SENSORS,
    SHIELD_CAP, SHIELD_REGEN, SHIELDS, SHIP_SPEED, TEMPO, TOUGHNESS, WARNING,
)
from .dmath import TAU, Rng, clamp, cos, length, sin

STEP = 1.0 / 60.0
FIELD_X, FIELD_Y = 7.0, 4.2
SHIP_RADIUS = 0.9
GRAZE_RADIUS = 1.8
SHOT_SPEED = 130.0
AXIS_MAX = 8                 # held steering is quantised to eighths
POINT_SCALE = 32             # pointer targets are quantised to 1/32 of a unit


class Ship:
    """The player's ship and everything bolted onto it. Survives from battle to battle."""

    def __init__(self, hull_id: str) -> None:
        spec = self.spec = HULLS[hull_id]
        self.modules: Dict[str, int] = {}
        self.max_hull = self.hull = float(spec.hull)
        self.base_shield = float(spec.shield)
        self.shield = float(spec.shield)
        self.pips = list(spec.pips)
        self.seekers = spec.seekers
        self.damage_scale = 1.0
        self.cooling_scale = 1.0
        self.second_wind = False
        self.reset()

    def reset(self) -> None:
        """Between battles: guns cold, field up, nothing in flight."""
        self.x = self.y = self.vx = self.vy = 0.0
        self.shorted = [0.0, 0.0, 0.0, 0.0]     # seconds until each system gets a pip back
        self.transit: List[List[float]] = []    # [system, seconds] for pips on their way
        self.heat = 0.0
        self.overheated = False
        self.fire_clock = 0.0
        self.nova = 0.0
        self.dash_ready = 1.0
        self.dash_time = 0.0
        self.dash_x = self.dash_y = 0.0
        self.safe_time = 0.0
        self.regen_delay = 0.0
        self.shield = self.shield_cap()

    def level(self, system: int) -> int:
        """Pips doing work in a system right now."""
        pips = self.pips[system] - (1 if self.shorted[system] > 0 else 0)
        if pips >= MAX_PIPS and "overdrive" in self.modules:
            return MAX_PIPS + 1
        return pips if pips > 0 else 0

    def has(self, module: str) -> int:
        return self.modules.get(module, 0)

    def shield_cap(self) -> float:
        return (self.base_shield + 18.0 * self.has("field")) * SHIELD_CAP[self.level(SHIELDS)]

    @property
    def reactor(self) -> int:
        return sum(self.pips) + len(self.transit)


class Foe:
    __slots__ = ("kind", "spec", "x", "y", "z", "vx", "vy", "vz", "hp", "max_hp", "state", "clock", "fire", "burst",
                 "phase", "squad", "slot", "aimed", "flash", "paint", "tx", "ty", "seed", "parent", "stage", "cargo",
                 "turn", "roll", "ident", "beat")

    def __init__(self, kind: str, x: float, y: float, z: float, hp: float, ident: int) -> None:
        self.kind, self.spec = kind, KINDS[kind]
        self.x, self.y, self.z = x, y, z
        self.vx = self.vy = self.vz = 0.0
        self.hp = self.max_hp = hp
        self.state, self.clock, self.fire, self.burst = "in", 0.0, 1.0, 0
        self.phase = 0.0
        self.squad: Optional[Squad] = None
        self.slot = 0
        self.aimed = self.flash = self.paint = 0.0
        self.tx = self.ty = 0.0
        self.seed = 0.0
        self.parent: Optional[Foe] = None
        self.stage = 1
        self.cargo = 0
        self.turn = self.roll = 0.0
        self.ident = ident
        self.beat = 0


class Squad:
    """Ships that act together: a Line formation or a Choir ring."""

    __slots__ = ("kind", "x", "y", "z", "phase", "fire", "size", "volley")

    def __init__(self, kind: str, x: float, y: float, z: float, phase: float) -> None:
        self.kind, self.x, self.y, self.z, self.phase = kind, x, y, z, phase
        self.fire, self.size, self.volley = 2.2, 0, 0


class Shot:
    """A hostile shot. It lands on (tx, ty) when `left` reaches zero."""

    __slots__ = ("kind", "x", "y", "z", "tx", "ty", "left", "total", "sx", "sy", "sz", "damage", "radius", "hp", "ident")

    def __init__(self, kind: str, x: float, y: float, z: float, tx: float, ty: float, time: float, damage: float, radius: float,
                 ident: int) -> None:
        self.kind, self.ident = kind, ident
        self.x = self.sx = x
        self.y = self.sy = y
        self.z = self.sz = z
        self.tx, self.ty, self.left, self.total = tx, ty, time, time
        self.damage, self.radius = damage, radius
        self.hp = 3.0 if kind == "cargo" else 0.0


class Bolt:
    __slots__ = ("x", "y", "z", "vx", "vy", "damage", "pierce", "struck", "critical")

    def __init__(self, x: float, y: float, vx: float, vy: float, damage: float, pierce: int, critical: bool) -> None:
        self.x, self.y, self.z, self.vx, self.vy = x, y, 0.8, vx, vy
        self.damage, self.pierce, self.critical = damage, pierce, critical
        self.struck: List[int] = []


class Seeker:
    __slots__ = ("x", "y", "z", "vx", "vy", "target", "left")

    def __init__(self, x: float, y: float, vx: float, vy: float, target: Foe) -> None:
        self.x, self.y, self.z, self.vx, self.vy, self.target, self.left = x, y, 0.6, vx, vy, target, 3.0


class Drop:
    __slots__ = ("kind", "x", "y", "z", "value", "taken")

    def __init__(self, kind: str, x: float, y: float, z: float, value: int) -> None:
        self.kind, self.x, self.y, self.z, self.value = kind, x, y, z, value
        self.taken: Optional[Foe] = None


Wave = Sequence[Tuple[str, int]]


class Battle:
    """A fight, a debris field or a boss. `outcome` becomes "won" or "lost"."""

    def __init__(self, ship: Ship, waves: Sequence[Wave], seed: int, sector: int = 0, depth: int = 0,
                 salvage_scale: float = 1.0, boss_scale: float = 1.0, field: bool = False) -> None:
        self.ship, self.waves, self.rng = ship, list(waves), Rng(seed)
        self.sector, self.depth, self.salvage_scale = sector, depth, salvage_scale
        toughness = TOUGHNESS[min(sector, 5)] + max(0, sector - 5) * 0.5
        self.toughness = toughness * (1.15 if depth >= 1 else 1.0)
        self.boss_scale = boss_scale
        self.tempo = TEMPO[min(sector, 5)]
        self.harm = HARM[min(sector, 5)] + max(0, sector - 5) * 0.4
        self.warning_scale = 0.8 if depth >= 2 else 1.0
        self.field = field
        self.foes: List[Foe] = []
        self.shots: List[Shot] = []
        self.bolts: List[Bolt] = []
        self.seekers: List[Seeker] = []
        self.drops: List[Drop] = []
        self.events: List[tuple] = []
        self.wave = 0
        self.wave_clock = 0.8
        self.pending: List[Tuple[float, str, Optional[Squad], int]] = []
        self.ticks = 0
        self.time = 0.0
        self.outcome = ""
        self.end_clock = 0.0
        self.target: Optional[Foe] = None
        self.offset = 99.0
        self.lock = 0.0
        self.axis_x = self.axis_y = 0
        self.point: Optional[Tuple[float, float]] = None
        self.firing = False
        self.auto_fire = False
        self.chain = 0
        self.echo_clock = 0.0
        self._idents = 0
        # Results the run reads afterwards
        self.score = self.salvage = self.kills = self.best_chain = self.grazes = 0
        self.fired = self.hits = self.reroutes = 0
        self.damage_taken = 0.0
        for _ in range(ship.has("forge") * 2):
            ship.seekers = min(12, ship.seekers + 1)

    # Commands

    def steer(self, x: int, y: int) -> None:
        self.axis_x, self.axis_y = max(-AXIS_MAX, min(AXIS_MAX, x)), max(-AXIS_MAX, min(AXIS_MAX, y))
        self.point = None

    def fly_to(self, x: int, y: int) -> None:
        self.axis_x = self.axis_y = 0
        self.point = (clamp(x / POINT_SCALE, -FIELD_X, FIELD_X), clamp(y / POINT_SCALE, -FIELD_Y, FIELD_Y))

    def route(self, system: int) -> bool:
        """Move one pip into a system from the fullest of the others."""
        ship = self.ship
        moving = sum(1 for pip in ship.transit if pip[0] == system)
        if ship.pips[system] + moving >= MAX_PIPS:
            return False
        donors = [s for s in range(4) if s != system and ship.pips[s] > 0]
        if not donors:
            return False
        donor = max(donors, key=lambda s: (ship.pips[s], s))
        ship.pips[donor] -= 1
        if ship.spec.id == "vanguard":
            ship.pips[system] += 1
        else:
            ship.transit.append([system, 0.45])
        self.reroutes += 1
        self.events.append(("route", system, donor))
        return True

    def balance(self) -> None:
        ship = self.ship
        total = ship.reactor
        ship.transit.clear()
        ship.pips = [total // 4 + (1 if s in (GUNS, SHIELDS, ENGINES)[:total % 4] else 0) for s in range(4)]
        self.reroutes += 1
        self.events.append(("route", -1, -1))

    def dash(self, x: int, y: int) -> bool:
        ship = self.ship
        if DASH_TIME[ship.level(ENGINES)] <= 0 or ship.dash_ready < 1.0 or ship.dash_time > 0 or self.outcome:
            return False
        if not (x or y):
            if self.point is not None:
                x, y = self.point[0] - ship.x, self.point[1] - ship.y
            if abs(x) + abs(y) < 0.4:
                x, y = (1.0 if ship.vx >= 0 else -1.0), 0.0
            if abs(ship.vx) + abs(ship.vy) > 2.0:
                x, y = ship.vx, ship.vy
        size = length(x, y)
        ship.dash_x, ship.dash_y = x / size, y / size
        ship.dash_time, ship.dash_ready = 0.17, 0.0
        ship.safe_time = max(ship.safe_time, 0.30)
        if ship.has("afterburn"):
            ship.heat = max(0.0, ship.heat - 45.0)
        if ship.spec.id == "wraith":
            ship.fire_clock = 0.0
            self._fire(free=True)
        self.events.append(("dash", ship.x, ship.y, ship.dash_x))
        return True

    def launch(self) -> bool:
        ship = self.ship
        if ship.seekers <= 0 or self.target is None or self.lock < 1.0 or self.outcome:
            self.events.append(("denied",))
            return False
        ship.seekers -= 1
        self.lock = 0.35
        for side in ((-1, 1) if ship.has("rack") else (1 if self.ticks % 2 else -1,)):
            self.seekers.append(Seeker(ship.x + side * 0.6, ship.y, side * 7.0, 3.0, self.target))
        self.events.append(("launch", ship.x, ship.y))
        return True

    def nova(self) -> bool:
        ship = self.ship
        if ship.nova < 100.0 or self.outcome:
            self.events.append(("denied",))
            return False
        ship.nova = 0.0
        self._nova(ship.spec.nova)
        if ship.spec.id == "aegis":
            ship.shield = min(ship.shield_cap(), ship.shield + 20.0)
        if ship.has("echo"):
            self.echo_clock = 0.6
        return True

    def _nova(self, damage: float) -> None:
        ship = self.ship
        self.events.append(("nova", ship.x, ship.y))
        self.shots = [shot for shot in self.shots if shot.z > 62.0]
        for foe in list(self.foes):
            if foe.z < 62.0:
                self._hurt(foe, damage, foe.x, foe.y, False)

    # Stepping

    def step(self) -> None:
        if self.outcome:
            self.end_clock += STEP
            self._coast()
            return
        dt = STEP
        self.ticks += 1
        self.time = self.ticks * dt
        if len(self.events) > 600:
            del self.events[:300]
        self._power(dt)
        self._fly(dt)
        self._spawn(dt)
        for foe in self.foes:
            foe.flash = foe.flash - dt if foe.flash > dt else 0.0
            if foe.paint > 0:
                foe.paint -= dt
        self._move_squads(dt)
        for foe in list(self.foes):
            BEHAVIOUR[foe.kind](self, foe, dt)
        self._aim(dt)
        self._guns(dt)
        self._move_bolts(dt)
        self._move_seekers(dt)
        self._move_shots(dt)
        self._move_drops(dt)
        if self.echo_clock > 0:
            self.echo_clock -= dt
            if self.echo_clock <= 0:
                self._nova(self.ship.spec.nova * 0.5)
        if not self.outcome and not self.foes and not self.pending and self.wave >= len(self.waves) and not self.shots:
            for drop in self.drops:
                self._collect(drop)
            self.drops.clear()
            self.outcome = "won"
            self.events.append(("won",))

    def _coast(self) -> None:
        """After the last shot the scene keeps moving for the camera, but nothing can change."""
        ship = self.ship
        if self.outcome == "won":
            ship.x += (0.0 - ship.x) * 0.02
            ship.y += (0.0 - ship.y) * 0.02

    def _power(self, dt: float) -> None:
        ship = self.ship
        for system in range(4):
            if ship.shorted[system] > 0:
                ship.shorted[system] -= dt * (2.0 if ship.has("control") else 1.0)
                if ship.shorted[system] <= 0:
                    self.events.append(("restored", system))
        if ship.transit:
            for pip in ship.transit:
                pip[1] -= dt
            for pip in [p for p in ship.transit if p[1] <= 0]:
                ship.transit.remove(pip)
                ship.pips[int(pip[0])] += 1
        cool = 27.0 * COOLING[ship.level(GUNS)] * (1.0 + 0.30 * ship.has("plumbing")) * ship.cooling_scale
        ship.heat = max(0.0, ship.heat - cool * dt)
        if ship.overheated and ship.heat < 45.0:
            ship.overheated = False
            self.events.append(("cooled",))
        cap = ship.shield_cap()
        if ship.shield > cap:
            ship.shield = max(cap, ship.shield - 9.0 * dt)
        ship.regen_delay = max(0.0, ship.regen_delay - dt)
        if ship.regen_delay <= 0 and ship.shield < cap:
            ship.shield = min(cap, ship.shield + SHIELD_REGEN[ship.level(SHIELDS)] * dt)
        recharge = DASH_TIME[ship.level(ENGINES)]
        if recharge > 0 and ship.dash_ready < 1.0:
            ship.dash_ready = min(1.0, ship.dash_ready + dt / recharge)
        ship.nova = min(100.0, ship.nova + 0.9 * dt)
        ship.safe_time = max(0.0, ship.safe_time - dt)

    def _fly(self, dt: float) -> None:
        ship = self.ship
        speed = SHIP_SPEED[ship.level(ENGINES)]
        if self.point is not None:
            dx, dy = self.point[0] - ship.x, self.point[1] - ship.y
            distance = length(dx, dy)
            # Ease in over the last stretch so the ship settles on the pointer.
            wanted = min(speed, distance * 9.0)
            gx, gy = (dx / distance * wanted, dy / distance * wanted) if distance > 1e-6 else (0.0, 0.0)
        else:
            ax, ay = self.axis_x / AXIS_MAX, self.axis_y / AXIS_MAX
            size = length(ax, ay)
            if size > 1.0:
                ax, ay = ax / size, ay / size
            gx, gy = ax * speed, ay * speed
        grip = 0.24 if gx or gy else 0.13
        ship.vx += (gx - ship.vx) * grip
        ship.vy += (gy - ship.vy) * grip
        if ship.dash_time > 0:
            ship.dash_time -= dt
            ship.x += ship.dash_x * 24.0 * dt
            ship.y += ship.dash_y * 24.0 * dt
            if ship.has("ram"):
                for foe in list(self.foes):
                    if foe.z < 14.0 and length(foe.x - ship.x, foe.y - ship.y) < foe.spec.radius + 1.6:
                        ship.dash_ready = 1.0
                        self._hurt(foe, 8.0, foe.x, foe.y, True)
        ship.x += ship.vx * dt
        ship.y += ship.vy * dt
        if abs(ship.x) > FIELD_X:
            ship.x, ship.vx = clamp(ship.x, -FIELD_X, FIELD_X), 0.0
        if abs(ship.y) > FIELD_Y:
            ship.y, ship.vy = clamp(ship.y, -FIELD_Y, FIELD_Y), 0.0

    # Arrivals

    def _spawn(self, dt: float) -> None:
        if self.pending:
            later = []
            for delay, kind, squad, slot in self.pending:
                if delay - dt <= 0:
                    self._arrive(kind, squad, slot)
                else:
                    later.append((delay - dt, kind, squad, slot))
            self.pending = later
        if self.wave >= len(self.waves):
            return
        self.wave_clock -= dt
        alive = sum(1 for foe in self.foes if foe.kind != "rock")
        if self.wave_clock <= 0 or (self.wave > 0 and alive <= 1 and not self.pending and self.wave_clock < 24.0):
            self._begin(self.waves[self.wave])
            self.wave += 1
            self.wave_clock = 27.0

    def _begin(self, wave: Wave) -> None:
        rng = self.rng
        squad: Optional[Squad] = None
        delay = 0.0
        slot = 0
        for kind, count in wave:
            faction = KINDS[kind].faction
            if faction == "line" and KINDS[kind].cost:
                if squad is None:
                    squad = Squad("line", rng.between(-2.5, 2.5), rng.between(-1.5, 0.6), 88.0, rng.between(0, TAU))
            elif kind == "mote":
                squad = Squad("ring", rng.between(-3, 3), rng.between(-1.2, 1.2), 88.0, rng.between(0, TAU))
                slot = 0
            for _ in range(count):
                member = squad if faction == "line" or kind == "mote" else None
                self.pending.append((0.01 + delay, kind, member, slot))
                if member:
                    member.size += 1
                    slot += 1
                    delay += 0.10
                else:
                    delay += (rng.between(0.5, 1.5) if self.field else rng.between(0.35, 0.9))
        self.events.append(("wave", self.wave + 1, len(self.waves)))

    def _arrive(self, kind: str, squad: Optional[Squad], slot: int) -> Foe:
        rng = self.rng
        spec = KINDS[kind]
        self._idents += 1
        side = -1.0 if rng.chance(0.5) else 1.0
        scale = self.toughness * (self.boss_scale if spec.cost == 0 else 1.0)
        if kind == "rock":
            foe = Foe(kind, rng.between(-8, 8), rng.between(-4.6, 4.6), 95.0, spec.hp * scale, self._idents)
            # Half of the rocks are thrown at where the ship is.
            if rng.chance(0.55):
                foe.x, foe.y = self.ship.x + rng.between(-1.2, 1.2), self.ship.y + rng.between(-1, 1)
            foe.vz = -spec.speed * rng.between(0.9, 1.5) * (1 + 0.08 * self.sector)
        elif kind == "crate":
            foe = Foe(kind, rng.between(-6, 6), rng.between(-3.2, 3.2), 92.0, spec.hp, self._idents)
            foe.vz = -spec.speed
        elif spec.cost == 0:
            foe = Foe(kind, 0.0, -1.0, 110.0, spec.hp * scale, self._idents)
        else:
            foe = Foe(kind, side * rng.between(8, 13), rng.between(-6, 3), 92.0, spec.hp * scale, self._idents)
        foe.squad, foe.slot = squad, slot
        foe.phase = rng.between(0, TAU)
        foe.seed = rng.random()
        foe.fire = rng.between(0.8, 2.4)
        self.foes.append(foe)
        self.events.append(("arrive", foe.kind))
        if kind == "succession":
            for x in (-1, 1):
                self._idents += 1
                node = Foe("node", x * 6.0, -1.0, 110.0, KINDS["node"].hp * scale, self._idents)
                node.parent, node.slot, node.seed, node.phase = foe, x, foe.seed, foe.phase
                self.foes.append(node)
        return foe

    # Hostile fire

    def _shoot(self, foe: Foe, tx: float, ty: float, speed: float, damage: float, kind: str = "bolt", radius: float = SHIP_RADIUS,
               delay: float = 0.0) -> None:
        time = max(0.42, foe.z / speed) + delay
        self._idents += 1
        self.shots.append(Shot(kind, foe.x, foe.y, foe.z, clamp(tx, -8.6, 8.6), clamp(ty, -5.4, 5.4), time, damage, radius, self._idents))
        self.events.append(("shot", kind, foe.x, foe.y, foe.z))

    def _lead(self, foe: Foe, speed: float) -> Tuple[float, float]:
        """Where the ship will be when a shot arrives, if it holds its course."""
        ship, time = self.ship, max(0.42, foe.z / speed)
        return (clamp(ship.x + ship.vx * time, -FIELD_X, FIELD_X), clamp(ship.y + ship.vy * time, -FIELD_Y, FIELD_Y))

    def warning(self) -> float:
        return WARNING[self.ship.level(SENSORS)] * self.warning_scale

    def marks(self) -> List[Shot]:
        """Landing marks the sensors can show right now."""
        seen = self.warning()
        return [shot for shot in self.shots if shot.left <= seen]

    def _move_squads(self, dt: float) -> None:
        squads: List[Squad] = []
        for foe in self.foes:
            if foe.squad is not None and foe.squad not in squads:
                squads.append(foe.squad)
        for squad in squads:
            squad.phase += dt
            goal = 46.0 if squad.kind == "line" else 38.0
            squad.z += (goal - squad.z) * 0.012
            squad.x += sin(squad.phase * 0.5) * 1.3 * dt
            squad.y += cos(squad.phase * 0.37) * 0.6 * dt
            squad.x, squad.y = clamp(squad.x, -4.0, 4.0), clamp(squad.y, -2.0, 1.4)
            if squad.kind == "line" and squad.z < 60.0:
                squad.fire -= dt * self.tempo
                if squad.fire <= 0:
                    self._volley(squad)

    def _volley(self, squad: Squad) -> None:
        """Every Lineman fires at once: a wall across the ship's position with one gap in it."""
        shooters = [foe for foe in self.foes if foe.squad is squad and foe.kind == "lineman" and foe.z < 70]
        squad.fire = 2.5
        if not shooters:
            return
        squad.volley += 1
        ship, count = self.ship, min(6, len(shooters) + 2)
        upright = squad.volley % 3 == 0
        gap = self.rng.below(count)
        spacing = 1.75 if upright else 2.1
        for index in range(count):
            if index == gap:
                continue
            shooter = shooters[index % len(shooters)]
            along = (index - (count - 1) / 2.0) * spacing
            tx, ty = (ship.x, ship.y + along) if upright else (ship.x + along, ship.y)
            self._shoot(shooter, tx, ty, 42.0, 9.0, "slug")

    def _move_shots(self, dt: float) -> None:
        ship = self.ship
        flying, landed = [], []
        for shot in self.shots:
            shot.left -= dt
            if shot.kind == "ion" and shot.left > 0.45:
                # Ion shots bend toward the ship until the last half second.
                pull = 1.7 * dt
                shot.tx += clamp(ship.x - shot.tx, -pull, pull)
                shot.ty += clamp(ship.y - shot.ty, -pull, pull)
            if shot.left <= 0:
                landed.append(shot)
                continue
            share = 1.0 - shot.left / shot.total
            shot.x = shot.sx + (shot.tx - shot.sx) * share
            shot.y = shot.sy + (shot.ty - shot.sy) * share
            shot.z = shot.sz * (1.0 - share)
            flying.append(shot)
        # Resolve hits after the list is settled: a strike can set off a nova that clears it.
        self.shots = flying
        for shot in landed:
            if self.outcome:
                break
            distance = length(shot.tx - ship.x, shot.ty - ship.y)
            if distance < shot.radius:
                self._strike(shot)
            elif distance < shot.radius + GRAZE_RADIUS - SHIP_RADIUS and shot.kind != "beam":
                self._graze(shot)

    def _graze(self, shot: Shot) -> None:
        ship = self.ship
        self.grazes += 1
        self.score += 15
        slip = ship.has("slipstream")
        ship.nova = min(100.0, ship.nova + 5.0 * (1.6 if slip else 1.0) * (1.0 + 0.4 * ship.has("bank")))
        if slip:
            ship.dash_ready = 1.0
        if ship.has("static") and self.foes:
            foe = min(self.foes, key=lambda f: f.z)
            self.events.append(("arc", ship.x, ship.y, 0.5, foe.x, foe.y, foe.z))
            self._hurt(foe, 1.5, foe.x, foe.y, False)
        self.events.append(("graze", shot.tx, shot.ty))

    def _strike(self, shot: Shot) -> None:
        ship = self.ship
        if ship.safe_time > 0:
            return
        self.damage(shot.damage, shot.kind)
        if shot.kind == "ion":
            system = max(range(4), key=lambda s: (ship.pips[s] - (9 if ship.shorted[s] > 0 else 0), -s))
            if ship.shorted[system] <= 0:
                ship.shorted[system] = 7.0
                self.events.append(("shorted", system))

    def damage(self, amount: float, kind: str) -> None:
        ship = self.ship
        amount *= self.harm
        ship.regen_delay = REGEN_DELAY
        ship.safe_time = max(ship.safe_time, 0.22)
        self.damage_taken += amount
        soaked = min(ship.shield, amount)
        broke = soaked < amount and ship.shield > 0
        ship.shield -= soaked
        through = amount - soaked
        self.events.append(("hurt", kind, soaked, through))
        if broke and ship.has("recoil"):
            self._nova(ship.spec.nova * 0.6)
        if through > 0:
            self.chain = 0
            ship.hull -= through
            if ship.hull <= 0:
                if ship.second_wind:
                    ship.second_wind = False
                    ship.hull, ship.safe_time = 25.0, 1.5
                    self._nova(ship.spec.nova)
                    return
                ship.hull = 0.0
                self.outcome = "lost"
                self.events.append(("lost", ship.x, ship.y))

    # The player's fire

    def _aim(self, dt: float) -> None:
        ship = self.ship
        best, best_score, previous = None, 1e9, self.target
        for foe in self.foes:
            if foe.z < 3.0 or foe.z > 86.0:
                continue
            offset = length(foe.x - ship.x, foe.y - ship.y)
            score = offset + foe.z * 0.02 - (0.7 if foe is previous else 0.0) + (3.0 if foe.kind in ("rock", "crate") else 0.0)
            if score < best_score:
                best, best_score = foe, score
        self.target = best
        self.offset = length(best.x - ship.x, best.y - ship.y) if best is not None else 99.0
        lock_time = LOCK_TIME[ship.level(SENSORS)]
        if best is None or lock_time <= 0 or self.offset > 5.0 or best.kind == "rock":
            self.lock = max(0.0, self.lock - dt * 2.0)
        else:
            if best is not previous:
                self.lock = 0.0
            self.lock = min(1.0, self.lock + dt / lock_time)
        for foe in self.foes:
            foe.aimed = foe.aimed + dt if foe is best and self.offset < foe.spec.radius + 0.5 else 0.0

    def _guns(self, dt: float) -> None:
        ship = self.ship
        ship.fire_clock -= dt
        wants = self.firing or (self.auto_fire and ship.heat < 86.0 and self.target is not None
                                and self.offset < self.target.spec.radius + 0.95)
        if wants and ship.fire_clock <= 0 and not ship.overheated:
            self._fire()

    def _fire(self, free: bool = False) -> None:
        ship, target = self.ship, self.target
        spec = ship.spec
        lanes = 1 + ship.has("prism")
        damage = spec.damage * ship.damage_scale * (1.0 + 0.30 * ship.has("lens"))
        for _ in range(ship.has("prism")):
            damage *= 0.78
        if ship.has("burnin") and ship.heat > 50.0:
            damage *= 1.45
        # The guns converge on a target close to the sight. They never bend further than that.
        assist = target is not None and self.offset < target.spec.radius + 0.85
        critical = assist and target is not None and self.offset < target.spec.radius * 0.42
        flight = max(0.05, (target.z - 0.8) / SHOT_SPEED) if target is not None else 1.0
        for lane in range(lanes):
            shift = (lane - (lanes - 1) / 2.0) * 0.55
            vx = vy = 0.0
            if assist and target is not None:
                vx = (target.x + target.vx * flight - ship.x) / flight
                vy = (target.y + target.vy * flight - ship.y) / flight
            self.bolts.append(Bolt(ship.x + shift, ship.y, vx, vy, damage, ship.has("phase"), critical))
        self.fired += lanes
        ship.fire_clock = spec.interval / FIRE_RATE[ship.level(GUNS)]
        if not free:
            ship.heat += spec.heat * (1.0 + 0.12 * ship.has("lens"))
            if ship.heat >= 100.0:
                ship.heat, ship.overheated = 100.0, True
                self.events.append(("overheat",))
                if ship.has("vent"):
                    self.shots = [shot for shot in self.shots if shot.z > 40.0]
                    self.events.append(("vent", ship.x, ship.y))
        self.events.append(("fire", ship.x, ship.y, lanes))

    def _move_bolts(self, dt: float) -> None:
        if not self.bolts:
            return
        kept = []
        for bolt in self.bolts:
            before = bolt.z
            bolt.z += SHOT_SPEED * dt
            bolt.x += bolt.vx * dt
            bolt.y += bolt.vy * dt
            spent = False
            for foe in list(self.foes):
                # Closing speed is added so a fast diver cannot step over a bolt between ticks.
                if before - 0.6 <= foe.z - foe.vz * dt and foe.z <= bolt.z + 0.6 and foe.ident not in bolt.struck:
                    reach = foe.spec.radius
                    dx, dy = bolt.x - foe.x, bolt.y - foe.y
                    if dx * dx + dy * dy < reach * reach:
                        bolt.struck.append(foe.ident)
                        self.hits += len(bolt.struck) == 1
                        damage = bolt.damage * (CRITICAL[self.ship.level(SENSORS)] if bolt.critical else 1.0)
                        self._hurt(foe, damage, bolt.x, bolt.y, bolt.critical)
                        if len(bolt.struck) > bolt.pierce:
                            spent = True
                            break
            if not spent:
                for shot in self.shots:
                    if shot.kind == "cargo" and before - 1 <= shot.z <= bolt.z + 1 and length(bolt.x - shot.x, bolt.y - shot.y) < 1.4:
                        shot.hp -= bolt.damage
                        spent = True
                        if shot.hp <= 0:
                            self.shots.remove(shot)
                            self.events.append(("kill", "crate", shot.x, shot.y, shot.z, 1.2))
                        break
            if not spent and bolt.z < 98.0:
                kept.append(bolt)
        self.bolts = kept

    def _move_seekers(self, dt: float) -> None:
        kept = []
        for seeker in self.seekers:
            seeker.left -= dt
            target = seeker.target
            if target not in self.foes:
                near = [foe for foe in self.foes if foe.z > seeker.z and foe.kind != "rock"]
                if not near:
                    continue
                target = seeker.target = min(near, key=lambda f: length(f.x - seeker.x, f.y - seeker.y))
            seeker.z += 46.0 * dt
            time = max(0.05, (target.z - seeker.z) / 46.0)
            turn = 0.10
            seeker.vx += ((target.x - seeker.x) / time - seeker.vx) * turn
            seeker.vy += ((target.y - seeker.y) / time - seeker.vy) * turn
            seeker.x += seeker.vx * dt
            seeker.y += seeker.vy * dt
            if seeker.z >= target.z - 0.8:
                if length(seeker.x - target.x, seeker.y - target.y) < target.spec.radius + 1.4:
                    self.events.append(("burst", seeker.x, seeker.y, target.z))
                    self._hurt(target, 9.0, target.x, target.y, True)
                    if self.ship.has("paint"):
                        target.paint = 4.0
                    for foe in list(self.foes):
                        if foe is not target and abs(foe.z - target.z) < 5 and length(foe.x - target.x, foe.y - target.y) < 3.0:
                            self._hurt(foe, 3.0, foe.x, foe.y, False)
                continue
            if seeker.left > 0:
                kept.append(seeker)
        self.seekers = kept

    def shielded(self, foe: Foe) -> bool:
        """A Line ship is covered while a Warden in its formation lives. A core is sealed by its nodes."""
        if foe.kind == "succession":
            return any(other.parent is foe for other in self.foes)
        return (foe.squad is not None and foe.squad.kind == "line" and foe.kind != "warden"
                and any(other.kind == "warden" and other.squad is foe.squad for other in self.foes))

    def _hurt(self, foe: Foe, amount: float, x: float, y: float, critical: bool) -> None:
        if foe.hp <= 0:
            return
        if foe.paint > 0:
            amount *= 1.6
        if foe.state == "exposed":
            amount *= 1.8
        blocked = self.shielded(foe)
        if blocked:
            amount *= 0.0 if foe.kind == "succession" else 0.22
        foe.hp -= amount
        foe.flash = 0.09
        self.events.append(("block" if blocked else "hit", x, y, foe.z, critical))
        if foe.hp <= 0:
            self._kill(foe)

    def _kill(self, foe: Foe) -> None:
        if foe not in self.foes:
            return
        self.foes.remove(foe)
        ship, spec = self.ship, foe.spec
        self.events.append(("kill", foe.kind, foe.x, foe.y, foe.z, spec.radius))
        boss = spec.cost == 0 and foe.kind != "node"
        if spec.faction != "none":
            self.kills += 1
            self.chain += 1
            self.best_chain = max(self.best_chain, self.chain)
            ship.shield = min(ship.shield_cap(), ship.shield + 4.0 * ship.has("siphon"))
        self.score += spec.score * self.multiplier
        ship.nova = min(100.0, ship.nova + (3.0 + spec.cost * 1.6) * (1.0 + 0.4 * ship.has("bank")))
        if ship.has("arsonist") and (ship.overheated or ship.heat > 80.0):
            self.events.append(("burst", foe.x, foe.y, foe.z))
            for other in list(self.foes):
                if abs(other.z - foe.z) < 9 and length(other.x - foe.x, other.y - foe.y) < 4.5:
                    self._hurt(other, 4.0, other.x, other.y, False)
        if foe.kind == "mote":
            near = [f for f in self.foes if f.kind == "mote" and abs(f.z - foe.z) < 9 and length(f.x - foe.x, f.y - foe.y) < 5.5]
            if near:
                other = min(near, key=lambda f: length(f.x - foe.x, f.y - foe.y))
                self.events.append(("arc", foe.x, foe.y, foe.z, other.x, other.y, other.z))
                self._hurt(other, 1.4 * self.toughness, other.x, other.y, False)
        if boss:
            for other in list(self.foes):
                if other.kind != "rock":
                    self._kill(other)
            self.shots.clear()
            self.pending.clear()
            return
        value = foe.cargo * 2 if foe.cargo else 0
        chance = {"crate": 1.0, "rock": 0.22, "bruiser": 0.85, "warden": 0.7, "mirror": 0.8}.get(foe.kind, 0.34)
        if not value and self.rng.chance(chance):
            roll = self.rng.random()
            if roll < 0.10:
                self.drops.append(Drop("repair", foe.x, foe.y, foe.z, 8))
                return
            if roll < 0.19:
                self.drops.append(Drop("seeker", foe.x, foe.y, foe.z, 1))
                return
            value = 3 + spec.cost // 2 + self.rng.below(3)
        if value:
            self.drops.append(Drop("salvage", foe.x, foe.y, foe.z, value))

    @property
    def multiplier(self) -> int:
        return min(5, 1 + self.chain // 4)

    def _move_drops(self, dt: float) -> None:
        ship = self.ship
        for drop in list(self.drops):
            if drop.taken is not None:
                if drop.taken not in self.foes:
                    drop.taken = None
                continue
            drop.z -= 13.0 * dt
            pull = 2.6 * dt
            if drop.z < 26.0:
                drop.x += clamp(ship.x - drop.x, -pull, pull)
                drop.y += clamp(ship.y - drop.y, -pull, pull)
            if drop.z <= 0.0:
                if length(drop.x - ship.x, drop.y - ship.y) < 2.3:
                    self._collect(drop)
                self.drops.remove(drop)

    def _collect(self, drop: Drop) -> None:
        ship = self.ship
        if drop.kind == "salvage":
            self.salvage += round(drop.value * self.salvage_scale * (1.0 + 0.35 * ship.has("rig")))
            self.score += 25
        elif drop.kind == "repair":
            ship.hull = min(ship.max_hull, ship.hull + drop.value)
        else:
            ship.seekers = min(12, ship.seekers + drop.value)
        self.events.append(("take", drop.kind, drop.value))

    def signature(self) -> Tuple[float, ...]:
        """Enough state to prove that two machines agree."""
        ship = self.ship
        return (self.ticks, ship.x, ship.y, ship.hull, ship.shield, ship.heat, self.score, len(self.foes), len(self.shots),
                sum(foe.x + foe.y + foe.z + foe.hp for foe in self.foes))


# Behaviours

def _approach(foe: Foe, x: float, y: float, z: float, speed: float, dt: float, grip: float = 0.07) -> None:
    """Accelerate toward a point, limited to a speed."""
    dx, dy, dz = x - foe.x, y - foe.y, z - foe.z
    flat = length(dx, dy)
    distance = length(flat, dz)
    if distance > 1e-6:
        wanted = min(speed, distance * 3.0) / distance
        foe.vx += (dx * wanted - foe.vx) * grip
        foe.vy += (dy * wanted - foe.vy) * grip
        foe.vz += (dz * wanted - foe.vz) * grip
    foe.x += foe.vx * dt
    foe.y += foe.vy * dt
    foe.z += foe.vz * dt


def _ram(battle: Battle, foe: Foe, damage: float) -> None:
    if foe.z <= 0.6 and foe in battle.foes:
        ship = battle.ship
        battle.foes.remove(foe)
        if length(foe.x - ship.x, foe.y - ship.y) < foe.spec.radius + 0.5 and ship.safe_time <= 0:
            battle.events.append(("kill", foe.kind, foe.x, foe.y, 1.0, foe.spec.radius))
            battle.damage(damage, "ram")


def _jackal(battle: Battle, foe: Foe, dt: float) -> None:
    ship = battle.ship
    foe.phase += dt
    foe.clock += dt
    if foe.state == "in":
        side = 1.0 if foe.seed > 0.5 else -1.0
        _approach(foe, side * (3.0 + foe.seed * 4), -2.5 + 4.0 * ((foe.seed * 7) % 1), 58.0, 34.0, dt)
        if foe.clock > 1.5 + foe.seed * 1.8:
            foe.state, foe.clock, foe.burst, foe.fire = "dive", 0.0, 4, 0.45
    elif foe.state == "dive":
        weave = sin(foe.phase * 3.1) * 1.5
        _approach(foe, ship.x + weave, ship.y + cos(foe.phase * 2.3) * 0.9, 12.0, foe.spec.speed * battle.tempo, dt)
        foe.fire -= dt
        if foe.burst and foe.fire <= 0 and foe.z < 54:
            foe.burst -= 1
            foe.fire = 0.16
            # Every other round goes where you are heading, so running straight is no answer.
            tx, ty = battle._lead(foe, 46.0) if foe.burst % 2 else (ship.x, ship.y)
            battle._shoot(foe, tx, ty, 46.0, 7.0)
        # They bolt when they notice they are in the sight, or when they get too close.
        if foe.aimed > 0.62 or foe.z < 15.0:
            foe.state, foe.clock = "break", 0.0
            foe.tx = foe.x + (7.0 if foe.x >= ship.x else -7.0)
            foe.ty = -4.5 if foe.seed > 0.4 else 3.6
    else:
        _approach(foe, clamp(foe.tx, -9, 9), foe.ty, 60.0, 27.0, dt, 0.09)
        if foe.clock > 1.7:
            foe.state, foe.clock, foe.burst, foe.fire = "dive", 0.0, 4, 0.3


def _hookship(battle: Battle, foe: Foe, dt: float) -> None:
    foe.phase += dt
    foe.clock += dt
    if foe.cargo:
        _approach(foe, foe.tx, -7.0, 105.0, 23.0, dt, 0.05)
        if foe.z > 96.0:
            battle.foes.remove(foe)
            battle.events.append(("fled", foe.kind))
        return
    loose = [drop for drop in battle.drops if drop.taken is None and drop.kind == "salvage" and drop.z > 5.0]
    if loose and foe.z < 80:
        drop = min(loose, key=lambda d: length(d.x - foe.x, d.y - foe.y) + abs(d.z - foe.z) * 0.4)
        _approach(foe, drop.x, drop.y, drop.z, 21.0, dt, 0.12)
        if length(drop.x - foe.x, drop.y - foe.y) < 1.4 and abs(drop.z - foe.z) < 2.5:
            foe.cargo = drop.value
            drop.taken = foe
            battle.drops.remove(drop)
            foe.tx = 9.0 if foe.x > 0 else -9.0
            battle.events.append(("stolen", foe.x, foe.y, foe.z))
        return
    _approach(foe, sin(foe.phase * 0.8) * 6.0, sin(foe.phase * 1.1 + 1) * 2.6, 38.0, foe.spec.speed, dt)
    foe.fire -= dt * battle.tempo
    if foe.fire <= 0 and foe.z < 60:
        foe.fire = 2.1
        for side in (-1.0, 0.0, 1.0):
            battle._shoot(foe, battle.ship.x + side * 1.9, battle.ship.y, 40.0, 7.0)
    if foe.clock > 32.0:
        foe.cargo = 1


def _bruiser(battle: Battle, foe: Foe, dt: float) -> None:
    ship = battle.ship
    foe.phase += dt
    if foe.hp < foe.max_hp * 0.22 and foe.state != "flee":
        foe.state, foe.cargo = "flee", 0
        foe.tx = 11.0 if foe.x > 0 else -11.0
    if foe.state == "flee":
        _approach(foe, foe.tx, foe.y - 1.0, 106.0, 11.0, dt, 0.03)
        if foe.z > 97.0:
            battle.foes.remove(foe)
            battle.events.append(("fled", foe.kind))
        return
    _approach(foe, ship.x * 0.5 + sin(foe.phase * 0.6) * 2.5, ship.y * 0.4 + sin(foe.phase * 0.43) * 1.2, 27.0, foe.spec.speed * 1.6, dt, 0.05)
    foe.fire -= dt * battle.tempo
    if foe.fire <= 0 and foe.z < 50:
        foe.fire = 2.5
        spin = foe.phase
        battle._shoot(foe, ship.x, ship.y, 33.0, 9.0, "slug")
        for arm in range(6):
            angle = spin + arm * TAU / 6
            battle._shoot(foe, ship.x + cos(angle) * 2.3, ship.y + sin(angle) * 2.0, 33.0, 9.0, "slug", SHIP_RADIUS, 0.12 * (arm % 2))


_WEDGE = ((0.0, 0.0), (-2.7, 0.9), (2.7, 0.9), (-5.2, 1.9), (5.2, 1.9), (0.0, 2.4), (-2.6, -1.6), (2.6, -1.6))
_WALL = ((-2.4, -1.1), (2.4, -1.1), (-2.4, 1.1), (2.4, 1.1), (-6.0, 0.0), (6.0, 0.0), (0.0, -2.4), (0.0, 2.4))


def _formation(battle: Battle, foe: Foe, dt: float) -> None:
    squad = foe.squad
    foe.phase += dt
    if squad is None:
        return
    slots = _WEDGE if int(squad.phase / 9.0) % 2 == 0 else _WALL
    x, y = slots[foe.slot % len(slots)]
    if foe.kind == "warden":
        _approach(foe, squad.x + x * 0.8, squad.y + y * 0.7, squad.z + 5.0, 20.0, dt)
        return
    _approach(foe, squad.x + x, squad.y + y, squad.z, 20.0, dt)


def _lancer(battle: Battle, foe: Foe, dt: float) -> None:
    ship = battle.ship
    foe.phase += dt
    side = 1.0 if foe.seed > 0.5 else -1.0
    _approach(foe, side * 5.6 + sin(foe.phase * 0.5), -2.4 + 4.2 * ((foe.seed * 5) % 1), 66.0, 18.0, dt)
    foe.fire -= dt * battle.tempo
    if foe.state != "charge":
        if foe.fire <= 0 and foe.z < 74:
            foe.state, foe.clock = "charge", 0.0
            foe.tx, foe.ty = ship.x, ship.y
            battle.events.append(("charge", foe.x, foe.y, foe.z))
        return
    foe.clock += dt
    if foe.clock < 0.95:
        # The sight line follows you, then stops following before it fires.
        foe.tx += clamp(ship.x - foe.tx, -7.0 * dt, 7.0 * dt)
        foe.ty += clamp(ship.y - foe.ty, -7.0 * dt, 7.0 * dt)
    elif foe.clock >= 1.45:
        battle.shots.append(Shot("beam", foe.x, foe.y, foe.z, foe.tx, foe.ty, STEP, 15.0, 0.85, 0))
        battle.events.append(("beam", foe.x, foe.y, foe.z, foe.tx, foe.ty))
        foe.state, foe.fire = "in", 3.4


def _mote(battle: Battle, foe: Foe, dt: float) -> None:
    squad = foe.squad
    foe.phase += dt
    if squad is None:
        return
    size = max(3, squad.size)
    angle = squad.phase * 0.9 + foe.slot * TAU / size
    radius = 2.3 + 0.16 * size + 0.8 * sin(squad.phase * 0.7)
    _approach(foe, squad.x + cos(angle) * radius, squad.y + sin(angle) * radius * 0.72, squad.z + sin(angle) * 3.0, 24.0, dt, 0.12)
    foe.fire -= dt * battle.tempo
    if foe.fire <= 0 and foe.z < 62:
        foe.fire = battle.rng.between(2.0, 3.6)
        tx, ty = battle._lead(foe, 38.0)
        battle._shoot(foe, tx, ty, 38.0, 6.0, "note")


def _leech(battle: Battle, foe: Foe, dt: float) -> None:
    ship = battle.ship
    foe.phase += dt
    _approach(foe, ship.x * 0.35 + sin(foe.phase * 0.7 + foe.seed * 6) * 4.0, ship.y * 0.3 + cos(foe.phase * 0.9) * 2.0, 30.0, foe.spec.speed * 1.5, dt)
    foe.fire -= dt * battle.tempo
    if foe.fire <= 0 and foe.z < 58:
        foe.fire = 2.6
        tx, ty = battle._lead(foe, 24.0)
        battle._shoot(foe, tx, ty, 24.0, 5.0, "ion", 1.0)


def _mirror(battle: Battle, foe: Foe, dt: float) -> None:
    ship = battle.ship
    foe.phase += dt
    _approach(foe, -ship.x, -ship.y * 0.9, 36.0, 30.0, dt, 0.16)
    foe.fire -= dt * battle.tempo
    if foe.fire <= 0 and foe.z < 60:
        foe.burst += 1
        foe.fire = 0.2 if foe.burst % 5 else 1.4
        tx, ty = (ship.x, ship.y) if foe.burst % 2 else battle._lead(foe, 46.0)
        battle._shoot(foe, tx, ty, 46.0, 8.0, "note")


def _rock(battle: Battle, foe: Foe, dt: float) -> None:
    foe.phase += dt
    foe.z += foe.vz * dt
    _ram(battle, foe, 16.0)


def _stage(foe: Foe) -> int:
    return 1 if foe.hp > foe.max_hp * 0.66 else 2 if foe.hp > foe.max_hp * 0.33 else 3


def _advance_stage(battle: Battle, foe: Foe) -> None:
    stage = _stage(foe)
    if stage > foe.stage:
        foe.stage, foe.state, foe.clock, foe.fire, foe.beat = stage, "fight", 0.0, 1.6, 0
        battle.shots.clear()
        battle.events.append(("stage", foe.kind, stage, foe.x, foe.y, foe.z))
        battle.drops.append(Drop("repair", foe.x, foe.y, foe.z, 10))


def _magpie(battle: Battle, foe: Foe, dt: float) -> None:
    ship, rng = battle.ship, battle.rng
    foe.phase += dt
    _advance_stage(battle, foe)
    foe.fire -= dt * battle.tempo
    if foe.stage < 3 or foe.z > 80:
        _approach(foe, sin(foe.phase * 0.5) * 3.6, -0.6 + sin(foe.phase * 0.8) * 1.2, 42.0, 26.0, dt, 0.05)
        if foe.z > 58 or foe.fire > 0:
            return
        foe.beat += 1
        if foe.stage == 1:
            foe.fire = 1.35
            if foe.beat % 3 == 0:
                for side in (-1.0, 0.0, 1.0):
                    battle._shoot(foe, ship.x + side * 2.7, ship.y + rng.between(-1, 1), 19.0, 14.0, "cargo", 1.35)
            else:
                for index in range(3):
                    battle._shoot(foe, ship.x, ship.y, 38.0, 7.0, "bolt", SHIP_RADIUS, index * 0.15)
        else:
            foe.fire = 1.75
            if foe.beat % 3 == 1 and sum(1 for f in battle.foes if f.kind == "jackal") < 3:
                for _ in range(2):
                    fighter = battle._arrive("jackal", None, 0)
                    fighter.x, fighter.y, fighter.z = foe.x, foe.y + 1.0, foe.z - 2
            else:
                spin = foe.phase
                battle._shoot(foe, ship.x, ship.y, 30.0, 9.0, "slug")
                for arm in range(6):
                    angle = spin + arm * TAU / 6
                    battle._shoot(foe, ship.x + cos(angle) * 2.3, ship.y + sin(angle) * 1.9, 30.0, 9.0, "slug")
        return
    foe.clock += dt
    if foe.state == "fight":
        _approach(foe, ship.x, ship.y, 50.0, 14.0, dt, 0.06)
        foe.tx, foe.ty = foe.x, foe.y
        if foe.clock > 2.0:
            foe.state, foe.clock = "wind", 0.0
            battle.events.append(("charge", foe.x, foe.y, foe.z))
    elif foe.state == "wind":
        foe.z += 5.0 * dt
        if foe.clock > 1.05:
            foe.state, foe.clock, foe.vz = "charge", 0.0, -20.0
    elif foe.state == "charge":
        foe.vz -= 90.0 * dt
        foe.z += foe.vz * dt
        if foe.z < 0.0:
            if length(foe.x - ship.x, foe.y - ship.y) < 3.1 and ship.safe_time <= 0:
                battle.damage(26.0, "ram")
            battle.events.append(("pass", foe.x, foe.y))
            foe.state, foe.clock, foe.z, foe.vz = "return", 0.0, 100.0, 0.0
            foe.x, foe.y = -foe.x * 0.6, -0.5
    elif foe.state == "return":
        _approach(foe, clamp(foe.x, -4, 4), 0.0, 44.0, 46.0, dt, 0.08)
        if foe.z < 47.0:
            foe.state, foe.clock = "exposed", 0.0
            battle.events.append(("exposed", foe.x, foe.y, foe.z))
    else:
        _approach(foe, sin(foe.phase * 0.7) * 2.0, 0.0, 42.0, 6.0, dt)
        if foe.clock > 3.0:
            foe.state, foe.clock = "fight", 0.4


def _node(battle: Battle, foe: Foe, dt: float) -> None:
    core = foe.parent
    foe.phase += dt
    if core is None or core not in battle.foes:
        return
    foe.x, foe.y, foe.z = core.x + foe.slot * 5.4, core.y + 1.2 + 0.5 * sin(foe.phase), core.z - 3.0
    foe.vx, foe.vy, foe.vz = core.vx, core.vy, core.vz


def _succession(battle: Battle, foe: Foe, dt: float) -> None:
    ship, rng = battle.ship, battle.rng
    foe.phase += dt
    _advance_stage(battle, foe)
    _approach(foe, sin(foe.phase * 0.33) * 2.4, -1.3 + sin(foe.phase * 0.5) * 0.7, 48.0, 24.0, dt, 0.05)
    if foe.z > 60:
        return
    foe.fire -= dt * battle.tempo
    if foe.fire > 0:
        return
    foe.beat += 1
    if foe.stage == 1:
        foe.fire = 2.35
        gap = rng.below(5) + 1
        upright = foe.beat % 2 == 0
        for index in range(7):
            if index == gap:
                continue
            along = (index - 3) * 1.8
            battle._shoot(foe, ship.x if upright else ship.x * 0.4 + along, ship.y * 0.4 + along * 0.62 if upright else ship.y, 33.0, 9.0, "slug")
    elif foe.stage == 2:
        # A curtain crosses the field from one side with a doorway in it.
        foe.fire = 3.5
        direction = 1.0 if foe.beat % 2 else -1.0
        door = rng.between(-2.6, 2.6)
        for column in range(9):
            x = direction * (-7.2 + column * 1.8)
            drift = door + sin(column * 0.8 + foe.beat) * 0.9
            for row in range(6):
                y = -4.4 + row * 1.75
                if abs(y - drift) > 1.35:
                    battle._shoot(foe, x, y, 34.0, 8.0, "slug", SHIP_RADIUS, column * 0.19)
    else:
        foe.fire = 1.7
        half = 1.0 if foe.beat % 2 else -1.0
        for column in range(8):
            for row in range(2):
                battle._shoot(foe, -7.0 + column * 2.0, half * (1.0 + row * 1.9), 34.0, 9.0, "slug")
        if foe.beat % 3 == 0:
            battle._shoot(foe, ship.x, ship.y, 30.0, 9.0, "slug", SHIP_RADIUS, 0.5)


def _conductor(battle: Battle, foe: Foe, dt: float) -> None:
    ship, rng = battle.ship, battle.rng
    foe.phase += dt
    _advance_stage(battle, foe)
    _approach(foe, sin(foe.phase * 0.61) * 4.2, sin(foe.phase * 0.83) * 1.9, 40.0, 24.0, dt, 0.05)
    if foe.z > 56:
        return
    foe.fire -= dt * battle.tempo
    if foe.fire > 0:
        return
    foe.beat += 1
    if foe.stage == 1:
        foe.fire = 1.75
        gap = rng.below(9)
        for index in range(9):
            if index in (gap, (gap + 1) % 9):
                continue
            angle = index * TAU / 9 + foe.phase
            battle._shoot(foe, ship.x + cos(angle) * 2.5, ship.y + sin(angle) * 2.0, 30.0, 7.0, "note")
        battle._shoot(foe, ship.x, ship.y, 30.0, 7.0, "note")
    elif foe.stage == 2:
        foe.fire = 0.20
        turn = foe.beat * 0.61
        reach = 1.0 + (foe.beat % 24) * 0.25
        kind = "ion" if foe.beat % 24 == 0 else "note"
        battle._shoot(foe, cos(turn) * reach * 1.15, sin(turn) * reach * 0.7, 29.0, 6.0, kind, 0.85 if kind == "ion" else SHIP_RADIUS)
        if foe.beat % 12 == 0:
            tx, ty = battle._lead(foe, 34.0)
            battle._shoot(foe, tx, ty, 34.0, 7.0, "note")
    else:
        # A metronome: every quarter of the field but one is struck on the beat.
        foe.fire = max(1.05, 1.95 - foe.beat * 0.045)
        safe = rng.below(4)
        for quarter in range(4):
            if quarter == safe:
                continue
            qx, qy = (-1.0 if quarter % 2 == 0 else 1.0), (-1.0 if quarter < 2 else 1.0)
            for index in range(6):
                battle._shoot(foe, qx * (1.0 + (index % 3) * 2.4), qy * (0.9 + (index // 3) * 2.2), 29.0, 6.5, "note", 1.05)


BEHAVIOUR = {
    "jackal": _jackal, "hookship": _hookship, "bruiser": _bruiser, "lineman": _formation, "warden": _formation,
    "lancer": _lancer, "mote": _mote, "leech": _leech, "mirror": _mirror, "rock": _rock, "crate": _rock,
    "magpie": _magpie, "node": _node, "succession": _succession, "conductor": _conductor,
}
