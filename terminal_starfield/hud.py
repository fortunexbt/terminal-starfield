"""The instrument panel and every screen made of words.

The panel is a spectrograph. The strip along the bottom is the spectrum of the star you are at,
with its real absorption lines, and it brightens from the left as the nova charges. The four ship
systems are four emission lines at their real wavelengths. Power raises a line.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Dict, List, Optional, Sequence, Tuple

from .campaign import COLUMNS, SECTORS, Run
from .canvas import Canvas, mix
from .content import (
    BOSS_LINES, BOSSES, DEPTHS, DOCTRINES, ENGINES, EVENTS, FACTIONS, GUNS, HULLS, KINDS, MAX_PIPS, MODULES, NODE_NAMES,
    SENSORS, SHIELDS, SYSTEM_NAMES, SYSTEM_SHORT,
)
from .sim import Battle
from .spectrum import (
    DIM, ENGINE, FAINT, FRAUNHOFER, GUN, H_ALPHA, H_GAMMA, INK, NIGHT, O_III, SENSOR, SHIELD, SODIUM, STAR_CLASSES, black_body, line,
)

RGB = Tuple[int, int, int]
FIRST_NM, LAST_NM = 405.0, 705.0
SYSTEM_NM = (H_GAMMA, O_III, SODIUM, H_ALPHA)
SYSTEM_INK = (SENSOR, SHIELD, ENGINE, GUN)
FACTION_INK: Dict[str, RGB] = {"wreckers": (255, 176, 92), "line": (138, 206, 255), "choir": (150, 236, 196), "none": INK}
MARKS = {"fight": "●", "elite": "◆", "event": "○", "station": "■", "field": "▲", "boss": "★"}
WORDMARK = {
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"), "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"), "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"), "I": ("111", "010", "010", "010", "010", "010", "111"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"), "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
}


def wrap(words: str, width: int) -> List[str]:
    rows, row = [], ""
    for word in words.split():
        if row and len(row) + 1 + len(word) > width:
            rows.append(row)
            row = word
        else:
            row = row + " " + word if row else word
    return rows + [row] if row else rows


@lru_cache(maxsize=32)
def spectrum(width: int, star: int) -> Tuple[RGB, ...]:
    """One colour per sub-pixel: the star's continuum with sunlight's absorption lines cut into it."""
    kelvin = STAR_CLASSES[star][1]
    peak = max(_planck(nm, kelvin) for nm in range(405, 706, 10))
    colors = []
    step = (LAST_NM - FIRST_NM) / width
    for x in range(width):
        nm = FIRST_NM + (x + 0.5) * step
        level = 0.35 + 0.65 * _planck(nm, kelvin) / peak
        # The eye fades out at both ends of the band.
        level *= min(1.0, (nm - 392) / 40, (722 - nm) / 40)
        for centre, _, depth in FRAUNHOFER:
            if abs(centre - nm) <= max(step * 0.6, 0.8):
                level *= 1 - 0.8 * depth
        colors.append(tuple(round(c * level) for c in line(nm, 0.03)))
    return tuple(colors)    # type: ignore[return-value]


def _planck(nm: float, kelvin: float) -> float:
    return 1.0 / (nm ** 5 * (math.exp(1.4387769e7 / (nm * kelvin)) - 1.0))


def column_x(system: int, cols: int) -> int:
    return round((SYSTEM_NM[system] - FIRST_NM) / (LAST_NM - FIRST_NM) * cols)


class Hud:
    def __init__(self) -> None:
        self.notes: List[list] = []             # [text, colour, seconds left]
        self.banner: Optional[list] = None      # [title, detail, colour, seconds left]
        self.lift = [0.0, 0.0, 0.0, 0.0]        # animated line heights
        self.kick = [0.0, 0.0, 0.0, 0.0]
        self.clock = 0.0
        self.shown_score = 0.0

    def note(self, words: str, color: RGB = INK, seconds: float = 1.8) -> None:
        if self.notes and self.notes[-1][0] == words:
            self.notes[-1][2] = seconds
            return
        self.notes = self.notes[-2:] + [[words, color, seconds]]

    def absorb(self, events: Sequence[tuple], run: Run) -> None:
        for event in events:
            name = event[0]
            if name == "wave" and run.node is not None and run.battle is not None:
                counts: Dict[str, int] = {}
                for kind, count in run.battle.waves[event[1] - 1]:
                    counts[kind] = counts.get(kind, 0) + count
                if run.node.kind == "boss":
                    kind = BOSSES[run.node.faction]
                    self.banner = [KINDS[kind].name, BOSS_LINES[kind][0], FACTION_INK[run.node.faction], 3.2]
                elif run.node.kind == "field":
                    if event[1] == 1:
                        self.banner = ["Debris field", "Dodge the rocks. Shoot the crates.", INK, 2.6]
                else:
                    parts = ["{} {}{}".format(n, KINDS[k].name, "s" if n > 1 and k != "lineman" else "") if k != "lineman" or n == 1 else "{} Linemen".format(n)
                             for k, n in counts.items()]
                    title = FACTIONS[run.node.faction].name if event[1] == 1 else "Wave {} of {}".format(event[1], event[2])
                    self.banner = [title, ", ".join(parts), FACTION_INK[run.node.faction], 2.4]
            elif name == "stage":
                self.banner = ["{}, stage {}".format(KINDS[event[1]].name, event[2]), BOSS_LINES[event[1]][1][event[2] - 1], FACTION_INK[KINDS[event[1]].faction], 2.6]
            elif name == "route" and event[1] >= 0:
                self.kick[event[1]] = 1.0
            elif name == "shorted":
                self.note("{} shorted. One pip down for 7 s.".format(SYSTEM_NAMES[event[1]]), SYSTEM_INK[event[1]], 2.2)
            elif name == "overheat":
                self.note("Guns overheated", GUN)
            elif name == "stolen":
                self.note("A Hookship has your salvage", ENGINE, 2.4)
            elif name == "exposed":
                self.note("Its engines are open. Fire.", ENGINE, 2.4)
            elif name == "take":
                self.note({"salvage": "+{} salvage", "repair": "+{} hull", "seeker": "+{} seeker"}[event[1]].format(event[2]), {"salvage": ENGINE, "repair": SHIELD, "seeker": SENSOR}[event[1]], 1.1)
            elif name == "won":
                self.banner = ["Clear", "", INK, 1.6]
            elif name == "lost":
                self.banner = ["Hull gone", "", GUN, 2.4]

    def tick(self, dt: float) -> None:
        self.clock += dt
        for note in self.notes:
            note[2] -= dt
        self.notes = [note for note in self.notes if note[2] > 0]
        if self.banner:
            self.banner[3] -= dt
            if self.banner[3] <= 0:
                self.banner = None
        self.kick = [max(0.0, k - dt * 3.2) for k in self.kick]

    # The panel

    def panel_rows(self, canvas: Canvas) -> int:
        return 6 if canvas.cols >= 100 and canvas.rows >= 30 else 5 if canvas.rows >= 20 else 3

    def panel(self, canvas: Canvas, run: Run, dt: float) -> None:
        cols, rows = canvas.cols, canvas.rows
        battle, ship = run.battle, run.ship
        wide = cols >= 100 and rows >= 30
        tall = self.panel_rows(canvas)
        top = rows - tall
        for index in range(tall):
            canvas.dim(0, top + index, cols, 1, (62, 44, 34, 30, 28, 26)[min(5, index + (0 if wide else 1))], 2)
        # The strip: continuum, brightened up to the nova charge.
        strip_y = (rows - 2) * 2
        width = cols * 2
        colors = spectrum(width, run.sector.star)
        charge = ship.nova / 100.0
        ready = charge >= 1.0
        pulse = 0.85 + 0.15 * math.sin(self.clock * 7) if ready else 0.0
        image = canvas.image
        row = bytearray(width * 4)
        for x, color in enumerate(colors):
            level = pulse if ready else 0.62 if x < charge * width else 0.20
            row[x * 4:x * 4 + 3] = bytes((int(color[0] * level), int(color[1] * level), int(color[2] * level)))
        if not ready and 0 < charge:
            edge = min(width - 1, int(charge * width))
            row[edge * 4:edge * 4 + 3] = bytes(INK)
        for y in (strip_y, strip_y + 1):
            image[y * width * 4:(y + 1) * width * 4] = row
        # The lines.
        reach = (rows - 2 - top) * 2 - (0 if wide else 0)
        for system in range(4):
            x = column_x(system, cols)
            ink = SYSTEM_INK[system]
            pips = ship.pips[system]
            shorted = ship.shorted[system] > 0
            moving = sum(1 for pip in ship.transit if pip[0] == system)
            target = pips - (1 if shorted else 0)
            self.lift[system] += (target - self.lift[system]) * min(1.0, dt * 14)
            thick = 4 if wide else 3
            cell = reach / MAX_PIPS
            for pip in range(MAX_PIPS):
                y1 = strip_y - round(pip * cell)
                y0 = strip_y - round((pip + 1) * cell) + (1 if cell >= 2 else 0)
                share = max(0.0, min(1.0, self.lift[system] - pip))
                if shorted and pip == pips - 1:
                    color = mix(NIGHT, ink, 0.5 if int(self.clock * 9) % 2 else 0.12)
                elif pip < pips + moving and pip >= pips:
                    color = mix(NIGHT, ink, 0.45)
                else:
                    color = mix(mix(NIGHT, ink, 0.13), mix(ink, (255, 255, 255), 0.55 * self.kick[system]), share)
                canvas.block(x * 2 - thick // 2, y0, thick, y1 - y0, color)
                if share > 0.5:
                    for y in range(y0, y1):
                        for spread, strength in ((thick // 2, 0.34), (thick // 2 + 1, 0.16), (thick // 2 + 2, 0.07)):
                            canvas.glow(x * 2 - spread - 1, y, ink, strength)
                            canvas.glow(x * 2 + spread + thick % 2, y, ink, strength)
            canvas.block(x * 2 - thick // 2, strip_y, thick, 2, mix(NIGHT, ink, 0.25 + 0.75 * target / MAX_PIPS))
            if wide:
                self._gauge(canvas, run, system, x + 3, top + 1)
                canvas.text(x - 1, rows - 1, str(system + 1), INK)
                canvas.text(x + 3, rows - 1, SYSTEM_NAMES[system], ink if target else FAINT)
            else:
                canvas.text(x - 2, rows - 1, SYSTEM_SHORT[system], ink if target else FAINT)
        if not wide:
            self._narrow(canvas, run, top)
        elif ready:
            words = "Nova ready, press E"
            canvas.text(cols - len(words) - 1 if cols < 130 else column_x(2, cols) - 25, rows - 1, words, INK)

    def _bar(self, canvas: Canvas, x: int, y: int, width: int, share: float, color: RGB, back: float = 0.18) -> None:
        """A bar one sub-pixel tall on the cell's lower edge."""
        full = max(0, min(width * 2, round(width * 2 * share)))
        canvas.block(x * 2, y * 2 + 1, width * 2, 1, mix(NIGHT, color, back))
        canvas.block(x * 2, y * 2 + 1, full, 1, color)

    def _gauge(self, canvas: Canvas, run: Run, system: int, x: int, y: int) -> None:
        ship, battle = run.ship, run.battle
        lock = battle.lock if battle else 0.0
        width = 15
        if system == SENSORS:
            canvas.text(x, y, "Seekers " + str(ship.seekers), INK if ship.seekers else FAINT)
            self._bar(canvas, x, y + 1, width, lock if ship.seekers else 0, SENSOR)
            canvas.text(x, y + 2, "Locked, Q" if lock >= 1 and ship.seekers else "Locking" if lock > 0.05 and ship.seekers else "No lock", INK if lock >= 1 and ship.seekers else DIM)
        elif system == SHIELDS:
            cap = max(1.0, ship.shield_cap())
            canvas.text(x, y - 1, "Shield {:.0f}".format(ship.shield), INK if ship.shield > cap * 0.3 else GUN)
            self._bar(canvas, x, y, width, ship.shield / cap, SHIELD)
            health = ship.hull / ship.max_hull
            canvas.text(x, y + 1, "Hull {:.0f}".format(math.ceil(ship.hull)), INK if health > 0.35 else GUN)
            self._bar(canvas, x, y + 2, width, health, INK if health > 0.35 else GUN)
        elif system == ENGINES:
            ready = ship.dash_ready >= 1.0 and ship.level(ENGINES) > 0
            canvas.text(x, y, "Dash" if ship.level(ENGINES) else "No dash", INK if ready else DIM)
            self._bar(canvas, x, y + 1, width, ship.dash_ready if ship.level(ENGINES) else 0, ENGINE)
            canvas.text(x, y + 2, "Ready, F" if ready else "Charging" if ship.level(ENGINES) else "Needs a pip", INK if ready else DIM)
        else:
            canvas.text(x, y, "Heat {:.0f}".format(ship.heat), GUN if ship.heat > 78 else INK)
            self._bar(canvas, x, y + 1, width, ship.heat / 100, mix(ENGINE, GUN, ship.heat / 100) if not ship.overheated else (255, 255, 255))
            canvas.text(x, y + 2, "Overheated" if ship.overheated else "Auto fire" if run.auto_fire else "Manual fire", GUN if ship.overheated else DIM)

    def _narrow(self, canvas: Canvas, run: Run, top: int) -> None:
        ship, battle, cols = run.ship, run.battle, canvas.cols
        cap = max(1.0, ship.shield_cap())
        health = ship.hull / ship.max_hull
        half = (cols - 3) // 2
        canvas.text(1, top - 1, "Hull {:.0f}".format(math.ceil(ship.hull)), INK if health > 0.35 else GUN)
        words = "Shield {:.0f}".format(ship.shield)
        canvas.text(cols - 1 - len(words), top - 1, words, INK if ship.shield > cap * 0.3 else GUN)
        self._bar(canvas, 1, top, half, health, INK if health > 0.35 else GUN)
        self._bar(canvas, cols - 1 - half, top, half, ship.shield / cap, SHIELD)
        if ship.heat > 55:
            words = "Overheated" if ship.overheated else "Heat {:.0f}".format(ship.heat)
            canvas.centre(top - 1, words, GUN if ship.heat > 78 else ENGINE)

    def overlay(self, canvas: Canvas, run: Run, demo: bool = False) -> None:
        """The line at the top, banners and notices."""
        cols, rows, battle = canvas.cols, canvas.rows, run.battle
        if battle is None or run.node is None:
            return
        wide = cols >= 100
        canvas.dim(0, 0, cols, 1, 34)
        where = "{}, stop {} of {}".format(run.sector.name, run.node.column + 1, COLUMNS + 1)
        canvas.text(1, 0, where if wide else "{}.{}".format(run.sector.index + 1, run.node.column + 1), DIM)
        self.shown_score += (run.live_score - self.shown_score) * 0.2
        score = "{:,}".format(run.live_score if abs(run.live_score - self.shown_score) < 3 else int(self.shown_score))
        chain = " x{}".format(battle.multiplier) if battle.multiplier > 1 else ""
        salvage = "{} salvage   ".format(run.salvage + battle.salvage) if wide else ""
        x = canvas.text(cols - 1 - len(salvage + score + chain), 0, salvage, DIM)
        x = canvas.text(x, 0, score, INK)
        canvas.text(x, 0, chain, ENGINE)
        boss = next((foe for foe in battle.foes if foe.spec.cost == 0 and foe.kind != "node"), None)
        if boss is not None:
            width = min(54, cols - 24 if wide else cols - 14)
            left = (cols - width) // 2
            sealed = battle.shielded(boss)
            color = FACTION_INK[boss.spec.faction]
            for third in range(3):
                part = width // 3
                share = max(0.0, min(1.0, boss.hp / boss.max_hp * 3 - (2 - third) if third else boss.hp / boss.max_hp * 3 - 2))
                # Stages empty from the right, so the first third to go is the last on the bar.
                share = max(0.0, min(1.0, boss.hp / boss.max_hp * 3 - third))
                self._bar(canvas, left + third * part, 0, part - 1, share, mix(color, NIGHT, 0.55) if sealed else color)
            if wide:
                canvas.centre(1, "{}{}".format(boss.spec.name, ", sealed until its nodes are gone" if sealed else ""), color)
        elif wide and battle.waves and run.node.kind not in ("field",):
            canvas.centre(0, "{}, wave {} of {}".format(FACTIONS[run.node.faction].name, max(1, battle.wave), len(battle.waves)), FACTION_INK[run.node.faction])
        if self.banner:
            title, detail, color, left_time = self.banner
            y = max(2, rows // 6)
            if left_time > 0.12:
                canvas.centre(y, " {} ".format(title), color)
                for index, row in enumerate(wrap(detail, cols - 6)):
                    canvas.centre(y + 1 + index, " {} ".format(row), INK)
        y = rows - self.panel_rows(canvas) - (3 if cols < 100 else 2)
        for index, (words, color, _) in enumerate(reversed(self.notes)):
            canvas.centre(y - index, " {} ".format(words[:cols - 2]), mix(color, NIGHT, 0.35 * index))

    # Screens between battles

    def _title(self, canvas: Canvas, x: int, y: int, words: str, detail: str, width: int, color: RGB = INK) -> int:
        canvas.text(x, y, words, color)
        for index, row in enumerate(wrap(detail, width)):
            canvas.text(x, y + 2 + index, row, DIM)
        return y + 3 + len(wrap(detail, width))

    def _choices(self, canvas: Canvas, x: int, y: int, width: int, items: Sequence[Tuple[str, str, bool, RGB]], cursor: int) -> List[Tuple[int, int, int]]:
        """A numbered list. Returns (first row, last row, index) for each item so clicks can find it."""
        spots = []
        for index, (label, detail, enabled, color) in enumerate(items):
            chosen = index == cursor
            rows = wrap(detail, width - 5)
            height = 1 + len(rows)
            if chosen:
                canvas.dim(x - 1, y, width + 1, height, 60, 16)
                canvas.block((x - 1) * 2, y * 2, 1, height * 2, color if enabled else FAINT)
            canvas.text(x, y, str(index + 1), color if enabled else FAINT)
            canvas.text(x + 3, y, label, INK if enabled else FAINT)
            for offset, row in enumerate(rows):
                canvas.text(x + 3, y + 1 + offset, row, DIM if enabled else FAINT)
            spots.append((y, y + height - 1, index))
            y += height + (1 if canvas.rows > 26 else 0)
        return spots

    def _frame(self, canvas: Canvas) -> Tuple[int, int, int]:
        """Dim the sky for reading. Returns the text column, first row and width."""
        cols, rows = canvas.cols, canvas.rows
        if cols >= 100:
            width = 64
            x = 8
            canvas.dim(0, 0, x + width + 4, rows, 20)
            canvas.dim(x + width + 4, 0, 3, rows, 34)
            canvas.dim(x + width + 7, 0, 3, rows, 55)
            return x, max(2, rows // 7), width
        canvas.dim(0, 0, cols, rows, 22)
        return 2, 3 if rows > 26 else 1, cols - 4

    def ship_line(self, canvas: Canvas, run: Run, x: int, y: int, width: int) -> None:
        ship = run.ship
        parts = [("Hull {:.0f}/{:.0f}".format(math.ceil(ship.hull), ship.max_hull), INK if ship.hull > ship.max_hull * 0.35 else GUN),
                 ("{} salvage".format(run.salvage), ENGINE), ("{} seekers".format(ship.seekers), SENSOR), ("{} pips".format(ship.reactor), SHIELD)]
        cursor = x
        for words, color in parts:
            if cursor + len(words) > x + width:
                break
            cursor = canvas.text(cursor, y, words, color) + 3
        if ship.modules:
            names = ", ".join(MODULES[m].name + (" x{}".format(n) if n > 1 else "") for m, n in ship.modules.items())
            for index, row in enumerate(wrap("Fitted: " + names, width)[:3]):
                canvas.text(x, y + 1 + index, row, DIM)

    def chart(self, canvas: Canvas, run: Run, cursor: int) -> List[Tuple[int, int, int]]:
        cols, rows = canvas.cols, canvas.rows
        wide = cols >= 100
        canvas.dim(0, 0, cols, rows, 34 if wide else 26)
        sector = run.sector
        kind, kelvin, _ = STAR_CLASSES[sector.star]
        faction = FACTIONS[sector.faction]
        x0 = 6 if wide else 2
        canvas.text(x0, 1, "{}{}".format(sector.name, ", sector {} of {}".format(sector.index + 1, SECTORS) if run.header.mode != "endless" else ", sector {}".format(sector.index + 1)), INK)
        detail = "A class {} star at {:,} K. Held by {}.".format(kind, kelvin, faction.name if faction.name.startswith("The") else "the " + faction.name)
        for index, row in enumerate(wrap(detail, cols - x0 * 2)):
            canvas.text(x0, 2 + index, row, DIM)
        options = run.reachable()
        area_top, area_bottom = 5, rows - (13 if wide else 17)
        area_bottom = max(area_top + 6, area_bottom)
        left, right = (14, cols - 16) if wide else (4, cols - 5)
        spots: List[Tuple[int, int, int]] = []
        places = {}
        for column, nodes in enumerate(sector.columns):
            x = left + (right - left) * column // COLUMNS
            for node in nodes:
                y = area_top + round((area_bottom - area_top) * (node.row + 0.5) / len(nodes)) if len(nodes) > 1 else (area_top + area_bottom) // 2
                places[(column, node.row)] = (x, y)
        here = run.node.column if run.node else -1
        for column, nodes in enumerate(sector.columns[:-1]):
            for node in nodes:
                x, y = places[(column, node.row)]
                for row in node.links:
                    tx, ty = places[(column + 1, row)]
                    live = node is run.node
                    self._thread(canvas, x, y, tx, ty, INK if live else FAINT, 0.75 if live else 0.45)
        for column, nodes in enumerate(sector.columns):
            for node in nodes:
                x, y = places[(column, node.row)]
                known = column <= here + 1 or run.revealed or node.kind in ("boss", "station") or wide
                color = FACTION_INK[node.faction] if node.kind in ("fight", "elite", "boss") else {"event": SENSOR, "station": SHIELD, "field": ENGINE}.get(node.kind, INK)
                if node in options:
                    index = options.index(node)
                    self._node_glow(canvas, x, y, color, 0.8 + 0.2 * math.sin(self.clock * 5) if index == cursor else 0.4)
                    canvas.text(x, y, MARKS[node.kind], (255, 255, 255) if index == cursor else color)
                    canvas.text(x + 2, y, str(index + 1), INK)
                    spots.append((y - 1, y + 1, index))
                elif node is run.node:
                    canvas.text(x, y, "▸", INK)
                else:
                    canvas.text(x, y, MARKS[node.kind] if known else "·", mix(color, NIGHT, 0.45) if column > here else FAINT)
        y = area_bottom + 2
        width = min(cols - x0 * 2, 96)
        for index, node in enumerate(options):
            color = FACTION_INK[node.faction] if node.kind in ("fight", "elite", "boss") else {"event": SENSOR, "station": SHIELD, "field": ENGINE}.get(node.kind, INK)
            label = NODE_NAMES[node.kind] if node.kind != "boss" else KINDS[BOSSES[node.faction]].name
            if node.kind in ("fight", "elite"):
                label += ", {}".format(FACTIONS[node.faction].name)
            chosen = index == cursor
            text = {"fight": FACTIONS[node.faction].tactic, "elite": "Bigger waves, 50% more salvage and a better module.", "event": "Somebody is transmitting. No fight unless you pick one.",
                    "station": "Repairs, seekers and parts for salvage.", "field": "Rocks and cargo crates. No module, but good salvage.", "boss": BOSS_LINES[BOSSES[node.faction]][0]}[node.kind]
            canvas.text(x0, y, str(index + 1), INK if chosen else DIM)
            canvas.text(x0 + 3, y, label, color if chosen else mix(color, NIGHT, 0.35))
            spots.append((y, y, index))
            y += 1
            if chosen:
                for row in wrap(text, width - 3):
                    canvas.text(x0 + 3, y, row, DIM)
                    y += 1
        self.ship_line(canvas, run, x0, rows - (3 if wide else 5), width)
        return spots

    def _node_glow(self, canvas: Canvas, x: int, y: int, color: RGB, level: float) -> None:
        for dy in range(-3, 4):
            for dx in range(-6, 8):
                d = math.sqrt((dx - 0.5) ** 2 / 4 + (dy - 0.0) ** 2) / 3.4
                if d < 1:
                    canvas.glow(x * 2 + dx, y * 2 + dy, color, level * (1 - d) ** 2 * 0.8)

    def _thread(self, canvas: Canvas, x0: int, y0: int, x1: int, y1: int, color: RGB, level: float) -> None:
        steps = max(1, (x1 - x0) * 2)
        for i in range(4, steps - 2):
            t = i / steps
            ease = t * t * (3 - 2 * t)
            if i % 3 != 2:
                canvas.glow(round(x0 * 2 + (x1 - x0) * 2 * t), round((y0 + (y1 - y0) * ease) * 2), color, level * 0.6)

    def draft(self, canvas: Canvas, run: Run, cursor: int) -> List[Tuple[int, int, int]]:
        x, y, width = self._frame(canvas)
        y = self._title(canvas, x, y, "Fit one module" if run.picks == 1 else "Fit two modules", "The rest are left behind. Press X to take 12 salvage instead.", width)
        items = []
        for module in run.draft:
            spec = MODULES[module]
            owned = run.ship.has(module)
            items.append((spec.name + (" (you have {})".format(owned) if owned else "") + (", rare" if spec.rare else ""), spec.text, True, ENGINE if spec.rare else INK))
        spots = self._choices(canvas, x, y, width, items, cursor)
        self.ship_line(canvas, run, x, canvas.rows - 5, width)
        return spots

    def event(self, canvas: Canvas, run: Run, cursor: int) -> List[Tuple[int, int, int]]:
        assert run.node is not None
        event = EVENTS[run.node.event]
        x, y, width = self._frame(canvas)
        y = self._title(canvas, x, y, event.name, event.text, width, SENSOR)
        items = []
        for index, choice in enumerate(event.choices):
            text = choice.text
            if event.id == "graveyard" and index == 0:
                text = "+16 salvage. {:.0f}% chance of a mine: lose 14 hull.".format(100 * run.dig_risk())
            enabled = run.meets(choice.need)
            if choice.need and not enabled:
                what, amount = choice.need.split(":")
                text += " Needs {} {}.".format(amount, what if amount != "1" else what.rstrip("s"))
            items.append((choice.label, text, enabled, SENSOR))
        spots = self._choices(canvas, x, y, width, items, cursor)
        self.ship_line(canvas, run, x, canvas.rows - 5, width)
        return spots

    def report(self, canvas: Canvas, run: Run) -> List[Tuple[int, int, int]]:
        x, y, width = self._frame(canvas)
        y += 2
        for row in wrap(run.report, width):
            canvas.text(x, y, row, INK)
            y += 1
        canvas.text(x, y + 2, "Enter to go on", DIM)
        self.ship_line(canvas, run, x, canvas.rows - 5, width)
        return [(0, canvas.rows, 0)]

    def station(self, canvas: Canvas, run: Run, cursor: int) -> List[Tuple[int, int, int]]:
        x, y, width = self._frame(canvas)
        y = self._title(canvas, x, y, "Station", "They take salvage. You have {}.".format(run.salvage), width, SHIELD)
        items = []
        for index, (item, name, price) in enumerate(run.stock):
            detail = MODULES[item].text if item in MODULES else ""
            items.append(("{}, {}".format(name, price), detail, run.can_buy(index), SHIELD))
        items.append(("Undock", "", True, INK))
        spots = self._choices(canvas, x, y, width, items, cursor)
        self.ship_line(canvas, run, x, canvas.rows - 5, width)
        return spots

    # Before and after

    def wordmark(self, canvas: Canvas, x: int, y: int, scale: int = 2) -> int:
        """The name in pixels, each letter the colour of a hotter or cooler star, from class O to class M."""
        cursor = x * 2
        name = "STARFIELD"
        for index, letter in enumerate(name):
            color = black_body(round(30000 * (0.108 ** (index / (len(name) - 1))), -2))
            glyph = WORDMARK[letter]
            for row, bits in enumerate(glyph):
                for column, bit in enumerate(bits):
                    if bit == "1":
                        canvas.block(cursor + column * scale, y * 2 + row * (scale // 2 or 1), scale, scale // 2 or 1, color)
            cursor += (len(glyph[0]) + 1) * scale
        return (cursor - x * 2) // 2

    def title(self, canvas: Canvas, options: Sequence[Tuple[str, str]], cursor: int, hull: str, best: int, flights: int, depth: int, doctrine: str) -> List[Tuple[int, int, int]]:
        cols, rows = canvas.cols, canvas.rows
        wide = cols >= 100
        spec = HULLS[hull]
        if wide:
            canvas.dim(0, 0, 58, rows, 26)
            canvas.dim(58, 0, 4, rows, 45)
            canvas.dim(62, 0, 4, rows, 70)
            x, y = 6, max(2, rows // 9)
            self.wordmark(canvas, x, y, 2 if rows < 36 else 2)
        else:
            canvas.dim(0, 0, cols, 8, 40)
            canvas.dim(0, rows - 22, cols, 22, 24)
            x, y = 2, 2
            self.wordmark(canvas, x, y, 2 if cols * 2 > 104 else 1)
        y += 5
        if wide:
            y += 1
        spots = []
        if not wide:
            y = rows - 21
        for index, (label, detail) in enumerate(options):
            chosen = index == cursor
            canvas.text(x, y, "▸" if chosen else " ", ENGINE)
            canvas.text(x + 2, y, label, INK if chosen else DIM)
            spots.append((y, y, index))
            y += 1
            if chosen:
                for row in wrap(detail, 48 if wide else cols - 6):
                    canvas.text(x + 2, y, row, FAINT if not wide else DIM)
                    y += 1
        y = rows - (13 if wide else 10)
        canvas.text(x, y, "< {} >".format(spec.name), INK)
        for index, row in enumerate(wrap(spec.line, 48 if wide else cols - 4)):
            canvas.text(x, y + 1 + index, row, DIM)
        y += 1 + len(wrap(spec.line, 48 if wide else cols - 4))
        rows_of = (("Hull", spec.hull / 130, "{:.0f}".format(spec.hull)), ("Shield", spec.shield / 72, "{:.0f}".format(spec.shield)),
                   ("Guns", spec.damage / spec.interval / 10, "{:.1f} per s".format(spec.damage / spec.interval)))
        for index, (name, share, value) in enumerate(rows_of):
            canvas.text(x, y + index, name, DIM)
            self._bar(canvas, x + 8, y + index, 16, share, (INK, SHIELD, GUN)[index])
            canvas.text(x + 26, y + index, value, DIM)
        y += len(rows_of)
        canvas.text(x, y, spec.trait, DIM)
        if wide:
            fit = DOCTRINES[doctrine][0]
            canvas.text(x, y + 2, "{}, depth {}: {}".format(fit, depth, DEPTHS[depth][0].lower()), DIM)
            words = "Best {:,} in {} flight{}".format(best, flights, "" if flights == 1 else "s") if flights else "No flights logged yet"
            canvas.text(x, y + 3, words, DIM)
            canvas.text(x, rows - 2, "W S choose   A D hull   Enter go   H manual   Esc quit", FAINT)
        return spots

    def debrief(self, canvas: Canvas, run: Run, status: str, marks: int, share: str) -> List[Tuple[int, int, int]]:
        x, y, width = self._frame(canvas)
        won = run.phase == "won"
        canvas.text(x, y, "You made it across" if won else "Lost with all hands", SHIELD if won else GUN)
        last = run.log[-1] if run.log else ""
        for index, row in enumerate(wrap(last, width)):
            canvas.text(x, y + 1 + index, row, DIM)
        y += 2 + len(wrap(last, width))
        # The way you came, one mark per stop.
        cursor = x
        for sector, kind, result in run.path:
            color = GUN if result == "lost" else {"fight": INK, "elite": ENGINE, "boss": SHIELD}.get(kind, DIM)
            canvas.text(cursor, y, MARKS[kind], color)
            cursor += 2
            if cursor > x + width - 2:
                cursor, y = x, y + 1
        y += 2
        minutes, seconds = divmod(run.ticks // 60, 60)
        facts = (("Score", "{:,}".format(run.score)), ("Kills", str(run.kills)), ("Flagships", "{} of {}".format(run.bosses, SECTORS) if run.header.mode != "endless" else str(run.bosses)),
                 ("Time in combat", "{}:{:02d}".format(minutes, seconds)), ("Accuracy", "{:.0f}%".format(min(100, 100 * run.hits / max(1, run.fired)))),
                 ("Near misses", str(run.grazes)), ("Longest chain", str(run.best_chain)), ("Power moves", str(run.reroutes)))
        for index, (name, value) in enumerate(facts):
            canvas.text(x, y, name, DIM)
            canvas.text(x + 17, y, value, INK)
            y += 1
        y += 1
        canvas.text(x, y, "{} marks for the hangar.".format(marks) if marks else "Watching the autopilot earns nothing.", ENGINE)
        if status:
            for index, row in enumerate(wrap(status, width)):
                canvas.text(x, y + 1 + index, row, DIM)
            y += len(wrap(status, width))
        y += 2
        canvas.text(x, y, "R fly again   N new seed   S save the log   Esc deck", INK if canvas.cols >= 60 else DIM)
        if share:
            for index, row in enumerate(wrap(share, width)):
                canvas.text(x, y + 1 + index, row, SHIELD)
        return []

    def hangar(self, canvas: Canvas, marks: int, unlocked: Sequence[str], items: Sequence[Tuple[str, str, str, int, str]], cursor: int) -> List[Tuple[int, int, int]]:
        x, y, width = self._frame(canvas)
        canvas.text(x, y, "Hangar", INK)
        canvas.text(x, y + 1, "{} marks. You earn them every flight, won or lost.".format(marks)[:width], ENGINE)
        y += 3
        spots = []
        for index, (_, name, detail, price, state) in enumerate(items):
            chosen = index == cursor
            canvas.text(x, y, "▸" if chosen else " ", ENGINE)
            canvas.text(x + 2, y, name, INK if chosen or state == "fitted" else DIM)
            words = state or "{} marks".format(price)
            canvas.text(x + width - len(words), y, words, SHIELD if state else ENGINE if price <= marks else FAINT)
            spots.append((y, y, index))
            y += 1
            if chosen:
                for row in wrap(detail, width - 4):
                    canvas.text(x + 2, y, row, DIM)
                    y += 1
        canvas.text(x, canvas.rows - 2, "Enter buys or fits   Esc back", FAINT)
        return spots

    def manual(self, canvas: Canvas, paused: bool) -> None:
        x, y, width = self._frame(canvas)
        canvas.text(x, y, "Paused" if paused else "Manual", INK)
        y += 2
        keys = (("W A S D", "Fly. The mouse works too."), ("Space", "Fire. T makes the guns fire on their own."), ("Q", "Launch a seeker when locked"), ("E", "Nova, when the spectrum is lit"),
                ("F", "Dash. Nothing can hit you during it."), ("1 2 3 4", "Send a pip of power to that system"), ("0", "Even out the power"), ("P or Esc", "Pause. Then X ends the run."))
        for key, words in keys:
            canvas.text(x, y, key, INK)
            for index, row in enumerate(wrap(words, width - 11)):
                canvas.text(x + 11, y + index, row, DIM)
            y += len(wrap(words, width - 11))
        y += 1
        systems = ("Sensors show where shots will land, sooner. They lock seekers and find weak points.", "Shields recharge faster and hold more.",
                   "Engines fly faster and recharge the dash.", "Guns fire faster and cool faster.")
        for system, words in enumerate(systems):
            canvas.text(x, y, str(system + 1), SYSTEM_INK[system])
            for row in wrap(words, width - 3):
                canvas.text(x + 3, y, row, DIM)
                y += 1
        y += 1
        for row in wrap("Line up with a ship to hit it. A ring shows where a shot will land. Be somewhere else when it closes.", width):
            canvas.text(x, y, row, INK)
            y += 1
