"""The rules: same commands, same run. Every stop can be reached and every choice can be made."""

import ast
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import terminal_starfield
from terminal_starfield import cli
from terminal_starfield.app import App, Release, Settings
from terminal_starfield.campaign import COLUMNS, Header, Run, build_sector
from terminal_starfield.content import EVENTS, FACTIONS, GUNS, HULLS, SHIELDS
from terminal_starfield.flight import Flight, FlightFileError, daily, loads, share_text, verify
from terminal_starfield.pilot import Pilot, fly
from terminal_starfield.sim import Battle, Ship
from terminal_starfield.terminal import BLUR, DRAWN, HOLDS, KeyDecoder

PACKAGE = Path(terminal_starfield.__file__).parent


def flown(seed=5, hull="vanguard", ticks=None):
    """A flight the autopilot flew, with its commands written down."""
    flight, pilot = Flight(Header(seed, hull)), Pilot("regular", seed=seed)
    while not flight.run.over and (ticks is None or flight.run.ticks < ticks):
        for command in pilot.act(flight.run):
            flight.command(*command)
        flight.step()
        if flight.run.battle:
            flight.run.battle.events.clear()
    return flight


class Determinism(unittest.TestCase):
    def test_the_same_commands_give_the_same_run(self):
        first, second = flown(ticks=4000), flown(ticks=4000)
        self.assertEqual(first.commands, second.commands)
        self.assertEqual(first.run.battle.signature(), second.run.battle.signature())
        self.assertNotEqual(flown(seed=6, ticks=4000).run.battle.signature(), first.run.battle.signature())

    def test_the_rules_only_use_arithmetic_that_is_exact_everywhere(self):
        # Library sine and cosine differ in the last bit between platforms, and a browser must agree with a Mac.
        for name in ("sim.py", "campaign.py", "dmath.py", "content.py"):
            for node in ast.walk(ast.parse((PACKAGE / name).read_text())):
                if isinstance(node, ast.ImportFrom) and node.module == "math":
                    self.assertLessEqual({alias.name for alias in node.names}, {"sqrt", "floor"}, name)
                if isinstance(node, ast.Import):
                    self.assertFalse({alias.name for alias in node.names} & {"math", "random", "time"}, name)


class Flights(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.flight = flown()
        cls.text = cls.flight.dumps()

    def test_a_saved_flight_flies_again_to_the_same_ending(self):
        same, found, claimed = verify(self.text)
        self.assertTrue(same, (found, claimed))

    def test_an_edited_score_is_caught(self):
        rows = self.text.strip().split("\n")
        ending = json.loads(rows[-1])
        ending["score"] += 1
        self.assertFalse(verify("\n".join(rows[:-1] + [json.dumps(ending)]))[0])

    def test_damaged_files_are_refused(self):
        rows = self.text.split("\n")
        for bad in ("", "hello", "\n".join([rows[0], "{}", "", "{}"]), "\n".join(rows[:2] + ["12z4"] + rows[-2:]), self.text.replace('"vanguard"', '"death star"'),
                    self.text.replace('"5.0"', '"4.0"')):
            with self.subTest(bad=bad[:40]), self.assertRaises(FlightFileError):
                loads(bad)

    def test_shared_text_names_the_command_that_flies_the_same_sky(self):
        self.assertIn("starfield --seed 5 --ship vanguard", share_text(self.flight.run))
        self.assertTrue(share_text(self.flight.run).isascii())

    def test_a_replay_becomes_an_asciinema_recording(self):
        with tempfile.TemporaryDirectory() as folder:
            source, cast = Path(folder) / "a.flight", Path(folder) / "a.cast"
            short = flown(ticks=300)
            source.write_text(short.dumps())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["--replay", str(source), "--cast", str(cast), "--size", "40x16", "--fps", "5"]), 0)
            rows = [json.loads(row) for row in cast.read_text().splitlines()]
        self.assertEqual((rows[0]["version"], rows[0]["width"], rows[0]["height"]), (2, 40, 16))
        self.assertGreater(len(rows), 20)
        self.assertEqual([row[0] for row in rows[1:]], sorted(row[0] for row in rows[1:]))


class Campaign(unittest.TestCase):
    def test_every_stop_can_be_reached_and_every_column_is_a_choice(self):
        for seed in range(300):
            sector = build_sector(seed, seed % 3, tuple(FACTIONS))
            reached = {0: set(range(len(sector.columns[0])))}
            for column in range(COLUMNS):
                reached[column + 1] = {row for node in sector.columns[column] if node.row in reached[column] for row in node.links}
                self.assertGreater(len({node.kind for node in sector.columns[column]}), 1)
            for column, nodes in enumerate(sector.columns):
                self.assertEqual(reached[column], {node.row for node in nodes}, seed)

    def test_every_answer_to_every_signal_leads_somewhere(self):
        for event in EVENTS.values():
            for index, choice in enumerate(event.choices):
                with self.subTest(event=event.id, choice=index):
                    for seed in range(12):
                        run = Run(Header(seed))
                        node = next(n for column in run.sector.columns for n in column if n.kind == "event")
                        node.event, run.node, run.phase, run.salvage = event.id, node, "event", 200
                        accepted = run.command("choose", index)
                        self.assertEqual(accepted, run.meets(choice.need))
                        self.assertIn(run.phase, ("report", "battle", "draft", "chart", "event"))

    def test_the_daily_run_is_the_same_for_everyone(self):
        self.assertEqual(daily("2026-12-23"), daily("2026-12-23"))
        self.assertNotEqual(daily("2026-12-23").seed, daily("2026-12-24").seed)
        self.assertEqual(daily("2026-12-23").unlocked, ())
        with self.assertRaises(FlightFileError):
            daily("yesterday")


class Ships(unittest.TestCase):
    def test_power_is_never_created_or_lost(self):
        for hull in HULLS:
            battle = Battle(Ship(hull), [[("jackal", 3)]], 3)
            total = battle.ship.reactor
            for step in range(900):
                if step % 7 == 0:
                    battle.route(step // 7 % 4)
                battle.step()
                self.assertEqual(sum(battle.ship.pips) + len(battle.ship.transit), total)

    def test_power_does_what_the_panel_says(self):
        def shield_after(pips):
            battle = Battle(Ship("vanguard"), [[]], 1)
            battle.wave_clock = 1e9
            battle.ship.pips[:] = pips
            battle.ship.shield, battle.ship.regen_delay = 0.0, 0.0
            for _ in range(60):
                battle.step()
            return battle.ship.shield
        low, high = [2, 0, 2, 4], [2, 4, 2, 0]
        self.assertEqual((low[SHIELDS], high[GUNS]), (0, 0))
        self.assertEqual(shield_after(low), 0.0)
        self.assertGreater(shield_after(high), 10.0)

    def test_a_better_pilot_gets_further(self):
        def stops(skill):
            return sum(fly(Run(Header(seed)), Pilot(skill, seed=seed)).stops for seed in range(1, 7))
        self.assertGreater(stops("expert"), stops("novice"))


class Hands(unittest.TestCase):
    def test_the_decoder_reads_keys_mouse_reports_and_split_sequences(self):
        decoder = KeyDecoder()
        self.assertEqual(decoder.feed(b"a\x1b[A", 0.0), ["a", "UP"])
        self.assertEqual(decoder.feed(b"\x1b[<0;12", 0.0), [])
        event = decoder.feed(b";7M", 0.01)[0]
        self.assertEqual((event.button, event.x, event.y, event.released), (0, 12, 7, False))
        self.assertEqual(decoder.feed(b"\x1b[12;5R\x1b[?11u\x1b[O", 0.02), [DRAWN, HOLDS, BLUR])
        self.assertEqual(decoder.feed(b"\x1b[119;1:1u\x1b[119;1:2u\x1b[119;1:3u", 0.03), ["w", Release("w")])
        self.assertEqual(decoder.feed(b"\x1b", 1.0), [])
        self.assertEqual(decoder.feed(b"", 1.05), ["ESC"])

    def test_holding_a_key_moves_the_ship_and_letting_go_stops_it(self):
        app = App(Settings(seed=5, mode="campaign"))
        app.handle("\r")
        while app.run.phase != "battle":
            app.handle("\r")
        for _ in range(12):
            app.handle("d")
            app.advance(1 / 30)
        moved = app.run.ship.x
        self.assertGreater(moved, 0.5)
        for _ in range(30):
            app.advance(1 / 30)
        self.assertEqual(app.run.battle.axis_x, 0)

    def test_every_screen_draws_at_every_reasonable_size(self):
        for screen in cli.SCREENS:
            for size in ("40x16", "80x24", "133x37"):
                with self.subTest(screen=screen, size=size):
                    out = io.StringIO()
                    with contextlib.redirect_stdout(out):
                        self.assertEqual(cli.main(["--snapshot", size, "--snapshot-screen", screen, "--ascii", "--no-color"]), 0)
                    rows = out.getvalue().rstrip("\n").split("\n")
                    cols, height = map(int, size.split("x"))
                    self.assertEqual((len(rows), {len(row) for row in rows}), (height, {cols}))


if __name__ == "__main__":
    unittest.main()
