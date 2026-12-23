#!/usr/bin/env python3
"""Fly the runs the web page plays, and write them as compressed terminal text.

    python3 tools/record_web.py            # everything in web/public/run
    python3 tools/record_web.py wide tall  # only the opening

The page plays wide.run.gz or tall.run.gz while Python loads, then Python flies the same run to the
same frame and carries on. That only works if this file and web/src/bridge.py step the game alike.
"""

import gzip
import json
import math
import os
import sys

sys.path[:0] = [os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.path.dirname(os.path.abspath(__file__))]
from codec_bench import HalfBlocks, compare, frames  # noqa: E402
from terminal_starfield.app import App, Settings  # noqa: E402
from terminal_starfield.canvas import Canvas  # noqa: E402
from terminal_starfield.codec import Encoder, Truth  # noqa: E402
from vt import Terminal  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "public", "run")
FPS = 30
OPENING = dict(wide=(144, 44), tall=(46, 40))
SEED, SPEED, SKIP, SECONDS, EVERY = 5, 64, 150, 34, 6


def write(name, header, parts):
    path = os.path.join(OUT, name + ".run.gz")
    data = [json.dumps(header, separators=(",", ":")).encode() + b"\n"]
    for part in parts:
        part = part if isinstance(part, bytes) else part.encode()
        data += [len(part).to_bytes(4, "little"), part]
    os.makedirs(OUT, exist_ok=True)
    with open(path, "wb") as out:
        out.write(gzip.compress(b"".join(data), 9, mtime=0))
    print("{:<24} {:>9,} bytes of text, {:>9,} compressed".format(name, sum(map(len, data)), os.path.getsize(path)), flush=True)


def opening(name):
    cols, rows = OPENING[name]
    app = App(Settings(seed=SEED, mode="campaign", demo=True, record_file=None))
    app.true_keys = True
    parts, sizes, errors = [], [], []
    for index in range(SKIP + SECONDS * FPS):
        if index < SKIP - 14:
            app.advance(1 / FPS)
            if app.run.battle is not None:
                app.run.battle.events.clear()
            continue
        if index < SKIP:
            app.frame(1 / FPS, cols, rows, 1)
            continue
        if index == SKIP:
            app.encoder = Encoder(cols, rows)
        # The first frame is the whole picture. Everything after it is held to the line's speed.
        parts.append(app.frame(1 / FPS, cols, rows, 0 if index == SKIP else SPEED * 1000 // FPS))
        sizes.append(len(parts[-1].encode()))
        if len(sizes) % EVERY == 1:
            left = Truth(app.canvas.image, cols, rows).errors(int.from_bytes(app.encoder.shown, "little"))
            errors.append(round(sum(left) / len(left) / 63.75, 4))
        if index == SKIP:
            poster(name, app.encoder, cols, rows)
    write(name, dict(cols=cols, rows=rows, seed=SEED, hull="vanguard", skill="expert", skip=SKIP, speed=SPEED, bytes=sizes, errors=errors, every=EVERY), parts)


def poster(name, encoder, cols, rows):
    """The first frame as a small PNG, for the moment before the script has run."""
    from png import write_png
    raw = bytearray()
    for i in range(0, len(encoder.shown), 4):
        raw += encoder.shown[i:i + 3]
    write_png(os.path.join(OUT, name + ".png"), cols * 2, rows * 2, bytes(raw), 1)


def split(queue, room):
    """Cut a byte string where a terminal could be interrupted without a half sequence."""
    if len(queue) <= room:
        return queue, b""
    cut = room
    while cut and queue[cut] & 0xC0 == 0x80:
        cut -= 1
    escape = queue.rfind(b"\x1b", max(0, cut - 24), cut)
    if escape >= 0 and not any(65 <= byte <= 122 and byte != 91 for byte in queue[escape + 1:cut]):
        cut = escape
    return queue[:cut], queue[cut:]


def race(speed, seed=5, cols=120, rows=36, warm=90, count=120):
    """Two encoders, one fight, one speed. The bytes land as the line would deliver them."""
    truth = frames(seed, cols, rows, 20, warm + count)
    share = speed * 1000 // FPS
    made, scores = {}, {}
    for name, encoder in (("coded", Encoder(cols, rows)), ("half", HalfBlocks(cols, rows))):
        screen, queue, parts, square, measured = Terminal(cols, rows), b"", [], 0, 0
        for index, image in enumerate(truth):
            part, queue = split(queue, share)
            screen.feed(part)
            if index >= warm:
                parts.append(part)
                if index % 4 == 0:
                    square += compare(bytes(screen.picture), image, cols * 2)[0]
                    measured += 1
            if name == "coded" or not queue:
                queue += encoder.encode(Canvas(cols, rows, image), share if name == "coded" else 0).encode()
            if index == warm - 1:
                # Start both clips from the picture they had already built up.
                parts.append(whole(screen))
        made[name] = [parts[0] + parts[1]] + parts[2:]
        scores[name] = round(10 * math.log10(65025 / (square / (measured * cols * rows * 12))), 2)
    write("race-{}".format(speed), dict(cols=cols, rows=rows, frames=count, speed=speed, psnr=scores),
          [part for pair in zip(made["coded"], made["half"]) for part in pair])


def whole(screen):
    """Everything a terminal shows, as text that draws it again."""
    canvas = Canvas(screen.cols, screen.rows, bytes(screen.picture))
    return Encoder(screen.cols, screen.rows).encode(canvas).encode()


def still(faction, tall=False):
    """A picture of one crew at work."""
    cols, rows = (96, 48 if tall else 26)
    app = App(Settings(seed=STILLS[faction], mode="campaign", demo=True, record_file=None))
    run = app.run

    def there():
        battle = run.battle
        return (run.phase == "battle" and battle and run.node.faction == faction and run.node.kind in ("fight", "elite")
                and battle.time > 6 and sum(1 for foe in battle.foes if foe.z < 60) >= 3 and len(battle.shots) > 1)
    while not there():
        app.clock += 9
        app.tick()
        if run.battle is not None:
            run.battle.events.clear()
        if run.over:
            raise SystemExit("no {} fight in that seed".format(faction))
    app.quiet = True
    app.pilot, pilot = app.pilot, None
    for _ in range(30):
        app.advance(1 / FPS)
        canvas = app.draw(cols, rows, 1 / FPS)
    picture = Canvas(cols, rows, app.scene.render(app.run, 0.0))
    del canvas, pilot
    write("still-{}{}".format(faction, "-tall" if tall else ""), dict(cols=cols, rows=rows), [Encoder(cols, rows).encode(picture)])


STILLS = dict(wreckers=2, line=5, choir=11)


def main():
    wanted = sys.argv[1:] or ["wide", "tall", "race", "stills"]
    for name in ("wide", "tall"):
        if name in wanted:
            opening(name)
    if "race" in wanted:
        for speed in (16, 32, 64, 128):
            race(speed)
    if "stills" in wanted:
        for faction in STILLS:
            still(faction)
            still(faction, True)


if __name__ == "__main__":
    main()
