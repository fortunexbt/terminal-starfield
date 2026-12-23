#!/usr/bin/env python3
"""How close does each way of drawing get to the true picture on a line of a given speed?

    python3 tools/codec_bench.py --out web/src/data/codec.json

The game's autopilot flies real fights. Every frame is drawn once, kept as the truth, and handed to
each encoder. Bytes travel down a simulated line at the stated speed into an independent terminal
(vt.py), which draws them as they arrive. Thirty times a second what that terminal shows is compared
with what the game is showing at that moment, so lateness counts against everybody.
"""

import argparse
import json
import math
import os
import statistics
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import compress
from operator import mul, ne, sub

sys.path[:0] = [os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.path.dirname(os.path.abspath(__file__))]
from terminal_starfield.app import App, Settings  # noqa: E402
from terminal_starfield.canvas import Canvas  # noqa: E402
from terminal_starfield.codec import _MEANS, Encoder, PlainEncoder, _mean4  # noqa: E402
from vt import Terminal  # noqa: E402

FPS = 30
COLD = 90


class HalfBlocks(PlainEncoder):
    """Changed cells as half blocks. Waits until the line is empty, then sends the whole newest frame."""

    name = "half blocks"


class HalfBlocksInTurn(PlainEncoder):
    """The same cells, but only as many as fit, carrying on round the screen from where it stopped."""

    name = "half blocks, in turn"

    def __init__(self, cols, rows):
        super().__init__(cols, rows)
        self.start = 0

    def encode(self, canvas, budget=0):
        before = list(self.shown) if self.shown is not None else [None] * (self.cols * self.rows)
        super().encode(canvas, 0)
        cells = self.shown
        changed = list(compress(range(len(cells)), map(ne, cells, before)))
        later = [i for i in changed if i >= self.start] + [i for i in changed if i < self.start]
        out, size, ink, paper, expected = [], 0, None, None, -9
        limit = budget or 1 << 30
        self.start = 0
        for index in later:
            top, low = cells[index][:2]
            piece = "" if index == expected and index % self.cols else "\x1b[%d;%dH" % (index // self.cols + 1, index % self.cols + 1)
            if top != ink:
                piece += "\x1b[38;2;%d;%d;%dm" % (top & 255, top >> 8 & 255, top >> 16)
            if low != paper:
                piece += "\x1b[48;2;%d;%d;%dm" % (low & 255, low >> 8 & 255, low >> 16)
            if size + len(piece) + 3 > limit:
                self.start = index
                break
            ink, paper, expected = top, low, index + 1
            before[index] = cells[index]
            size += len(piece) + 3
            out.append(piece + "▀")
        self.shown = before
        return "".join(out)


class Braille(PlainEncoder):
    """Changed cells as Braille dots over a background colour. Waits for the line like HalfBlocks."""

    name = "Braille"
    DOTS = tuple(chr(0x2800 + sum(bits for i, bits in enumerate((0x03, 0x18, 0x44, 0xA0)) if mask >> i & 1)) for mask in range(16))

    def encode(self, canvas, budget=0):
        cols, rows, width, image = self.cols, self.rows, canvas.width, canvas.pixels
        cells = []
        for index in range(cols * rows):
            a = index // cols * 2 * width + index % cols * 2
            p, q, r, s = image[a], image[a + 1], image[a + width], image[a + width + 1]
            levels = [(v & 255) + (v >> 7 & 510) + (v >> 16) for v in (p, q, r, s)]
            middle = (min(levels) + max(levels)) >> 1
            mask = sum(1 << i for i in range(4) if levels[i] > middle)
            if not mask:
                cells.append((0, _mean4(p, q, r, s), 0))
            else:
                cells.append(_MEANS[mask](p, q, r, s) + (mask,))
        out, ink, paper, expected = [], None, None, -9
        if self.shown is None:
            self.shown = [None] * len(cells)
        for index in compress(range(len(cells)), map(ne, cells, self.shown)):
            front, back, mask = cells[index]
            if index != expected or index % cols == 0:
                out.append("\x1b[%d;%dH" % (index // cols + 1, index % cols + 1))
            expected = index + 1
            if mask and front != ink:
                ink = front
                out.append("\x1b[38;2;%d;%d;%dm" % (ink & 255, ink >> 8 & 255, ink >> 16))
            if back != paper:
                paper = back
                out.append("\x1b[48;2;%d;%d;%dm" % (paper & 255, paper >> 8 & 255, paper >> 16))
            out.append(self.DOTS[mask])
        self.shown = cells
        return "".join(out)


ENCODERS = {"coded": Encoder, "half": HalfBlocks, "turn": HalfBlocksInTurn, "braille": Braille}


def frames(seed, cols, rows, skip, count):
    """Pictures from a real fight."""
    app = App(Settings(seed=seed, mode="campaign", demo=True, skill="expert"))
    made = []
    while len(made) < count and app.screen == "run":
        app.advance(1 / FPS)
        run = app.run
        if run.phase != "battle":
            app.clock += 5
            continue
        if run.ticks < skip * 60 - 60:
            run.battle.events.clear()
            continue
        image = app.scene.render(run, 1 / FPS) if app.scene else bytes(app.draw(cols, rows, 1 / FPS).image)
        run.battle.events.clear()
        if run.ticks >= skip * 60:
            made.append(bytes(image))
    return made


def luma(image):
    return [(54 * r + 183 * g + 19 * b) >> 8 for r, g, b in zip(image[0::4], image[1::4], image[2::4])]


def compare(shown, truth, width):
    """(sum of squared RGB error, SSIM over 8x8 blocks of brightness)."""
    square = 0
    for channel in range(3):
        delta = list(map(sub, shown[channel::4], truth[channel::4]))
        square += sum(map(mul, delta, delta))
    a, b = luma(shown), luma(truth)
    height = len(a) // width
    total = blocks = 0
    for y in range(0, height - 7, 8):
        rows = [(a[(y + k) * width:(y + k + 1) * width], b[(y + k) * width:(y + k + 1) * width]) for k in range(8)]
        for x in range(0, width - 7, 8):
            p, q = [], []
            for first, second in rows:
                p += first[x:x + 8]
                q += second[x:x + 8]
            mp, mq = sum(p) / 64, sum(q) / 64
            vp, vq = sum(map(mul, p, p)) / 64 - mp * mp, sum(map(mul, q, q)) / 64 - mq * mq
            both = sum(map(mul, p, q)) / 64 - mp * mq
            total += (2 * mp * mq + 6.5025) * (2 * both + 58.5225) / ((mp * mp + mq * mq + 6.5025) * (vp + vq + 58.5225))
            blocks += 1
    return square, total / blocks


def trial(job):
    seed, cols, rows, skip, count, speeds, names = job
    truth = frames(seed, cols, rows, skip, count)
    results = []
    for speed in speeds:
        for name in names:
            encoder, screen = ENCODERS[name](cols, rows), Terminal(cols, rows)
            queue, share = b"", speed * 1000 // FPS if speed else 0
            square, likeness, sizes, spent, over, drawn, measured = 0, 0.0, [], 0.0, 0, 0, 0
            for index, image in enumerate(truth):
                # What went out during the last thirtieth of a second lands now.
                part = queue[:share] if share else queue
                queue = queue[len(part):]
                screen.feed(part)
                if index >= COLD and index % 3 == 0:        # everybody starts from a black screen
                    error, same = compare(bytes(screen.picture), image, cols * 2)
                    square, likeness, measured = square + error, likeness + same, measured + 1
                partial = name in ("coded", "turn")
                if queue and not partial:
                    continue
                canvas = Canvas(cols, rows, image)
                began = time.process_time()
                data = encoder.encode(canvas, share if partial else 0).encode()
                spent += time.process_time() - began
                if share and partial and len(data) > share:
                    over += 1
                drawn += 1
                sizes.append(len(data))
                queue += data
            mse = square / (measured * cols * rows * 4 * 3)
            results.append(dict(seed=seed, speed=speed, encoder=name, mse=mse, ssim=likeness / measured, bytes=statistics.mean(sizes), biggest=max(sizes[1:] or [0]),
                                drawn=drawn / len(truth) * FPS, over=over, ms=1000 * spent / drawn))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--size", default="120x36")
    parser.add_argument("--seeds", default="5,11,23,42,77,101")
    parser.add_argument("--skip", type=int, default=20, help="seconds of fighting before the first frame")
    parser.add_argument("--frames", type=int, default=240)
    parser.add_argument("--speeds", default="8,16,32,64,128,256,0", help="KB/s, 0 for no limit")
    parser.add_argument("--encoders", default="coded,half,turn,braille")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--raw", help="add one line per result to this file, to build a long measurement out of short jobs")
    parser.add_argument("--from-raw", action="store_true", help="measure nothing, summarise --raw")
    parser.add_argument("--out")
    args = parser.parse_args()
    cols, rows = map(int, args.size.split("x"))
    speeds, names = [int(s) for s in args.speeds.split(",")], args.encoders.split(",")
    if args.from_raw:
        with open(args.raw) as raw:
            found = [json.loads(line) for line in raw]
        args.seeds = ",".join(map(str, sorted({row["seed"] for row in found})))
        summarise(args, speeds, names, found)
        return
    jobs = [(int(seed), cols, rows, args.skip, args.frames, [speed], names) for seed in args.seeds.split(",") for speed in speeds]
    found = []
    with ProcessPoolExecutor(args.workers) as pool:
        for rows_ in pool.map(trial, jobs):
            found += rows_
    if args.raw:
        with open(args.raw, "a") as raw:
            raw.writelines(json.dumps(row) + "\n" for row in found)
    summarise(args, speeds, names, found)


def summarise(args, speeds, names, found):
    groups = defaultdict(list)
    for row in found:
        groups[row["speed"], row["encoder"]].append(row)
    table = []
    print("{:>7}  {:<8} {:>7} {:>6} {:>9} {:>9} {:>6} {:>6} {:>5}".format("KB/s", "encoder", "PSNR", "SSIM", "bytes", "biggest", "fps", "ms", "over"))
    for speed in speeds:
        for name in names:
            rows_ = groups[speed, name]
            mse = statistics.mean(r["mse"] for r in rows_)
            line = dict(speed=speed, encoder=name, psnr=round(10 * math.log10(65025 / max(mse, 1e-9)), 2), ssim=round(statistics.mean(r["ssim"] for r in rows_), 4),
                        bytes=round(statistics.mean(r["bytes"] for r in rows_)), biggest=max(r["biggest"] for r in rows_),
                        fps=round(statistics.mean(r["drawn"] for r in rows_), 1), ms=round(statistics.mean(r["ms"] for r in rows_), 1), over=sum(r["over"] for r in rows_),
                        worst=round(min(10 * math.log10(65025 / max(r["mse"], 1e-9)) for r in rows_), 2))
            table.append(line)
            print("{speed:>7}  {encoder:<8} {psnr:>7.2f} {ssim:>6.3f} {bytes:>9,} {biggest:>9,} {fps:>6.1f} {ms:>6.1f} {over:>5}".format(**line), flush=True)
    if args.out:
        with open(args.out, "w") as out:
            json.dump(dict(size=args.size, seeds=args.seeds, frames=args.frames, fps=FPS, rows=table), out, indent=1)
            out.write("\n")
    if any(line["over"] for line in table):
        raise SystemExit("a frame went over its budget")


if __name__ == "__main__":
    main()
