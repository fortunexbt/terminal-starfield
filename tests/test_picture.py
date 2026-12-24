"""The renderer's integer arithmetic, the encoder's promises, and the pacer that feeds it."""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from vt import Terminal  # noqa: E402

from terminal_starfield import swar  # noqa: E402
from terminal_starfield.app import App, Settings  # noqa: E402
from terminal_starfield.canvas import Canvas  # noqa: E402
from terminal_starfield.codec import Encoder, Truth, still  # noqa: E402
from terminal_starfield.link import LEAST, Pacer  # noqa: E402

COLS, ROWS = 60, 20


def fight(count, seed=5, cols=COLS, rows=ROWS):
    """Canvases from a real autopilot fight, with the instruments drawn on them."""
    app = App(Settings(seed=seed, mode="campaign", demo=True))
    while app.run.phase != "battle" or app.run.battle.time < 8:
        app.clock += 5
        app.tick()
        if app.run.battle:
            app.run.battle.events.clear()
    made = []
    for _ in range(count):
        app.advance(1 / 30)
        made.append(app.draw(cols, rows, 1 / 30))
    return made


class WholeFrameArithmetic(unittest.TestCase):
    """Every big-integer operation against the same thing done one lane at a time."""

    def setUp(self):
        rng = random.Random(4)
        self.lanes = 64
        self.a = [rng.randrange(0x8000) for _ in range(self.lanes)]

    def pack(self, values):
        return sum(value << 16 * i for i, value in enumerate(values))

    def unpack(self, value):
        return [value >> 16 * i & 0xFFFF for i in range(self.lanes)]

    def test_lanes_match_the_scalar_version(self):
        a, n = self.pack(self.a), self.lanes
        self.assertEqual(self.unpack(swar.share(a, n, 3)), [v >> 3 for v in self.a])
        self.assertEqual(self.unpack(swar.above(a, n, 208)), [max(0, v - 208) for v in self.a])
        self.assertEqual(self.unpack(swar.clamp_lanes(a, n, 8)), [min(v, 255) for v in self.a])

    def test_trails_reach_black(self):
        image = self.pack(self.a)
        for _ in range(200):
            image = swar.fade(image, self.lanes, 2)
        self.assertEqual(image, 0)

    def test_a_flash_never_reaches_the_spare_lane(self):
        # It did once: a nova lit all four lanes, and the encoder wrote blue values over 255.
        out = swar.develop(swar.fill(150, 64), 8, 2, 128)
        self.assertEqual(max(out[3::4]), 0)
        self.assertEqual(set(out[0::4]), {150})


class EncoderPromises(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.canvases = fight(24)

    def test_no_frame_exceeds_its_budget_and_the_terminal_shows_what_the_encoder_believes(self):
        for colors in ("true", "256"):
            for budget in (60, 270, 1100, 5000):
                with self.subTest(colors=colors, budget=budget):
                    encoder, terminal = Encoder(COLS, ROWS, colors), Terminal(COLS, ROWS)
                    for canvas in self.canvases:
                        data = encoder.encode(canvas, budget).encode()
                        self.assertLessEqual(len(data), budget)
                        self.assertEqual(len(data), encoder.bytes)
                        terminal.feed(data)
                        self.assertEqual(self.blocks(encoder, terminal.picture), self.blocks(encoder, encoder.shown))

    def blocks(self, encoder, picture):
        """The picture without cells that hold a character: those have one ink, not four quarters."""
        cells = []
        for index, char in enumerate(encoder.shown_chars):
            if not char and index not in encoder.unknown:
                a = (index // COLS * COLS * 4 + index % COLS * 2) * 4
                cells.append((bytes(picture[a:a + 8]), bytes(picture[a + COLS * 8:a + COLS * 8 + 8])))
        return cells

    def test_a_slow_line_keeps_most_of_a_picture_that_stops_moving(self):
        encoder, canvas = Encoder(COLS, ROWS), self.canvases[-1]
        first = None
        for _ in range(120):
            encoder.encode(canvas, 400)
            first = encoder.error(canvas) if first is None else first
        # It stops near 0.025 rather than at the 0.002 a line without a limit reaches. The README says so.
        self.assertLess(encoder.error(canvas), first / 8)

    def test_no_limit_draws_every_cell_and_a_second_look_costs_nothing(self):
        encoder, canvas = Encoder(COLS, ROWS), self.canvases[0]
        encoder.encode(canvas)
        self.assertLess(encoder.error(canvas), 0.012)
        self.assertLess(len(encoder.encode(canvas)), 200)

    def test_words_are_right_even_when_bytes_are_short(self):
        encoder, terminal = Encoder(COLS, ROWS), Terminal(COLS, ROWS)
        canvas = Canvas(COLS, ROWS)
        canvas.text(4, 3, "Shield 50", (240, 230, 210))
        for _ in range(12):
            terminal.feed(encoder.encode(canvas, 200).encode())
        self.assertEqual("".join(terminal.glyphs[3 * COLS + 4:3 * COLS + 13]), "Shield 50")

    def test_error_map_is_zero_only_for_the_same_picture(self):
        image = bytes(self.canvases[0].image)
        truth = Truth(image, COLS, ROWS)
        self.assertEqual(max(truth.errors(int.from_bytes(image, "little"))), 0)
        changed = bytearray(image)
        changed[:3] = bytes(255 - v for v in image[:3])
        errors = truth.errors(int.from_bytes(changed, "little"))
        self.assertGreater(errors[0], 0)
        self.assertEqual(max(errors[1:COLS]), 0)

    def test_plain_prints_hold_no_escapes_and_fit(self):
        rows = still(self.canvases[0], unicode=False, color=False).split("\n")
        self.assertEqual([len(row) for row in rows], [COLS] * ROWS)
        self.assertTrue(all(" " <= char <= "~" for row in rows for char in row))


class PacerTests(unittest.TestCase):
    def drive(self, speed, delay, seconds=20):
        """The pacer against a simulated line. Returns (rate used in the last half, worst queue in it)."""
        pacer, now, frame = Pacer(), 0.0, 1 / 30
        answers, sent, worst, ends = [], 0, 0.0, 0.0
        for index in range(int(seconds / frame)):
            now += frame
            while answers and answers[0] <= now:
                pacer.answered(answers.pop(0))
            size = pacer.budget(now, frame)
            if size >= LEAST:
                pacer.wrote(now, size)
                ends = max(ends, now) + size / speed
                answers.append(ends + delay)
                if now > seconds / 2:
                    sent += size
                    worst = max(worst, ends - now)
        return sent / (seconds / 2), worst

    def test_it_finds_the_speed_of_the_line_and_keeps_the_queue_short(self):
        for speed in (3_000, 12_000, 48_000, 250_000):
            for delay in (0.01, 0.12):
                with self.subTest(speed=speed, delay=delay):
                    rate, queue = self.drive(speed, delay)
                    self.assertGreater(rate, speed * 0.5)
                    self.assertLess(rate, speed * 1.02)
                    self.assertLess(queue, 0.45)

    def test_a_given_ceiling_is_never_passed(self):
        pacer = Pacer(16_000)
        for _ in range(50):
            pacer.wrote(0.0, 100)
            pacer.answered(0.001)
        self.assertLessEqual(pacer.rate, 16_000)


if __name__ == "__main__":
    unittest.main()
