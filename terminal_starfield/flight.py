"""A flight: a run plus every command given to it, which is enough to fly it again exactly.

The file is plain text. A header, one command per word, and the result it should end with. Anyone
can re-run it and check the score, watch it, or turn it into an asciinema cast.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, Iterator, List, Tuple

from .campaign import RULESET, SECTORS, Header, Run
from .content import HULLS

FORMAT = "terminal-starfield flight 1"
MAX_FILE = 4_000_000
MAX_COMMANDS = 400_000
NAMES = {"steer": "s", "point": "p", "fire": "f", "auto": "a", "route": "r", "balance": "b", "dash": "d", "seeker": "m", "nova": "n", "choose": "c", "skip": "x"}
LETTERS = {letter: name for name, letter in NAMES.items()}


class FlightFileError(ValueError):
    """The file is not a flight this version can fly."""


class Flight:
    """Wraps a run and writes down what it is told."""

    def __init__(self, header: Header) -> None:
        self.run = Run(header)
        self.commands: List[Tuple[int, str, int, int]] = []

    def command(self, name: str, a: int = 0, b: int = 0) -> bool:
        # Refused commands are kept too: refusing them is part of what has to be repeated.
        self.commands.append((self.run.ticks, name, int(a), int(b)))
        return self.run.command(name, int(a), int(b))

    def step(self) -> None:
        self.run.step()

    def result(self) -> Dict[str, Any]:
        run = self.run
        return dict(phase=run.phase, score=run.score, ticks=run.ticks, kills=run.kills, hull=repr(run.ship.hull))

    def dumps(self) -> str:
        header = self.run.header
        words, last = [], 0
        for tick, name, a, b in self.commands:
            word = ("" if tick == last else str(tick - last)) + NAMES[name]
            if a or b:
                word += str(a)
            if b:
                word += "," + str(b)
            words.append(word)
            last = tick
        rows, row = [], ""
        for word in words:
            if len(row) + len(word) > 100:
                rows.append(row)
                row = word
            else:
                row = row + " " + word if row else word
        rows.append(row)
        top = dict(ruleset=RULESET, seed=header.seed, hull=header.hull, mode=header.mode, depth=header.depth, doctrine=header.doctrine,
                   unlocked=list(header.unlocked), day=header.day)
        return "\n".join([FORMAT, json.dumps(top)] + rows + [json.dumps(self.result())]) + "\n"


def loads(text: str) -> Tuple[Header, List[Tuple[int, str, int, int]], Dict[str, Any]]:
    """Parse a flight file. Everything in it is checked before it is used."""
    if len(text) > MAX_FILE:
        raise FlightFileError("the file is too large")
    rows = text.strip().split("\n")
    if len(rows) < 3 or rows[0] != FORMAT:
        raise FlightFileError("this is not a flight file")
    try:
        top, result = json.loads(rows[1]), json.loads(rows[-1])
        if top["ruleset"] != RULESET:
            raise FlightFileError("it was flown under ruleset {}, and this is {}".format(str(top["ruleset"])[:12], RULESET))
        header = Header(int(top["seed"]), str(top["hull"]), str(top["mode"]), int(top["depth"]), str(top["doctrine"]),
                        tuple(str(item) for item in top["unlocked"])[:40], str(top["day"])[:10])
        if header.hull not in HULLS or not 0 <= header.depth <= 5 or not isinstance(result, dict):
            raise FlightFileError("the header is damaged")
        commands, tick = [], 0
        for word in " ".join(rows[2:-1]).split():
            digits = 0
            while digits < len(word) and word[digits].isdigit():
                digits += 1
            tick += int(word[:digits] or 0)
            name = LETTERS[word[digits]]
            first, _, second = word[digits + 1:].partition(",")
            commands.append((tick, name, int(first or 0), int(second or 0)))
            if len(commands) > MAX_COMMANDS:
                raise FlightFileError("the file is too large")
    except FlightFileError:
        raise
    except (KeyError, IndexError, TypeError, ValueError, RecursionError) as error:
        raise FlightFileError("the file is damaged") from error
    return header, commands, result


class Replay:
    """Flies a recorded flight again, one tick at a time."""

    def __init__(self, header: Header, commands: List[Tuple[int, str, int, int]]) -> None:
        self.flight = Flight(header)
        self.pending = commands
        self.cursor = 0

    @property
    def run(self) -> Run:
        return self.flight.run

    def due(self) -> Iterator[Tuple[str, int, int]]:
        """Commands for this moment."""
        while self.cursor < len(self.pending) and self.pending[self.cursor][0] <= self.run.ticks and not self.run.over:
            tick, name, a, b = self.pending[self.cursor]
            self.cursor += 1
            yield name, a, b

    @property
    def finished(self) -> bool:
        return self.run.over or (self.cursor >= len(self.pending) and self.run.phase != "battle")

    def advance(self) -> None:
        for command in self.due():
            self.flight.command(*command)
        self.flight.step()


def verify(text: str) -> Tuple[bool, Dict[str, Any], Dict[str, Any]]:
    """Fly a file from its first command and compare the ending with the one it claims."""
    header, commands, claimed = loads(text)
    replay = Replay(header, commands)
    limit = (commands[-1][0] if commands else 0) + 60 * 60
    while not replay.finished and replay.run.ticks < limit:
        replay.advance()
        if replay.run.battle is not None:
            replay.run.battle.events.clear()
    found = replay.flight.result()
    return found == claimed, found, claimed


def daily(day: str) -> Header:
    """Everyone who flies on the same UTC date gets the same sky, the same ship and no unlocks."""
    try:
        when = date.fromisoformat(day)
    except ValueError as error:
        raise FlightFileError("the day must look like 2026-12-23") from error
    number = when.toordinal()
    return Header(seed=number * 7919 % 1_000_003, hull=tuple(HULLS)[number % len(HULLS)], mode="daily", day=when.isoformat())


def share_text(run: Run) -> str:
    """The run in a few lines you can paste anywhere."""
    marks = {"fight": "+", "elite": "#", "event": "?", "station": "=", "field": "^", "boss": "*"}
    sectors: Dict[int, str] = {}
    for sector, kind, result in run.path:
        sectors[sector] = sectors.get(sector, "") + ("x" if result == "lost" else marks[kind])
    header = run.header
    minutes, seconds = divmod(run.ticks // 60, 60)
    if run.phase == "won":
        ending = "made it across"
    else:
        ending = "reached sector {}{}".format(run.sector.index + 1, "" if header.mode == "endless" else " of {}".format(SECTORS))
    title = "daily {}".format(header.day) if header.mode == "daily" else "seed {}".format(header.seed)
    again = "--daily {}".format(header.day) if header.mode == "daily" else "--seed {} --ship {}{}".format(
        header.seed, header.hull, " --mode endless" if header.mode == "endless" else "")
    return "\n".join((
        "Terminal Starfield, {}, {}".format(title, HULLS[header.hull].name),
        "{:,} points, {} in {}:{:02d}".format(run.score, ending, minutes, seconds),
        " / ".join(sectors[index] for index in sorted(sectors)) or "no stops made",
        "starfield {}".format(again)))
