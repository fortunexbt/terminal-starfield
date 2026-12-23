"""One player's session: screens, input and the frame loop, without knowing what it is drawn on.

cli.py runs it in a terminal and web/src/bridge.py runs it in a browser. Input arrives as events,
time arrives as seconds, and what comes back is a string for a terminal.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from random import SystemRandom
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union


from .campaign import RULESET, Header, Run
from .canvas import Canvas
from .codec import CharEncoder, Encoder
from .content import DEPTHS, DOCTRINES, HULLS, MODULES
from .flight import Flight, Replay, daily, share_text
from .hud import Hud
from .pilot import Pilot
from .records import FlightLogError, buy, empty_profile, load_records, record_run
from .scene import LAYERS, Scene
from .sim import AXIS_MAX, POINT_SCALE, STEP, Battle
from .spectrum import DIM, ENGINE, INK

MIN_COLS, MIN_ROWS = 40, 16
TAP, REPEAT = 0.26, 0.13            # how long a key counts as held in terminals that cannot report releases


@dataclass(frozen=True)
class MouseEvent:
    """A pointer in cells, counted from 1 like SGR reports."""

    button: int
    x: float
    y: float
    released: bool = False


@dataclass(frozen=True)
class Release:
    """A key came up. Only terminals with the kitty keyboard protocol, and the browser, send these."""

    key: str


@dataclass(frozen=True)
class Drag:
    """A finger moved this many cells. The ship moves with it instead of jumping under it."""

    x: float
    y: float


InputEvent = Union[str, MouseEvent, Release, Drag]
AXES = {"w": (0, -1), "s": (0, 1), "a": (-1, 0), "d": (1, 0), "UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
MENU = (("Fly", "Three sectors, three factions, three flagships. About seven minutes in the cockpit."),
        ("Daily run", ""),
        ("Endless", "Sectors keep coming and keep getting worse."),
        ("Hangar", "Spend marks on modules, fits and depth."),
        ("Drift", "Nobody shoots at you. Just the sky."),
        ("Manual", "Controls, and what the instruments mean."))


@dataclass
class Settings:
    seed: Optional[int] = None
    hull: str = "vanguard"
    mode: str = ""                          # start straight into campaign, endless, daily or zen
    day: str = ""
    demo: bool = False
    auto_fire: Optional[bool] = None
    skill: str = "expert"
    ascii: bool = False
    color: bool = True
    colors: str = "true"
    record_file: Optional[Path] = None      # None disables the log
    trails: bool = True


class App:
    def __init__(self, settings: Settings, today: Callable[[], str] = lambda: datetime.now(timezone.utc).date().isoformat()) -> None:
        self.settings, self.today = settings, today
        self.hull = settings.hull
        self.screen = "title"               # title, hangar, manual, run, debrief, zen
        self.cursor = 0
        self.paused = False
        self.flight: Optional[Flight] = None
        self.replay: Optional[Replay] = None
        self.pilot: Optional[Pilot] = None
        self.assisted = False               # the autopilot touched this flight
        self.depth, self.doctrine = 0, "standard"
        self.log: Dict[str, Any] = {"total_runs": 0, "best": None, "history": []}
        self.log_failed = False
        self.status = self.share = ""
        self.marks = 0
        self.hud = Hud()
        self.scene: Optional[Scene] = None
        self.encoder: Any = None
        self.canvas: Optional[Canvas] = None
        self.lag = 0.0
        self.clock = 0.0
        self.axes: Dict[str, float] = {}    # key -> when it stops counting as held
        self.fire_until = 0.0
        self.true_keys = False
        self.sent_axis = (0, 0)
        self.wanted: Optional[Tuple[float, float]] = None
        self.sent_point: Tuple[int, int] = (0, 0)
        self.next_point = 0
        self.auto = settings.auto_fire
        self.spots: List[Tuple[int, int, int]] = []
        self.heard: List[tuple] = []        # simulation events since the last look, for sound
        self.readout: Optional[Callable[[], str]] = None
        self.layers: Sequence[str] = LAYERS
        self.quiet = False                  # no panel, for looking at the sky
        self.hints: List[Tuple[float, str]] = []
        self.showcase = Run(Header(20261223, self.hull))
        self.rng = SystemRandom()
        self.saver: Optional[Callable[[str], str]] = None
        self._load_log()
        if settings.demo:
            self.start("campaign" if settings.mode in ("", "zen") else settings.mode, demo=True)
        elif settings.mode == "zen":
            self._drift()
        elif settings.mode:
            self.start(settings.mode)

    # Flights

    @property
    def run(self) -> Run:
        return self.flight.run if self.flight else self.showcase

    @property
    def profile(self) -> Dict[str, Any]:
        return self.log.get("profile") or empty_profile()

    def _load_log(self) -> None:
        if self.settings.record_file is None:
            return
        try:
            self.log = load_records(self.settings.record_file)
        except FlightLogError:
            self.log_failed = True

    def _fresh_seed(self) -> int:
        return self.settings.seed if self.settings.seed is not None else self.rng.randrange(1, 1_000_000)

    def start(self, mode: str, demo: bool = False, seed: Optional[int] = None) -> None:
        if mode == "daily":
            header = daily(self.settings.day or self.today())
        else:
            unlocked = tuple(sorted(item for item in self.profile["owned"] if item in MODULES)) if not demo else ()
            header = Header(self._fresh_seed() if seed is None else seed, self.hull, mode, self.depth, self.doctrine, unlocked)
        self.launch(Flight(header), demo)

    def launch(self, flight: Flight, demo: bool = False) -> None:
        self.flight, self.replay = flight, None
        self.pilot = Pilot(self.settings.skill, seed=flight.run.header.seed) if demo else None
        self.assisted = demo
        self.screen, self.paused, self.cursor, self.lag = "run", False, 0, 0.0
        self.status = self.share = ""
        self.wanted, self.sent_axis = None, (0, 0)
        self.hud = Hud()
        auto = self.auto if self.auto is not None else (demo or not self.true_keys)
        if auto and not demo:
            flight.command("auto", 1)
        first = not self.log["total_runs"] and not demo
        self.hints = [(0.8, "Fly with W A S D or the mouse"), (4.5, "Line up with a ship to hit it"),
                      (9.0, "A closing ring is a shot about to land. Move out of it."), (15.0, "2 sends power to shields, 4 to guns")] if first else []

    def watch(self, replay: Replay) -> None:
        self.launch(replay.flight, demo=True)
        self.replay, self.pilot = replay, None

    def _drift(self) -> None:
        self.flight = Flight(Header(self._fresh_seed(), self.hull))
        run = self.flight.run
        run.command("choose", 0)
        battle = Battle(run.ship, [[]], 1)
        battle.wave_clock = 1e9
        run.battle, run.phase = battle, "battle"
        self.screen, self.pilot, self.replay, self.paused = "zen", None, None, False

    def take_over(self) -> None:
        """The person at the keyboard has the ship from here."""
        self.pilot = None
        if self.flight and self.run.battle and self.run.battle.firing:
            self.flight.command("fire", 0)
        if self.flight and (self.auto if self.auto is not None else not self.true_keys):
            self.flight.command("auto", 1)
        self.hud.note("You have the ship", ENGINE, 2.4)

    def _finish(self) -> None:
        run = self.run
        self.screen, self.cursor = "debrief", 0
        self.marks = 0 if self.assisted else run.marks_earned()
        self.share = ""
        if self.replay is not None:
            self.status = "This was a replay."
            return
        if self.assisted:
            self.status = "The autopilot flew some of this, so it is not in your log."
            return
        if self.settings.record_file is None:
            self.status = "The flight log is off."
            return
        header = run.header
        entry = dict(id=uuid.uuid4().hex, finished_at=datetime.now(timezone.utc).isoformat(), mode=header.mode, ship=header.hull, seed=header.seed,
                     outcome="victory" if run.phase == "won" else "game_over", score=run.score, kills=run.kills, wave=run.stops, best_combo=run.best_chain,
                     seconds=round(run.ticks / 60, 2), ruleset=RULESET, accuracy=round(min(100.0, 100 * run.hits / max(1, run.fired)), 1),
                     grazes=run.grazes, bosses=run.bosses, depth=header.depth)
        if header.day:
            entry["day"] = header.day
        try:
            self.log = record_run(self.settings.record_file, entry, self.marks)
            best = self.log["best"]
            self.status = "Your best score yet." if best and best["id"] == entry["id"] else "Logged. Your best is {:,}.".format(best["score"])
        except FlightLogError:
            self.log_failed = True
            self.status = "The flight log could not be saved. What was there is untouched."

    # Input

    def handle(self, event: InputEvent) -> bool:
        """Apply one event. False means quit."""
        if event == "\x03":
            return False
        if isinstance(event, Release):
            self.true_keys = True
            self.axes.pop(event.key, None)
            if event.key == " ":
                self.fire_until = 0.0
            return True
        if isinstance(event, (MouseEvent, Drag)):
            self._pointer(event)
            return True
        key = event if len(event) > 1 else event.lower()
        if self.pilot is not None or self.replay is not None:
            if key in ("ESC", "q") and self.screen == "run":
                self.to_title()
                return True
            if self.screen == "run" and self.replay is None:
                self.take_over()
        if self.screen in ("title", "hangar", "manual", "debrief"):
            return getattr(self, "_key_" + self.screen)(key)
        if key in ("p", "ESC", "h", "?"):
            self.paused = not self.paused
            return True
        if self.paused:
            if key == "x":
                self.to_title()
            elif key in (" ", "\r", "\n"):
                self.paused = False
            return True
        if self.run.phase == "battle":
            self._key_battle(key)
        else:
            self._key_choice(key)
        return True

    def to_title(self) -> None:
        self.screen, self.flight, self.replay, self.pilot, self.cursor, self.paused = "title", None, None, None, 0, False
        self.showcase = Run(Header(20261223, self.hull))

    def _held(self, key: str) -> None:
        now = self.clock
        if self.true_keys:
            self.axes[key] = 1e18
        else:
            x, y = AXES[key]
            for other in [k for k in self.axes if (AXES[k][0] and x) or (AXES[k][1] and y)]:
                if AXES[other] != (x, y):
                    del self.axes[other]
            self.axes[key] = now + (REPEAT if self.axes.get(key, 0.0) > now else TAP)

    def _key_battle(self, key: str) -> None:
        flight = self.flight
        assert flight is not None
        if key in AXES:
            self._held(key)
            self.wanted = None
        elif key == " ":
            self.fire_until = 1e18 if self.true_keys else self.clock + 0.55
        elif key in "1234":
            if not flight.command("route", int(key) - 1):
                self.hud.note("That system is full", DIM, 0.9)
        elif key in "05":
            flight.command("balance")
        elif key in ("f", "b", "\t"):
            x, y = self._axis()
            flight.command("dash", x, y)
        elif key in ("q", "m"):
            if not flight.command("seeker"):
                ship = self.run.ship
                self.hud.note("No seekers left" if ship.seekers < 1 else "No lock yet", DIM, 1.0)
        elif key == "e":
            if not flight.command("nova"):
                self.hud.note("Nova at {:.0f}%".format(self.run.ship.nova), DIM, 1.0)
        elif key in ("t", "g"):
            self.auto = not self.run.auto_fire
            flight.command("auto", int(self.auto))
            self.hud.note("Guns fire on their own" if self.auto else "Hold Space to fire", INK, 1.6)
        elif key == "v":
            self.quiet = not self.quiet

    def _options(self) -> int:
        run = self.run
        return {"chart": len(run.reachable()), "draft": len(run.draft), "event": self._choices(), "station": len(run.stock) + 1, "report": 1}.get(run.phase, 0)

    def _choices(self) -> int:
        from .content import EVENTS
        node = self.run.node
        return len(EVENTS[node.event].choices) if node is not None and node.event else 0

    def _key_choice(self, key: str) -> None:
        count = self._options()
        if key in ("w", "a", "UP", "LEFT"):
            self.cursor = (self.cursor - 1) % max(1, count)
        elif key in ("s", "d", "DOWN", "RIGHT"):
            self.cursor = (self.cursor + 1) % max(1, count)
        elif key.isdigit() and 1 <= int(key) <= count:
            self._pick(int(key) - 1)
        elif key in ("\r", "\n", " "):
            self._pick(self.cursor)
        elif key == "x" and self.run.phase == "draft" and self.flight:
            self.flight.command("skip")
            self.cursor = 0

    def _pick(self, index: int) -> None:
        assert self.flight is not None
        phase = self.run.phase
        if self.flight.command("choose", index):
            self.heard.append(("pick",))
            if self.run.phase != phase or phase != "station":
                self.cursor = 0
            self.cursor = min(self.cursor, max(0, self._options() - 1))

    def _key_title(self, key: str) -> bool:
        if key == "q":
            return False
        if key in ("w", "UP"):
            self.cursor = (self.cursor - 1) % len(MENU)
        elif key in ("s", "DOWN"):
            self.cursor = (self.cursor + 1) % len(MENU)
        elif key in ("a", "LEFT", "d", "RIGHT"):
            names = list(HULLS)
            self.hull = names[(names.index(self.hull) + (1 if key in ("d", "RIGHT") else -1)) % len(names)]
        elif key in ("h", "?"):
            self.screen = "manual"
        elif key in ("\r", "\n", " "):
            self._menu(self.cursor)
        return True

    def _menu(self, index: int) -> None:
        self.heard.append(("pick",))
        if index == 0:
            self.start("campaign")
        elif index == 1:
            self.start("daily")
        elif index == 2:
            self.start("endless")
        elif index == 3:
            self.screen, self.cursor = "hangar", 0
        elif index == 4:
            self._drift()
        else:
            self.screen = "manual"

    def _key_manual(self, _key: str) -> bool:
        self.screen = "title"
        return True

    def hangar_items(self) -> List[Tuple[str, str, str, int, str]]:
        """(id, name, text, price, state) for everything marks can buy or that can be fitted."""
        profile = self.profile
        items = []
        for id_, (name, text, price) in DOCTRINES.items():
            owned = not price or id_ in profile["owned"]
            items.append((id_, name, text, price, "fitted" if self.doctrine == id_ else "owned" if owned else ""))
        for module in MODULES.values():
            if module.locked:
                items.append((module.id, module.name, module.text + " Joins the draft.", module.locked, "in the pool" if module.id in profile["owned"] else ""))
        for level in range(profile["depth"] + 1):
            items.append(("depth{}".format(level), "Depth {}, {}".format(level, DEPTHS[level][0].lower()), DEPTHS[level][1], 0, "set" if self.depth == level else "open"))
        return items

    def _key_hangar(self, key: str) -> bool:
        items = self.hangar_items()
        if key in ("ESC", "q", "x"):
            self.screen, self.cursor = "title", 3
        elif key in ("w", "a", "UP", "LEFT"):
            self.cursor = (self.cursor - 1) % len(items)
        elif key in ("s", "d", "DOWN", "RIGHT"):
            self.cursor = (self.cursor + 1) % len(items)
        elif key in ("\r", "\n", " "):
            id_, _, _, price, state = items[self.cursor]
            if id_.startswith("depth"):
                self.depth = int(id_[5:])
            elif id_ in DOCTRINES and state:
                self.doctrine = id_
            elif not state and self.settings.record_file is not None and not self.log_failed:
                try:
                    self.log = buy(self.settings.record_file, id_, price)
                    if id_ in DOCTRINES and id_ in self.profile["owned"]:
                        self.doctrine = id_
                except FlightLogError:
                    self.log_failed = True
        return True

    def _key_debrief(self, key: str) -> bool:
        mode, seed = self.run.header.mode, self.run.header.seed
        if key == "r":
            self.start(mode, seed=seed)
        elif key == "n":
            self.start("campaign" if mode == "daily" else mode, seed=None if self.settings.seed is None else self.rng.randrange(1, 1_000_000))
        elif key == "s" and self.flight:
            self.share = self.saver(self.flight.dumps()) if self.saver else ""
        elif key in ("ESC", "q", "\r", "\n"):
            self.to_title()
        return True

    # Pointer

    def _pointer(self, event: Union[MouseEvent, Drag]) -> None:
        scene, canvas = self.scene, self.canvas
        if scene is None or canvas is None:
            return
        if self.pilot is not None and self.screen == "run":
            if isinstance(event, MouseEvent) and (event.button & 32 or event.released):
                return
            self.take_over()
        battle = self.run.battle if self.run.phase == "battle" and self.screen in ("run", "zen") else None
        if isinstance(event, Drag):
            if battle is not None and not self.paused:
                ship = self.run.ship
                x, y = self.wanted or (ship.x, ship.y)
                near = scene.focal / 6.2
                self.wanted = (max(-7.0, min(7.0, x + event.x / near * 1.7)), max(-4.2, min(4.2, y + event.y * 2 / near * 1.9)))
            return
        moving, button = bool(event.button & 32), event.button & 3
        if battle is not None and not self.paused:
            row = event.y - 1
            if not moving and not event.released and row >= canvas.rows - self.hud.panel_rows(canvas):
                # A click on the instrument sends power to the nearest line.
                from .hud import column_x
                system = min(range(4), key=lambda s: abs(column_x(s, canvas.cols) + (6 if canvas.cols >= 100 else 0) - event.x))
                self._key_battle(str(system + 1))
                return
            if event.button & 64:
                return
            self.wanted = scene.steer_at(event.x - 0.5, (event.y - 0.5) * 2)
            self.axes.clear()
            if button == 0 and not moving:
                self.fire_until = 0.0 if event.released else 1e18
            elif button == 2 and not moving and not event.released:
                self._key_battle("q")
            return
        if moving or event.released or event.button & 64:
            return
        row = int(event.y) - 1
        for first, last, index in self.spots:
            if first <= row <= last:
                if self.screen in ("title", "hangar") or (self.screen == "run" and self.run.phase == "chart"):
                    if self.cursor != index:
                        self.cursor = index
                        return
                self.handle("\r") if self.screen != "run" else self._pick(index)
                return
        if self.screen == "manual":
            self.screen = "title"
        elif self.screen == "run" and self.paused:
            self.paused = False

    def _axis(self) -> Tuple[int, int]:
        now = self.clock
        x = y = 0
        for key, until in list(self.axes.items()):
            if until < now:
                del self.axes[key]
            else:
                x, y = x + AXES[key][0], y + AXES[key][1]
        return max(-1, min(1, x)) * AXIS_MAX, max(-1, min(1, y)) * AXIS_MAX

    def _controls(self) -> None:
        """Turn what is held right now into commands, only when something changed."""
        flight, run = self.flight, self.run
        battle = run.battle
        assert flight is not None and battle is not None
        firing = self.fire_until > self.clock
        if firing != battle.firing:
            flight.command("fire", int(firing))
        axis = self._axis()
        if axis != (battle.axis_x, battle.axis_y) and (axis != (0, 0) or battle.point is None):
            flight.command("steer", *axis)
        elif self.wanted is not None and axis == (0, 0) and run.ticks >= self.next_point:
            point = (int(self.wanted[0] * POINT_SCALE), int(self.wanted[1] * POINT_SCALE))
            if point != self.sent_point or battle.point is None:
                flight.command("point", *point)
                self.sent_point, self.next_point = point, run.ticks + 2

    # Time

    def advance(self, dt: float) -> None:
        """Move the world forward."""
        self.clock += dt
        self.hud.tick(dt)
        if self.screen not in ("run", "zen") or self.paused or self.flight is None:
            return
        self.lag = min(0.25, self.lag + dt)
        while self.lag >= STEP:
            self.lag -= STEP
            if not self.tick():
                break

    def tick(self) -> bool:
        """One simulation step with whoever is flying. False once the run is over."""
        flight = self.flight
        assert flight is not None
        run = flight.run
        if self.replay is not None:
            if run.phase != "battle" and self.clock < self.next_choice:
                return False
            before = run.phase
            for command in self.replay.due():
                flight.command(*command)
                if run.phase != "battle":
                    self.next_choice = self.clock + 1.1
                    return False
            if before != "battle" and run.phase == "battle":
                self.next_choice = 0.0
            if self.replay.finished and not run.over:
                self.to_title()
                return False
        elif self.pilot is not None:
            if run.phase == "battle" or self.clock >= self.next_choice:
                for command in self.pilot.act(run):
                    if run.phase != "battle":
                        self.next_choice = self.clock + 1.6
                    flight.command(*command)
                if run.phase != "battle":
                    return False
        elif run.phase == "battle":
            self._controls()
        phase = run.phase
        flight.step()
        if run.phase != phase:
            self.cursor = 0
            self.next_choice = self.clock + 1.6
            self.axes.clear()
            self.fire_until = 0.0
        if self.hints and run.battle is not None and run.ticks / 60 >= self.hints[0][0]:
            self.hud.note(self.hints.pop(0)[1], INK, 3.4)
        if run.over:
            self._finish()
            return False
        return run.phase == "battle"

    next_choice = 0.0

    # Pictures

    def _resize(self, cols: int, rows: int) -> None:
        if self.scene is None or (self.scene.cols, self.scene.rows) != (cols, rows):
            self.scene = Scene(cols, rows)
            settings = self.settings
            if settings.ascii or not settings.color:
                self.encoder = CharEncoder(cols, rows, settings.color, not settings.ascii, settings.colors)
            else:
                self.encoder = Encoder(cols, rows, settings.colors)

    def draw(self, cols: int, rows: int, dt: float, coarse: bool = False) -> Canvas:
        """The current screen as a canvas."""
        if cols < MIN_COLS or rows < MIN_ROWS:
            canvas = Canvas(cols, rows)
            canvas.centre(rows // 2, "Needs {} by {}".format(MIN_COLS, MIN_ROWS)[:cols], INK)
            canvas.centre(rows // 2 + 1, "This is {} by {}".format(cols, rows)[:cols], DIM)
            self.canvas, self.spots = canvas, []
            if self.encoder is None or (self.encoder.cols, self.encoder.rows) != (cols, rows):
                self.scene = None
                self.encoder = CharEncoder(cols, rows, False, False) if self.settings.ascii else Encoder(cols, rows, self.settings.colors)
            return canvas
        self._resize(cols, rows)
        scene, run, hud = self.scene, self.run, self.hud
        assert scene is not None
        battle = run.battle if self.screen in ("run", "zen") and run.phase == "battle" else None
        if battle is not None:
            hud.absorb(battle.events, run)
            self.heard += battle.events
        layers = self.layers if self.settings.trails else [layer for layer in self.layers if layer != "stars"]
        still = 0.0 if self.paused else dt
        image = scene.render(run, still, layers, coarse, self.hull if self.screen == "title" else "")
        if battle is not None:
            battle.events.clear()
        canvas = Canvas(cols, rows, image)
        self.spots = []
        screen = self.screen
        if screen == "title":
            best = self.log["best"]["score"] if self.log["best"] else 0
            menu = [(name, text or self._daily_line()) for name, text in MENU]
            self.spots = hud.title(canvas, menu, self.cursor, self.hull, best, self.log["total_runs"], self.depth, self.doctrine)
            if self.log_failed:
                canvas.text(2, rows - 1, "The flight log is unreadable. It was left alone."[:cols - 4], ENGINE)
        elif screen == "hangar":
            self.spots = hud.hangar(canvas, self.profile["marks"], self.profile["owned"], self.hangar_items(), self.cursor)
        elif screen == "manual":
            hud.manual(canvas, False)
        elif screen == "debrief":
            hud.debrief(canvas, run, self.status, self.marks, self.share)
        elif screen == "zen":
            if self.paused:
                hud.manual(canvas, True)
        elif run.phase == "battle":
            if not self.quiet:
                hud.panel(canvas, run, dt)
                if not self.paused:
                    hud.overlay(canvas, run, self.pilot is not None)
            if self.pilot is not None or self.replay is not None:
                words = "Replay, Esc leaves" if self.replay is not None else "Autopilot, press any key to fly"
                canvas.centre(1, " {} ".format(words)[:cols], DIM)
            if self.paused:
                hud.manual(canvas, True)
        elif run.phase == "report":
            self.spots = hud.report(canvas, run)
        elif not run.over:
            self.spots = getattr(hud, run.phase)(canvas, run, self.cursor)
        if self.readout is not None:
            canvas.text(1, 1, " {} ".format(self.readout())[:cols - 2], INK)
        self.canvas = canvas
        return canvas

    def _daily_line(self) -> str:
        day = self.settings.day or self.today()
        header = daily(day)
        best = self.profile["days"].get(day)
        return "Everyone flies the same sky in the {} on {}.{}".format(HULLS[header.hull].name, day, " Your best is {:,}.".format(best) if best else "")

    def frame(self, dt: float, cols: int, rows: int, budget: int = 0, coarse: bool = False) -> str:
        """Advance and return what to write to the terminal."""
        self.advance(dt)
        canvas = self.draw(cols, rows, dt, coarse)
        if isinstance(self.encoder, Encoder):
            # The ship and whoever it faces stay sharp when there are few bytes to go round.
            self.encoder.focus = self.scene.focus if self.scene is not None and self.run.phase == "battle" else []
        return self.encoder.encode(canvas, budget)

    def repaint(self) -> None:
        """Forget what the terminal shows, for example after it was cleared."""
        self.scene = None

    def summary(self) -> str:
        if self.flight is None or self.screen == "zen":
            return ""
        return share_text(self.run)


