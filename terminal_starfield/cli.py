"""Command line."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, List, Optional, Tuple

from . import __version__
from .app import App, Settings
from .campaign import Run
from .codec import SYNC_OFF, SYNC_ON, still
from .content import HULLS
from .flight import FlightFileError, Replay, daily, loads, verify
from .link import LEAST, PROBE, Pacer
from .records import FlightLogError, default_record_path, load_records
from .terminal import BLUR, DRAWN, HOLDS, TerminalSession

SCREENS = ("playing", "title", "chart", "draft", "event", "station", "boss", "debrief", "hangar", "manual")


def parse_size(value: str) -> Tuple[int, int]:
    try:
        width_text, height_text = value.lower().split("x", 1)
        width, height = int(width_text), int(height_text)
    except (ValueError, AttributeError):
        raise argparse.ArgumentTypeError("size must look like 100x30")
    if not (20 <= width <= 300 and 8 <= height <= 100):
        raise argparse.ArgumentTypeError("size must be between 20x8 and 300x100")
    return width, height


def parse_day(value: str) -> str:
    try:
        return daily(value).day
    except FlightFileError as error:
        raise argparse.ArgumentTypeError(str(error))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="starfield", description="A space roguelite drawn with text. No dependencies.")
    fly = parser.add_argument_group("flying")
    fly.add_argument("--mode", choices=("campaign", "endless", "daily", "zen"), help="skip the title screen")
    fly.add_argument("--zen", action="store_true", help="drift through the sky with nobody shooting")
    fly.add_argument("--daily", nargs="?", const="", type=lambda v: parse_day(v) if v else "", metavar="DAY", help="today's shared run, or the one for a past day")
    fly.add_argument("--seed", type=int, help="fly a particular sky")
    fly.add_argument("--ship", choices=tuple(HULLS), default="vanguard", help="starting hull (default: vanguard)")
    fly.add_argument("--demo", action="store_true", help="watch the autopilot; any key hands you the ship")
    guns = fly.add_mutually_exclusive_group()
    guns.add_argument("--auto-fire", action="store_true", default=None, help="guns fire when a target is lined up (T toggles)")
    guns.add_argument("--manual-fire", action="store_false", dest="auto_fire", help="guns fire only while Space is held")
    show = parser.add_argument_group("display")
    show.add_argument("--link", type=float, metavar="KB/S", help="never send more than this; without it the game measures the line")
    show.add_argument("--fps", type=int, choices=range(5, 61), default=30, metavar="N", help="pictures per second, 5-60 (default: 30)")
    show.add_argument("--colors", choices=("true", "256"), help="colour depth (default: what COLORTERM says)")
    show.add_argument("--ascii", action="store_true", help="plain ASCII characters only")
    show.add_argument("--no-color", action="store_true", help="no colour codes")
    show.add_argument("--no-trails", action="store_true", help="no star streaks")
    show.add_argument("--no-mouse", action="store_false", dest="mouse", help="leave the mouse to the terminal")
    show.add_argument("--mouse", action="store_true", default=True, help=argparse.SUPPRESS)
    logs = parser.add_argument_group("logs")
    logs.add_argument("--records", action="store_true", help="print your flight log as JSON")
    logs.add_argument("--record-file", type=Path, default=default_record_path(), metavar="PATH", help="where the flight log lives")
    logs.add_argument("--no-record", action="store_true", help="do not read or write the flight log")
    logs.add_argument("--replay", type=Path, metavar="FILE", help="watch a saved flight")
    logs.add_argument("--verify", type=Path, metavar="FILE", help="fly a saved flight again and check its score")
    logs.add_argument("--cast", type=Path, metavar="FILE", help="write an asciinema recording; with --replay it converts without playing")
    logs.add_argument("--size", type=parse_size, default=(100, 30), metavar="COLSxROWS", help="size for --replay --cast (default: 100x30)")
    still_ = parser.add_argument_group("stills")
    still_.add_argument("--snapshot", type=parse_size, metavar="COLSxROWS", help="print one frame and exit")
    still_.add_argument("--snapshot-screen", choices=SCREENS, default="playing", help="which screen to print")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    return parser


def settings_from(args: argparse.Namespace) -> Settings:
    mode = "zen" if args.zen else "daily" if args.daily is not None else args.mode or ""
    colors = args.colors or ("true" if os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit") or "direct" in os.environ.get("TERM", "") else "256")
    return Settings(seed=args.seed, hull=args.ship, mode=mode, day=args.daily or "", demo=args.demo, auto_fire=args.auto_fire,
                    ascii=args.ascii, color=not args.no_color, colors=colors, record_file=None if args.no_record else args.record_file, trails=not args.no_trails)


class Cast:
    """An asciinema v2 file."""

    def __init__(self, path: Path, size: Tuple[int, int]) -> None:
        self.file: IO[str] = open(path, "w", encoding="utf-8")
        self.file.write(json.dumps(dict(version=2, width=size[0], height=size[1], env=dict(TERM="xterm-256color"))) + "\n")

    def add(self, seconds: float, data: str) -> None:
        self.file.write(json.dumps([round(seconds, 4), "o", data]) + "\n")

    def close(self) -> None:
        self.file.close()


def save_flight(text: str) -> str:
    """Write a flight file next to where the player started the game."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = Path("starfield-{}.flight".format(stamp))
    try:
        path.write_text(text, encoding="utf-8")
    except OSError:
        return "Could not write {} here.".format(path)
    return "Saved {}. Watch it with --replay, check it with --verify.".format(path)


def play(args: argparse.Namespace, app: App) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("starfield needs a terminal. For one frame of output try --snapshot 100x30.", file=sys.stderr)
        return 2
    app.saver = save_flight
    pacer = Pacer(args.link * 1000 if args.link else 0)
    frame = 1.0 / args.fps
    cast = Cast(args.cast, TerminalSession.size()) if args.cast else None
    show_line = False
    sent = [0, 0.0, 0.0]        # bytes this second, when it started, last second's rate

    def readout() -> str:
        encoder = app.encoder
        return "{:.0f} KB/s, {:,} bytes in this frame, {} cells, {:.0f} ms round trip".format(
            sent[2] / 1000, getattr(encoder, "bytes", 0), getattr(encoder, "sent", 0), pacer.trip * 1000)

    with TerminalSession(args.mouse) as terminal:
        started = last = time.monotonic()
        due = started
        size = terminal.size()
        while True:
            now = time.monotonic()
            for event in terminal.read(max(0.0, due - now)):
                if event is DRAWN:
                    pacer.answered(time.monotonic(), getattr(app.encoder, "floor", 0) > 1)
                elif event is HOLDS:
                    app.true_keys = True
                elif event is BLUR:
                    app.axes.clear()
                    app.fire_until = 0.0
                elif event == "l":
                    show_line = not show_line
                    app.readout = readout if show_line else None
                elif not app.handle(event):      # type: ignore[arg-type]
                    if cast:
                        cast.close()
                    return 0
            now = time.monotonic()
            if now < due:
                continue
            due = max(due + frame, now)
            dt, last = min(0.25, now - last), now
            if terminal.resized or size != terminal.size():
                terminal.resized = False
                size = terminal.size()
                app.repaint()
            budget = pacer.budget(now, frame)
            # Still sending the last frame, or the line is full: the game goes on and this picture is skipped.
            if not terminal.write() or budget < LEAST:
                app.advance(dt)
                continue
            picture = app.frame(dt, size[0], size[1], budget - 24, coarse=pacer.rate * frame < 3000)
            if picture:
                data = (SYNC_ON + picture + SYNC_OFF + PROBE).encode()
                terminal.write(data)
                pacer.wrote(now, len(data))
                sent[0] += len(data)
                if cast:
                    cast.add(now - started, picture)
            if now - sent[1] >= 1.0:
                sent[2], sent[0], sent[1] = sent[0] / max(1e-3, now - sent[1]), 0, now


def replay_app(args: argparse.Namespace, path: Path) -> App:
    header, commands, _ = loads(path.read_text(encoding="utf-8"))
    settings = settings_from(args)
    settings.mode, settings.demo, settings.record_file = "", False, None
    app = App(settings)
    app.watch(Replay(header, commands))
    return app


def convert(args: argparse.Namespace) -> int:
    """Replay a flight into an asciinema file as fast as it will go."""
    app = replay_app(args, args.replay)
    app.encoder = None
    cols, rows = args.size
    cast = Cast(args.cast, args.size)
    frame, clock, over = 1.0 / args.fps, 0.0, 0.0
    budget = int(args.link * 1000 * frame) if args.link else 0
    while app.screen != "title" and over < 3.0 and clock < 7200:
        cast.add(clock, app.frame(frame, cols, rows, budget))
        clock += frame
        if app.screen == "debrief":
            over += frame
    cast.close()
    print("Wrote {} ({:.0f} s, {}x{}).".format(args.cast, clock, cols, rows))
    return 0


def snapshot(args: argparse.Namespace) -> str:
    """One frame of a chosen screen, always the same for the same options."""
    settings = settings_from(args)
    settings.record_file = None
    screen, settings.mode, settings.demo = args.snapshot_screen, "", False
    settings.seed = 42 if args.seed is None else args.seed
    settings.day = "2026-12-23"
    if args.colors is None:
        settings.colors = "true"
    app = App(settings)
    cols, rows = args.snapshot
    if screen in ("hangar", "manual"):
        app.screen = screen
    elif screen != "title":
        app.start("campaign", demo=True)
        run = app.run

        def there(run: Run) -> bool:
            battle = run.battle if run.phase == "battle" else None
            if screen == "playing":
                return battle is not None and battle.time > 9 and len(battle.foes) > 1 and len(battle.shots) > 1
            if screen == "boss":
                return battle is not None and battle.time > 9 and run.node is not None and run.node.kind == "boss"
            return run.phase == screen or run.over
        while not there(run):
            app.clock += 10.0
            app.tick()
            if run.battle is not None and not (run.phase == "battle" and run.battle.time > 7):
                run.battle.events.clear()
    for _ in range(24):
        canvas = app.draw(cols, rows, 1 / 30)
        if screen in ("playing", "boss"):
            app.advance(1 / 30)
    return still(canvas, not args.ascii, not args.no_color, settings.colors)


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    args.no_color = args.no_color or "NO_COLOR" in os.environ
    try:
        if args.records:
            print(json.dumps(load_records(args.record_file), indent=2))
            return 0
        if args.verify:
            same, found, claimed = verify(args.verify.read_text(encoding="utf-8"))
            print("{}: {:,} points in {} ticks.".format("Verified" if same else "Does not match", found["score"], found["ticks"]))
            if not same:
                print("The file claims {} points.".format(re.sub(r"[^\w.,-]", "", str(claimed.get("score")))[:20]))
            return 0 if same else 1
        if args.snapshot:
            print(snapshot(args))
            return 0
        if args.replay and args.cast:
            return convert(args)
        app = replay_app(args, args.replay) if args.replay else App(settings_from(args))
    except FlightLogError as error:
        print("Flight log unavailable: {}. The file was left as it is.".format(error), file=sys.stderr)
        return 2
    except (FlightFileError, OSError, UnicodeError) as error:
        print("Cannot use that file: {}.".format(error), file=sys.stderr)
        return 2
    try:
        code = play(args, app)
    except KeyboardInterrupt:
        code = 0
    summary = app.summary()
    if summary and code == 0:
        print(summary)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
