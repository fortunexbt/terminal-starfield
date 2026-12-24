"""An autopilot. It flies the demo, and tools/balance.py flies thousands of runs with it.

It sees what a player sees: ships, and the landing marks the sensors show right now. It never reads
the simulation's random numbers or shots that are not marked yet, and its reactions are delayed.
"""

from __future__ import annotations

from dataclasses import dataclass
from random import Random
from typing import List, Optional, Tuple

from .campaign import Run
from .content import DASH_TIME, ENGINES, EVENTS, GUNS, SENSORS, SHIELDS, SHIP_SPEED
from .dmath import clamp, length
from .sim import FIELD_X, FIELD_Y, POINT_SCALE, Battle


@dataclass(frozen=True)
class Skill:
    name: str
    react: float            # seconds before it notices a landing mark
    think: int              # ticks between decisions
    wobble: float           # aiming error in world units
    routes: bool            # moves power during the fight
    eyes: int               # landing marks it can keep track of at once


SKILLS = {
    "novice": Skill("novice", 0.42, 14, 0.80, False, 2),
    "regular": Skill("regular", 0.27, 9, 0.42, True, 4),
    "expert": Skill("expert", 0.14, 5, 0.15, True, 9),
}

# Module preference. Lower is better; anything missing sits in the middle.
WANT = {m: i for i, m in enumerate((
    "cell", "ghost", "lens", "prism", "siphon", "field", "overdrive", "echo", "paint", "burnin", "plumbing", "rack", "bank", "slipstream",
    "phase", "recoil", "forge", "control", "arsonist", "static", "vent", "ram", "afterburn", "rig"))}
OFFSETS = tuple((x, y) for x in (-5.0, -3.2, -1.7, 0.0, 1.7, 3.2, 5.0) for y in (-3.2, -1.6, 0.0, 1.6, 3.2))


class Pilot:
    def __init__(self, skill: str = "regular", routes: Optional[bool] = None, seed: int = 1) -> None:
        self.skill = SKILLS[skill]
        self.routes = self.skill.routes if routes is None else routes
        self.rng = Random(seed)
        self.seen: dict = {}
        self.routed = 0
        self.wait = 0
        self.error = (0.0, 0.0)

    def act(self, run: Run) -> List[Tuple[str, int, int]]:
        """Commands for this tick. Call it before every `run.step()`."""
        if run.phase == "battle" and run.battle is not None:
            return self._fight(run.battle)
        self.seen.clear()
        return [self._decide(run)]

    # Between battles

    def _decide(self, run: Run) -> Tuple[str, int, int]:
        ship = run.ship
        health = ship.hull / ship.max_hull
        if run.phase == "draft":
            best = min(range(len(run.draft)), key=lambda i: WANT.get(run.draft[i], 12))
            return ("choose", best, 0)
        if run.phase == "station":
            order = ["repair"] if health < 0.72 else []
            order += ["power"] + sorted((item for item, _, _ in run.stock if item in WANT), key=lambda m: WANT[m])
            order += ["repair", "seekers"]
            for wanted in order:
                for index, (item, _, _) in enumerate(run.stock):
                    if item == wanted and run.can_buy(index):
                        return ("choose", index, 0)
            return ("choose", len(run.stock), 0)
        if run.phase == "event":
            return ("choose", self._event(run, health), 0)
        if run.phase == "chart":
            appeal = {"station": 0.9 if health < 0.75 or run.salvage > 45 else 0.4, "event": 0.72, "fight": 0.62, "field": 0.35,
                      "elite": 0.8 if health > 0.75 else 0.1, "boss": 1.0}
            options = run.reachable()
            return ("choose", max(range(len(options)), key=lambda i: appeal[options[i].kind]), 0)
        return ("choose", 0, 0)

    def _event(self, run: Run, health: float) -> int:
        assert run.node is not None
        event = EVENTS[run.node.event]
        plan = {
            "beacon": (1, 0, 2) if health > 0.4 else (1, 2), "reactor": (0, 1) if health > 0.5 else (1,), "checkpoint": (0, 1) if health > 0.5 else (0, 2),
            "song": (0,) if run.ship.base_shield > 30 else (2,), "wager": (0, 2), "graveyard": (0,) if run.digs < 2 and health > 0.4 else (1,),
            "surgeon": (1, 2) if health < 0.7 else (2,), "flare": (1,) if health < 0.9 else (0,), "deserter": (0,), "ice": (0,), "echoes": (0,) if health > 0.5 else (2,),
        }[event.id]
        return next((i for i in plan if run.meets(event.choices[i].need)), len(event.choices) - 1)

    # In battle

    def _fight(self, battle: Battle) -> List[Tuple[str, int, int]]:
        if battle.outcome:
            return [("fire", 0, 0)] if battle.firing else []
        self.wait -= 1
        if self.wait > 0:
            return []
        self.wait = self.skill.think
        ship, out = battle.ship, []
        noticed = []
        now = battle.time
        for shot in battle.marks():
            first = self.seen.setdefault(shot.ident, now)
            if now - first >= self.skill.react:
                noticed.append((shot.tx, shot.ty, shot.left, shot.radius, shot.damage))
        if len(self.seen) > 400:
            self.seen.clear()
        noticed.sort(key=lambda mark: mark[2])
        del noticed[self.skill.eyes:]
        for foe in battle.foes:
            if foe.kind in ("rock", "crate") and foe.vz < 0 and foe.z / -foe.vz < 1.6:
                noticed.append((foe.x, foe.y, foe.z / -foe.vz, foe.spec.radius + 0.5, 16.0))
            elif foe.kind == "lancer" and foe.state == "charge" and foe.clock > 0.5:
                noticed.append((foe.tx, foe.ty, max(0.05, 1.45 - foe.clock), 0.9, 15.0))
            elif foe.kind == "magpie" and foe.state in ("wind", "charge"):
                noticed.append((foe.x, foe.y, 0.7, 3.2, 26.0))
        if self.rng.random() < 0.12:
            wobble = self.skill.wobble
            self.error = (self.rng.uniform(-wobble, wobble), self.rng.uniform(-wobble, wobble) * 0.7)
        target = self._target(battle)
        if target is not None:
            aim_x, aim_y = target.x + target.vx * 0.12 + self.error[0], target.y + target.vy * 0.12 + self.error[1]
        else:
            aim_x, aim_y = 0.0, 0.0
        speed = SHIP_SPEED[ship.level(ENGINES)] * 0.92
        choices = [(aim_x, aim_y), (ship.x, ship.y)]
        if noticed:
            choices += [(ship.x + dx, ship.y + dy) for dx, dy in OFFSETS]
        best, best_cost = choices[0], 1e9
        for x, y in choices:
            x, y = clamp(x, -FIELD_X, FIELD_X), clamp(y, -FIELD_Y, FIELD_Y)
            cost = 1.1 * length(x - aim_x, y - aim_y) + 0.05 * (abs(x) + abs(y))
            dx, dy = x - ship.x, y - ship.y
            distance = length(dx, dy)
            for tx, ty, left, radius, harm in noticed:
                share = 1.0 if distance < 1e-6 else min(1.0, speed * max(0.0, left - 0.07) / distance)
                miss = length(tx - ship.x - dx * share, ty - ship.y - dy * share) - radius
                if miss < 0.22:
                    cost += harm * (1.3 if miss < 0 else 0.5)
            if cost < best_cost:
                best, best_cost = (x, y), cost
        out.append(("point", int(best[0] * POINT_SCALE), int(best[1] * POINT_SCALE)))
        close = target is not None and battle.offset < (battle.target.spec.radius if battle.target else 1) + 1.1
        wants = 1 if close and not (ship.heat > 88 and not ship.overheated) else 0
        if bool(wants) != battle.firing:
            out.append(("fire", wants, 0))
        doomed = any(left < 0.2 and length(tx - ship.x, ty - ship.y) < radius for tx, ty, left, radius, _ in noticed)
        if doomed and ship.dash_ready >= 1.0 and DASH_TIME[ship.level(ENGINES)] > 0:
            dx, dy = best[0] - ship.x, best[1] - ship.y
            out.append(("dash", int(dx * 8), int(dy * 8)))
        if battle.lock >= 1.0 and ship.seekers > 0 and target is battle.target and target is not None:
            if target.hp > 6 and not battle.shielded(target):
                out.append(("seeker", 0, 0))
        if ship.nova >= 100.0 and (len(battle.shots) > 9 or ship.shield < 8 or len(battle.foes) > 4 or any(f.spec.cost == 0 for f in battle.foes)):
            if any(foe.z < 60 for foe in battle.foes):
                out.append(("nova", 0, 0))
        if self.routes:
            system = self._route(battle, len(noticed))
            if system is not None:
                out.append(("route", system, 0))
        return out

    def _target(self, battle: Battle):
        def worth(foe) -> float:
            score = length(foe.x - battle.ship.x, foe.y - battle.ship.y) + foe.z * 0.045
            if foe.kind == "warden" or foe.kind == "node" or foe.cargo:
                score -= 6.0
            if foe.kind in ("rock", "crate"):
                score += 1.5
            if battle.shielded(foe):
                score += 14.0
            if foe is battle.target:
                score -= 1.2
            return score
        near = [foe for foe in battle.foes if foe.z < 84 and foe.z > 4]
        return min(near, key=worth) if near else None

    def _route(self, battle: Battle, marks: int) -> Optional[int]:
        """Follow the fight: shields when they are down, engines under heavy fire, guns otherwise."""
        ship = battle.ship
        if battle.ticks - self.routed < 45:
            return None
        share = ship.shield / ship.shield_cap()
        boss = any(foe.spec.cost == 0 for foe in battle.foes)
        if share < 0.45 and ship.regen_delay <= 0.7:
            goal = {SHIELDS: 4, ENGINES: 2, GUNS: 1, SENSORS: 1}
        elif share < 0.3:
            # Too soon after a hit for the shield to recover, so do not get hit again.
            goal = {ENGINES: 4, SENSORS: 2, SHIELDS: 1, GUNS: 1}
        elif boss and share < 0.75:
            goal = {SHIELDS: 3, GUNS: 2, ENGINES: 2, SENSORS: 1}
        elif boss or battle.offset < 2.2 or ship.heat > 72:
            goal = {GUNS: 4, ENGINES: 2, SHIELDS: 1, SENSORS: 1}
        elif marks >= 4:
            goal = {ENGINES: 3, GUNS: 2, SHIELDS: 2, SENSORS: 1}
        else:
            goal = {GUNS: 3, ENGINES: 2, SHIELDS: 2, SENSORS: 1}
        spare = ship.reactor - sum(goal.values())
        for system in (GUNS, SHIELDS, ENGINES, SENSORS):
            while spare > 0 and goal[system] < 4:
                goal[system] += 1
                spare -= 1
        short = [s for s in range(4) if ship.pips[s] < goal[s]]
        if not short or ship.transit:
            return None
        self.routed = battle.ticks
        return max(short, key=lambda s: goal[s] - ship.pips[s])


def fly(run: Run, pilot: Pilot, limit: int = 60 * 60 * 40) -> Run:
    """Play a run to its end without drawing anything."""
    while not run.over and run.ticks < limit:
        for name, a, b in pilot.act(run):
            run.command(name, a, b)
        run.step()
        if run.battle is not None:
            run.battle.events.clear()
    return run
