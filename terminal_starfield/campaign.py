"""A run: the chart, what each stop does, and the money and modules that carry between battles.

Everything a player can do goes through `Run.command`, so a run is its header plus a list of
commands with the tick each arrived on. replay.py depends on that.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .content import BOSSES, EVENTS, FACTIONS, HULLS, KINDS, MODULES, SECTOR_NAMES
from .dmath import Rng
from .sim import Battle, Ship

RULESET = "5.0"
SECTORS = 3
COLUMNS = 4                 # stops before the flagship
MODES = ("campaign", "endless", "daily")
SETTLE = 1.7                # seconds between the last kill and the next screen


@dataclass
class Node:
    column: int
    row: int
    kind: str
    faction: str
    seed: int
    links: List[int] = field(default_factory=list)
    event: str = ""


@dataclass
class Sector:
    index: int
    name: str
    faction: str
    seed: int
    star: int
    nebula: str
    world: str
    columns: List[List[Node]]


@dataclass(frozen=True)
class Header:
    """What a run starts from. Two runs with the same header and commands are the same run."""

    seed: int
    hull: str = "vanguard"
    mode: str = "campaign"
    depth: int = 0
    doctrine: str = "standard"
    unlocked: Tuple[str, ...] = ()
    day: str = ""


WAVES: Dict[str, Tuple[Tuple[Tuple[str, int], ...], ...]] = {
    # Compositions in rough order of danger. A fight walks up this list with its budget.
    "wreckers": (
        (("jackal", 2),), (("jackal", 3),), (("jackal", 2), ("hookship", 1)), (("jackal", 4),),
        (("bruiser", 1), ("jackal", 2)), (("hookship", 2), ("jackal", 3)), (("bruiser", 1), ("jackal", 3), ("hookship", 1)),
        (("bruiser", 2), ("jackal", 3)), (("bruiser", 2), ("jackal", 5), ("hookship", 1))),
    "line": (
        (("lineman", 2),), (("lineman", 3),), (("lineman", 2), ("lancer", 1)), (("lineman", 3), ("warden", 1)),
        (("lineman", 4), ("warden", 1)), (("lineman", 3), ("lancer", 2)), (("lineman", 4), ("warden", 1), ("lancer", 1)),
        (("lineman", 5), ("warden", 1), ("lancer", 1)), (("lineman", 6), ("warden", 2), ("lancer", 2))),
    "choir": (
        (("mote", 4),), (("mote", 5),), (("mote", 4), ("leech", 1)), (("mote", 7),),
        (("mirror", 1), ("mote", 3)), (("mote", 6), ("leech", 1)), (("mirror", 1), ("mote", 5), ("leech", 1)),
        (("mote", 8), ("leech", 2)), (("mirror", 1), ("mote", 8), ("leech", 2))),
}


def build_sector(seed: int, index: int, order: Sequence[str]) -> Sector:
    rng = Rng(seed * 1009 + index * 7919 + 17)
    faction = order[index % 3]
    events = rng.shuffled(EVENTS)
    columns: List[List[Node]] = []
    for column in range(COLUMNS):
        count = 3 if column in (1, 2) else 2 + rng.below(2)
        kinds = []
        for row in range(count):
            if index == 0 and column == 0:
                kinds.append("fight" if row != 1 else "field")
            elif column == COLUMNS - 1 and row == 0:
                kinds.append("station")
            else:
                roll = rng.random()
                kinds.append("fight" if roll < 0.42 else "event" if roll < 0.70 else "elite" if roll < 0.86 else "field")
        # Every column offers at least two different kinds of stop, and column two always has a signal.
        if column == 1 and "event" not in kinds:
            kinds[rng.below(count)] = "event"
        if len(set(kinds)) == 1:
            kinds[-1] = "event" if kinds[0] != "event" else "fight"
        kinds = rng.shuffled(kinds)
        nodes = []
        for row, kind in enumerate(kinds):
            side = faction if rng.chance(0.72) else rng.pick([f for f in FACTIONS if f != faction])
            node = Node(column, row, kind, side, rng.below(2 ** 31))
            if kind == "event":
                node.event = events.pop() if events else rng.pick(list(EVENTS))
            nodes.append(node)
        columns.append(nodes)
    columns.append([Node(COLUMNS, 0, "boss", faction, rng.below(2 ** 31))])
    for here, there in zip(columns, columns[1:]):
        for node in here:
            anchor = round(node.row * (len(there) - 1) / max(1, len(here) - 1))
            links = {anchor}
            if rng.chance(0.62):
                links.add(max(0, min(len(there) - 1, anchor + (1 if rng.chance(0.5) else -1))))
            node.links = sorted(links)
        # Nobody is unreachable.
        for target in there:
            if not any(target.row in node.links for node in here):
                nearest = min(here, key=lambda n: abs(n.row - target.row))
                nearest.links = sorted(set(nearest.links) | {target.row})
    looks = Rng(seed * 31 + index * 101 + 5)
    return Sector(
        index, looks.pick(SECTOR_NAMES), faction, looks.below(2 ** 31),
        looks.pick((0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 5, 6, 6, 6)),
        {"wreckers": ("dust", "emission"), "line": ("reflection", "emission"), "choir": ("oxygen", "oxygen", "reflection")}[faction][looks.below(2)],
        looks.pick({"wreckers": ("rust", "ember", "giant"), "line": ("ocean", "ice", "giant"), "choir": ("ice", "barren", "ocean")}[faction]),
        columns,
    )


class Run:
    """The state machine around the battles.

    phase is one of: chart, battle, draft, event, report, station, won, lost.
    """

    def __init__(self, header: Header) -> None:
        if header.hull not in HULLS or header.mode not in MODES:
            raise ValueError("unknown hull or mode")
        self.header = header
        self.rng = Rng(header.seed * 6151 + 3)
        self.ship = Ship(header.hull)
        order = self.rng.shuffled(FACTIONS)
        # The Choir's tricks assume you already know how to fly, so it never opens a run.
        if order[0] == "choir":
            order = [order[1], order[0], order[2]]
        self.order = order
        self.sector = build_sector(header.seed, 0, order)
        self.node: Optional[Node] = None
        self.phase = "chart"
        self.battle: Optional[Battle] = None
        self.ticks = 0
        self.salvage = 0
        self.score = 0
        self.kills = self.grazes = self.fired = self.hits = self.bosses = self.stops = self.reroutes = 0
        self.best_chain = 0
        self.damage_taken = 0.0
        self.draft: List[str] = []
        self.picks = 0
        self.after_draft = "chart"
        self.report = ""
        self.report_next = "chart"
        self.stock: List[Tuple[str, str, int]] = []
        self.digs = 0
        self.revealed = False
        self.next_nova = self.next_bare = self.sector_nova = False
        self.fewer_waves = 0
        self.boss_scale = 1.0
        self.fight_pays = 0
        self.path: List[Tuple[int, str, str]] = []      # (sector, kind, result)
        self.log: List[str] = []
        self.auto_fire = False
        self._doctrine(header.doctrine)
        if header.depth >= 5:
            self.ship.pips[self.ship.pips.index(max(self.ship.pips))] -= 1

    def _doctrine(self, name: str) -> None:
        ship = self.ship
        if name == "scout":
            self.install("slipstream")
            ship.max_hull = ship.hull = ship.max_hull - 15
        elif name == "gunnery":
            self.install("lens")
            self.install("prism")
            ship.seekers = 0
        elif name == "engineer":
            self.install("cell")
            self.install("control")
            ship.damage_scale = 0.8
        elif name != "standard":
            raise ValueError("unknown doctrine")

    # Commands. Every number is an integer so a replay file is exact.

    def command(self, name: str, a: int = 0, b: int = 0) -> bool:
        battle = self.battle
        if self.phase == "battle" and battle is not None:
            if name == "steer":
                battle.steer(a, b)
            elif name == "point":
                battle.fly_to(a, b)
            elif name == "fire":
                battle.firing = bool(a)
            elif name == "auto":
                self.auto_fire = battle.auto_fire = bool(a)
            elif name == "route" and 0 <= a < 4:
                return battle.route(a)
            elif name == "balance":
                battle.balance()
            elif name == "dash":
                return battle.dash(a, b)
            elif name == "seeker":
                return battle.launch()
            elif name == "nova":
                return battle.nova()
            else:
                return False
            return True
        if name == "auto":
            self.auto_fire = bool(a)
            return True
        if name == "choose":
            return getattr(self, "_choose_" + self.phase, lambda _index: False)(a)
        if name == "skip" and self.phase == "draft":
            self.salvage += 12
            self._end_draft()
            return True
        return False

    def reachable(self) -> List[Node]:
        columns = self.sector.columns
        if self.node is None:
            return columns[0]
        if self.node.column + 1 >= len(columns):
            return []
        return [columns[self.node.column + 1][row] for row in self.node.links]

    def _choose_chart(self, index: int) -> bool:
        options = self.reachable()
        if not 0 <= index < len(options):
            return False
        node = self.node = options[index]
        self.stops += 1
        if node.kind == "event":
            self.phase, self.digs = "event", 0
        elif node.kind == "station":
            self.phase = "station"
            self._stock()
        else:
            self._start_battle(node)
        return True

    # Battles

    def _start_battle(self, node: Node, ambush: bool = False) -> None:
        index, rng = self.sector.index, Rng(node.seed)
        waves = self._waves(node, rng, index, ambush)
        if self.fewer_waves and node.kind != "boss" and len(waves) > 1:
            waves = waves[:-1]
            self.fewer_waves = 0
        elif self.header.depth >= 3 and node.kind in ("fight", "elite"):
            waves.append(waves[0])
        ship = self.ship
        ship.reset()
        if self.next_nova or self.sector_nova:
            ship.nova = 100.0
        if self.next_bare:
            ship.shield, ship.regen_delay = 0.0, 4.0
        self.next_nova = self.next_bare = False
        self.battle = Battle(ship, waves, rng.below(2 ** 31), index, self.header.depth,
                             1.5 if node.kind == "elite" else 1.0, self.boss_scale, node.kind == "field")
        self.battle.auto_fire = self.auto_fire
        self.phase = "battle"

    def _waves(self, node: Node, rng: Rng, index: int, ambush: bool) -> list:
        if node.kind == "boss":
            return [[(BOSSES[node.faction], 1)]]
        if node.kind == "field":
            return [[("rock", 7 + 2 * index), ("crate", 2)], [("rock", 9 + 2 * index), ("crate", 3)], [("rock", 11 + 3 * index), ("crate", 3)]]
        table = WAVES[node.faction]
        start = index * 2 + (1 if node.column >= 2 else 0) + (1 if node.kind == "elite" else 0)
        count = 2 if ambush else 3
        return [list(table[min(len(table) - 1, start + step + (1 if rng.chance(0.35) else 0))]) for step in range(count)]

    def step(self) -> None:
        """One 1/60 s tick. Only battles take time; every other screen waits."""
        battle = self.battle
        if self.phase != "battle" or battle is None:
            return
        self.ticks += 1
        battle.step()
        if battle.outcome and battle.end_clock >= SETTLE:
            self._settle(battle)

    def _settle(self, battle: Battle) -> None:
        node = self.node
        assert node is not None
        self.score += battle.score
        self.kills += battle.kills
        self.grazes += battle.grazes
        self.fired += battle.fired
        self.hits += battle.hits
        self.reroutes += battle.reroutes
        self.damage_taken += battle.damage_taken
        self.best_chain = max(self.best_chain, battle.best_chain)
        self.salvage += battle.salvage
        where = "{} {}".format(self.sector.name, node.column + 1)
        who = "the debris field" if node.kind == "field" else KINDS[BOSSES[node.faction]].name if node.kind == "boss" else FACTIONS[node.faction].name
        if battle.outcome == "lost":
            self.path.append((self.sector.index, node.kind, "lost"))
            self.log.append("{}: lost to {} after {:.0f} s.".format(where, who, battle.time))
            self.phase = "lost"
            return
        self.path.append((self.sector.index, node.kind, "won"))
        self.log.append("{}: beat {} in {:.0f} s, took {:.0f} damage.".format(where, who, battle.time, battle.damage_taken))
        if self.ship.has("control"):
            self.ship.hull = min(self.ship.max_hull, self.ship.hull + 6)
        self.ship.shorted = [0.0] * 4
        for pip in self.ship.transit:
            self.ship.pips[int(pip[0])] += 1
        self.ship.transit.clear()
        pays, self.fight_pays = self.fight_pays, 0
        if node.kind == "boss":
            self.bosses += 1
            self.score += 1000
            self.sector_nova = False
            if self.header.mode != "endless" and self.sector.index + 1 >= SECTORS:
                self.score += round(self.ship.hull) * 10 + self.salvage * 5
                self.phase = "won"
                return
            ship = self.ship
            ship.hull = min(ship.max_hull, ship.hull + (ship.max_hull - ship.hull) * 0.45)
            self._draft(True, "sector")
        elif node.kind == "field":
            self.salvage += 8
            self._say("You are through. The crates were worth {} salvage, and 8 more was drifting at the far side.".format(battle.salvage), "chart")
        else:
            self._draft(node.kind == "elite" or pays > 1, "chart")

    # Modules

    def pool(self, rare: bool) -> List[str]:
        ship = self.ship
        found = []
        for module in MODULES.values():
            if module.locked and module.id not in self.header.unlocked:
                continue
            if ship.has(module.id) >= module.cap or (module.rare and not rare):
                continue
            found.append(module.id)
        return found

    def _draft(self, rare: bool, after: str, picks: int = 1) -> None:
        deck = self.rng.shuffled(self.pool(rare))
        if rare:
            # A rare offer is guaranteed when one is left.
            special = [m for m in deck if MODULES[m].rare]
            if special:
                deck.remove(special[0])
                deck.insert(0, special[0])
        self.draft, self.picks, self.after_draft, self.phase = deck[:3], picks, after, "draft"
        if not self.draft:
            self._end_draft()

    def install(self, module: str) -> None:
        ship = self.ship
        ship.modules[module] = ship.has(module) + 1
        if module == "cell":
            ship.pips[min(range(4), key=lambda s: (ship.pips[s], -s))] += 1
        elif module == "ghost":
            ship.second_wind = True

    def _choose_draft(self, index: int) -> bool:
        if not 0 <= index < len(self.draft):
            return False
        module = self.draft.pop(index)
        self.install(module)
        self.log.append("Fitted {}.".format(MODULES[module].name))
        self.picks -= 1
        if self.picks <= 0 or not self.draft:
            self._end_draft()
        return True

    def _end_draft(self) -> None:
        self.draft, self.picks = [], 0
        self.phase = "chart"
        if self.after_draft == "sector":
            self.sector = build_sector(self.header.seed, self.sector.index + 1, self.order)
            self.node, self.revealed = None, False

    # Stations

    def _price(self, base: int) -> int:
        return round(base * (1.4 if self.header.depth >= 4 else 1.0))

    def _stock(self) -> None:
        self.stock = [("repair", "Repair 20 hull", self._price(12)), ("seekers", "Three seekers", self._price(9))]
        for module in self.rng.shuffled(self.pool(False))[:3]:
            self.stock.append((module, MODULES[module].name, self._price(26 + self.rng.below(10))))
        if self.ship.reactor < 11:
            self.stock.append(("power", "One pip of reactor power", self._price(48)))

    def can_buy(self, index: int) -> bool:
        if not 0 <= index < len(self.stock):
            return False
        item, _, price = self.stock[index]
        ship = self.ship
        useful = not (item == "repair" and ship.hull >= ship.max_hull) and not (item == "seekers" and ship.seekers >= 12)
        return useful and self.salvage >= price

    def _choose_station(self, index: int) -> bool:
        if index == len(self.stock):
            self.path.append((self.sector.index, "station", "docked"))
            self.phase = "chart"
            return True
        if not self.can_buy(index):
            return False
        item, name, price = self.stock[index]
        ship = self.ship
        self.salvage -= price
        if item == "repair":
            ship.hull = min(ship.max_hull, ship.hull + 20)
        elif item == "seekers":
            ship.seekers = min(12, ship.seekers + 3)
        else:
            self.install("cell" if item == "power" else item)
            del self.stock[index]
        self.log.append("Bought {} for {}.".format(name[0].lower() + name[1:], price))
        return True

    # Signals

    def _say(self, text: str, following: str) -> None:
        self.report, self.report_next, self.phase = text, following, "report"

    def _choose_report(self, _index: int) -> bool:
        self.phase = self.report_next
        return True

    def meets(self, need: str) -> bool:
        if not need:
            return True
        what, amount = need.split(":")
        have = {"salvage": self.salvage, "seekers": self.ship.seekers, "modules": sum(self.ship.modules.values())}[what]
        return have >= int(amount)

    def _hull(self, change: float) -> None:
        """Events hurt but never kill."""
        ship = self.ship
        ship.hull = max(1.0, min(ship.max_hull, ship.hull + change))

    def _choose_event(self, index: int) -> bool:
        node = self.node
        assert node is not None
        event = EVENTS[node.event]
        if not 0 <= index < len(event.choices) or not self.meets(event.choices[index].need):
            return False
        if event.choices[index].need.startswith("salvage") and event.id != "wager":
            self.salvage -= int(event.choices[index].need.split(":")[1])
        self.log.append("{}: {}.".format(event.name, event.choices[index].label.lower()))
        if not self.path or self.path[-1] != (self.sector.index, "event", node.event):
            self.path.append((self.sector.index, "event", node.event))
        getattr(self, "_event_" + event.id)(index)
        return True

    def _ambush(self, faction: str, pays: int) -> None:
        node = self.node
        assert node is not None
        node.faction, self.fight_pays = faction, pays
        self._start_battle(Node(node.column, node.row, "fight", faction, node.seed), ambush=True)

    def _event_beacon(self, index: int) -> None:
        bait = self.rng.chance(0.4)
        if index == 0 and bait:
            self._ambush("wreckers", 1)
        elif index == 0:
            self._draft(False, "chart")
        elif index == 1:
            self.ship.seekers -= 1
            if bait:
                self.salvage += 30
                self._say("Three Wreckers were waiting behind the hull. You were behind them. 30 salvage.", "chart")
            else:
                self._draft(False, "chart")
        else:
            self._say("The signal fades behind you.", "chart")

    def _event_reactor(self, index: int) -> None:
        if index == 0:
            self.install("cell")
            self._hull(-22)
            self._say("It fits, more or less. Your reactor now runs {} pips.".format(self.ship.reactor), "chart")
        elif index == 1:
            self.salvage += 28
            self._say("Copper, gold and a working galley. 28 salvage.", "chart")
        else:
            self._say("You leave it turning.", "chart")

    def _event_checkpoint(self, index: int) -> None:
        if index == 0:
            self.ship.seekers = min(12, self.ship.seekers + 4)
            self._say("They salute and hand over 4 seekers. The form is dated sixty years ago.", "chart")
        elif index == 1:
            self._ambush("line", 1)
        else:
            self._hull(-10)
            self._say("The long way round costs you 10 hull.", "chart")

    def _event_song(self, index: int) -> None:
        if index == 0:
            self.ship.base_shield = max(10.0, self.ship.base_shield - 10)
            self._draft(False, "chart")
        elif index == 1 and self.rng.chance(0.5):
            self.sector_nova = True
            self._say("They like it. Your nova is full at the start of every fight in this sector.", "chart")
        elif index == 1:
            self._hull(-15)
            self._say("They correct your pitch. 15 hull.", "chart")
        else:
            self._say("The bands go quiet, one at a time.", "chart")

    def _event_wager(self, index: int) -> None:
        win = self.rng.chance(0.5)
        if index == 0:
            self.salvage += 40 if win else -15
            self._say("Heads. 40 salvage." if win else "Tails. She keeps your 15.", "chart")
        elif index == 1 and win:
            self._draft(False, "chart")
        elif index == 1:
            self.ship.seekers = 0
            self._say("Tails. She unloads your racks herself.", "chart")
        else:
            self.salvage += 5
            self._say("She leaves 5 salvage on the way out.", "chart")

    def dig_risk(self) -> float:
        return min(0.9, 0.25 + 0.17 * self.digs)

    def _event_graveyard(self, index: int) -> None:
        if index == 1:
            self._say("You leave the rest to the dead.", "chart")
            return
        risk = self.dig_risk()
        self.digs += 1
        if self.rng.chance(risk):
            self._hull(-14)
            self._say("A mine. 14 hull. You back out slowly.", "chart")
        else:
            self.salvage += 16
            self._say("16 salvage. The next hull looks better. Mine risk is now {:.0f}%.".format(100 * self.dig_risk()), "event")

    def _event_surgeon(self, index: int) -> None:
        ship = self.ship
        if index == 0:
            owned = [m for m in ship.modules if m != "cell" and ship.modules[m] > 0] or list(ship.modules)
            lost = self.rng.pick(owned)
            ship.modules[lost] -= 1
            if not ship.modules[lost]:
                del ship.modules[lost]
            if lost == "cell":
                ship.pips[ship.pips.index(max(ship.pips))] -= 1
            self.log.append("Gave up {}.".format(MODULES[lost].name))
            self._draft(False, "chart", 2)
        elif index == 1:
            self._hull(35)
            self._say("New plating, still warm. 35 hull.", "chart")
        else:
            self._say("They have already stopped looking at you.", "chart")

    def _event_flare(self, index: int) -> None:
        if index == 0:
            self.next_nova = self.next_bare = True
            self._say("The hull rings like a bell. Nova is full and the shield is gone for the next fight.", "chart")
        else:
            self._hull(10)
            self._say("You wait behind the moon and patch 10 hull.", "chart")

    def _event_deserter(self, index: int) -> None:
        if index == 0:
            self.fewer_waves = 1
            self._say("He knows the rota. Your next fight has one wave fewer.", "chart")
        elif index == 1:
            self.salvage += 22
            self.boss_scale *= 1.08
            self._say("22 salvage. The flagships will hear about it.", "chart")
        else:
            self._say("He nods and closes the hatch.", "chart")

    def _event_ice(self, index: int) -> None:
        if index == 0:
            self.ship.cooling_scale *= 1.12
            self._say("The loops frost over. Guns cool 12% faster from here on.", "chart")
        else:
            self.salvage += 16
            self._say("Somebody always needs water. 16 salvage.", "chart")

    def _event_echoes(self, index: int) -> None:
        if index == 0:
            ship = self.ship
            ship.max_hull -= 12
            ship.hull = min(ship.hull, ship.max_hull)
            self._draft(True, "chart")
        elif index == 1:
            self.revealed = True
            self._say("Every stop in this sector is listed, in your handwriting.", "chart")
        else:
            self._hull(8)
            self._say("8 hull patched. You do feel better.", "chart")

    # For the outside

    @property
    def live_score(self) -> int:
        return self.score + (self.battle.score if self.phase == "battle" and self.battle else 0)

    @property
    def over(self) -> bool:
        return self.phase in ("won", "lost")

    def marks_earned(self) -> int:
        """Hangar currency."""
        return self.kills // 6 + self.bosses * 12 + self.stops + (30 if self.phase == "won" else 0) + self.header.depth * 4
