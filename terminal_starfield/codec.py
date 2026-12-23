"""A video encoder whose bitstream is ordinary ANSI text.

Give it a byte budget and each frame fits. It keeps its own copy of what the terminal shows, like
the reconstruction loop in a video codec, and measures how wrong every cell is against the new
picture. The cells that are most wrong go first. Each is written in the cheapest form that is good
enough at the current budget:

* a two-colour split of its four sub-pixels with the matching block character,
* one flat colour when the split would not show,
* the pen colours already set, when they are close, because a colour change costs up to 19 bytes,
* a palette colour (`38;5;n`) instead of a 24-bit one when the difference is worth less than 8 bytes.

"Good enough" is one number, the error a byte has to remove to earn its place. It falls out of the
budget every frame. The per-cell error map is computed on whole frames at once with integer
arithmetic (see swar.py), so Python only loops over cells it is about to send.
"""

from __future__ import annotations

from array import array
from collections import Counter
from functools import lru_cache
from itertools import compress
from operator import ne
from typing import Dict, List, Optional, Set, Tuple

from .canvas import Canvas

SYNC_ON, SYNC_OFF = "\x1b[?2026h", "\x1b[?2026l"
# Block characters by which of the four sub-pixels take the ink: 1 top left, 2 top right, 4 and 8 below.
BLOCKS = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"
FULL = 1 << 30
RAMP = " .,:;~=+*oahkX#%@"
PLAIN = str.maketrans({
    "█": "#", "▀": "=", "▄": "_", "▌": "|", "▐": "|", "░": ".", "▒": ":", "▓": "%", "─": "-", "│": "|", "┌": "+", "┐": "+", "└": "+", "┘": "+",
    "├": "+", "┤": "+", "┼": "+", "●": "@", "○": "o", "◐": "O", "◆": "#", "◇": "o", "▲": "^", "▼": "v", "✕": "x", "–": "-", "’": "'", "╱": "/",
    "╲": "\\", "■": "#", "□": "-", "▪": "#", "▫": ".", "×": "x", "°": "'", "γ": "g", "α": "a", "▸": ">", "━": "=", "┃": "|", "┊": ":", "★": "*",
    "✦": "*", "±": "~", "…": ".",
})


@lru_cache(maxsize=8)
def _masks(pixels: int) -> Dict[str, int]:
    def every(word: int) -> int:
        return int.from_bytes(word.to_bytes(4, "little") * pixels, "little")
    return dict(low=every(0x00FF00FF), carry=every(0x01000100), one=every(0x00010001), sixteen=every(0x0000FFFF))


class Truth:
    """The picture we want, split into lanes once so it can be compared with several candidates."""

    def __init__(self, image, cols: int, rows: int) -> None:
        self.cols, self.rows, self.pixels = cols, rows, cols * rows * 4
        self.masks = _masks(self.pixels)
        value, low, carry = int.from_bytes(image, "little"), self.masks["low"], self.masks["carry"]
        self.lanes = ((value & low) | carry, (value >> 8 & low) | carry)

    def errors(self, shown: int) -> bytes:
        """How wrong each cell is, 0..255: summed absolute error of its sub-pixels, green counted twice."""
        m = self.masks
        low, one, sixteen = m["low"], m["one"], m["sixteen"]
        parts = []
        for lane, shift in zip(self.lanes, (0, 8)):
            # Bit 8 of each lane survives when target >= shown; otherwise the lane is negated.
            delta = lane - (shown >> shift & low)
            negative = (delta >> 8 & one) ^ one
            parts.append(((delta & low) ^ (negative << 8) - negative) + negative)
        red_blue, green = parts
        each = (red_blue & sixteen) + (red_blue >> 16 & sixteen) + (green << 1)
        data = (each + (each >> 32)).to_bytes(self.pixels * 4 + 8, "little")
        stride, rows = self.cols * 8, self.rows
        top = b"".join([data[y * stride:(y + 1) * stride] for y in range(0, rows * 2, 2)])
        under = b"".join([data[y * stride:(y + 1) * stride] for y in range(1, rows * 2, 2)])
        total = int.from_bytes(top, "little") + int.from_bytes(under, "little")
        # Never round a real difference down to nothing.
        return (total >> 4).to_bytes(self.cols * rows * 8 + 1, "little")[0:self.cols * rows * 8:8]


@lru_cache(maxsize=40000)
def palette(color: int) -> Tuple[int, int, float]:
    """Nearest xterm-256 entry to a colour, that entry's own colour, and how visible the difference is."""
    r, g, b = color & 255, color >> 8 & 255, color >> 16 & 255
    steps = (0, 95, 135, 175, 215, 255)
    i, j, k = (0 if c < 48 else 1 if c < 115 else min(5, (c - 35) // 40) for c in (r, g, b))
    cube = (steps[i], steps[j], steps[k])
    grey = max(0, min(23, ((r + 2 * g + b) // 4 - 3) // 10))
    level = 8 + 10 * grey
    if abs(level - r) + 2 * abs(level - g) + abs(level - b) < abs(cube[0] - r) + 2 * abs(cube[1] - g) + abs(cube[2] - b):
        number, value = 232 + grey, level * 0x010101
    else:
        number, value = 16 + 36 * i + 6 * j + k, cube[0] | cube[1] << 8 | cube[2] << 16
    # The same step shows more in the dark.
    return number, value, distance(color, value) * 500 / (r + 2 * g + b + 100)


def distance(first: int, second: int) -> int:
    return (abs((first & 255) - (second & 255)) + 2 * abs((first >> 8 & 255) - (second >> 8 & 255))
            + abs((first >> 16 & 255) - (second >> 16 & 255)))


class Encoder:
    """Turns canvases into the shortest useful ANSI. One per terminal, because it tracks that terminal."""

    name = "coded"
    # How much of the naive value of a byte to believe. A cell drawn badly has to be drawn again soon.
    THRIFT = 0.18
    # Error worth accepting, in units of what a byte is worth: to reuse a pen in a split cell, to reuse one in a
    # flat cell, to take a palette colour, and to draw a cell flat. tools/codec_bench.py is how these were chosen.
    K = (12, 2.5, 2, 100)
    AGE = 1.0                           # how fast a cell that keeps losing gains priority
    REACH = 24                          # longest run of flat cells drawn with one colour
    follow = True

    def __init__(self, cols: int, rows: int, colors: str = "true") -> None:
        self.cols, self.rows, self.colors = cols, rows, colors
        count = cols * rows
        self.shown = bytearray(count * 16)
        self.shown_pixels = memoryview(self.shown).cast("I")
        self.shown_chars = array("H", bytes(2 * count))
        self.shown_inks: Dict[int, int] = {}
        self.age = bytes(count)
        self.fresh = True
        self.cost = 22.0                # running bytes per cell
        self.bytes = self.sent = self.late = 0
        self.worth = 0.35               # error one byte has to remove
        self.turn = 0
        self.marked = bytearray(count)
        self.unknown: Set[int] = set()  # cells a scroll left blank, in a colour that depends on the terminal
        self.settled: Dict[int, Tuple[int, int, int, int]] = {}     # what a cell drawn as well as it can be was drawn from
        self.floor = 1                  # the error below which a cell was left alone this frame
        self.focus: List[Tuple[int, int, int, int]] = []    # blocks of cells that matter more: x, y, width, height

    def _follow(self, canvas: Canvas, truth: Truth, errors: bytes, limit: int) -> Tuple[str, bytes]:
        """Motion compensation. When the sky pans, tell the terminal to move what it already has.

        Deleting or inserting one character shifts a row by a cell for about 7 bytes, and scrolling moves
        the whole picture for about 14. A row moves only if that removes more error than those bytes
        would remove elsewhere. Rows with words on them stay put.
        """
        cols, rows, stride = self.cols, self.rows, self.cols * 8
        still = [errors[row * cols:(row + 1) * cols] for row in range(rows)]
        sums = [sum(row) for row in still]
        if sum(sums) < rows * cols:
            return "", errors
        free = [not any(canvas.chars[row * cols:(row + 1) * cols]) and not any(self.shown_chars[row * cols:(row + 1) * cols]) for row in range(rows)]
        price = self.worth * 1.5
        out: List[str] = []
        self.turn ^= 1
        shown = int.from_bytes(self.shown, "little")
        if self.turn:
            first = next((row for row in range(rows) if free[row]), 0)
            last = first
            while last < rows and free[last]:
                last += 1
            if last - first < 6:
                return "", errors
            for step in (1, -1):
                moved = truth.errors(shown >> 16 * cols * 8 if step > 0 else shown << 16 * cols * 8 & (1 << 128 * cols * rows) - 1)
                gain = sum(sums[first:last]) - sum(moved[first * cols:last * cols])
                if gain > (30 + cols * 6) * price:
                    out.append("\x1b[%d;%dr\x1b[%s\x1b[r" % (first + 1, last, "S" if step > 0 else "T"))
                    a, b, line = first * 2 * stride, last * 2 * stride, 2 * stride
                    if step > 0:
                        self.shown[a:b - line] = self.shown[a + line:b]
                        blank = last - 1
                    else:
                        self.shown[a + line:b] = self.shown[a:b - line]
                        blank = first
                    self.unknown.update(range(blank * cols, (blank + 1) * cols))
                    errors = errors[:first * cols] + moved[first * cols:last * cols] + errors[last * cols:]
                    break
            return "".join(out), errors
        shifts = {1: truth.errors(shown >> 64), -1: truth.errors(shown << 64 & (1 << 128 * cols * rows) - 1)}
        at = -9
        rebuilt = list(still)
        for row in range(rows):
            if not free[row]:
                continue
            step, moved = min(((step, found[row * cols:(row + 1) * cols]) for step, found in shifts.items()), key=lambda item: sum(item[1]))
            if sums[row] - sum(moved) < 22 * price:
                continue
            out.append("\n" if at == row - 1 else "\x1b[%dH" % (row + 1))
            out.append("\x1b[P" if step > 0 else "\x1b[@")
            at = row
            for line in (row * 2, row * 2 + 1):
                a, b = line * stride, (line + 1) * stride
                if step > 0:
                    self.shown[a:b - 8] = self.shown[a + 8:b]
                else:
                    self.shown[a + 8:b] = self.shown[a:b - 8]
            self.unknown.add(row * cols + (cols - 1 if step > 0 else 0))
            rebuilt[row] = moved
        return "".join(out), b"".join(rebuilt) if out else errors

    def _priority(self, canvas: Canvas, errors: bytes) -> bytearray:
        cols, rows = self.cols, self.rows
        wrong = errors.translate(_NONZERO)
        count = cols * rows
        # A cell that keeps losing gains priority with age, so nothing stays stale for good.
        aged = int.from_bytes(self.age, "little") + int.from_bytes(wrong.translate(_ONE), "little")
        self.age = (aged & int.from_bytes(wrong, "little") & int.from_bytes(b"\x7f" * count, "little")).to_bytes(count, "little")
        rank = bytearray(errors.translate(_RANK))
        marked = self.marked = bytearray(count)
        for x, y, width, height in self.focus:
            x0, x1 = max(0, x), min(cols, x + width)
            if x1 > x0:
                for row in range(max(0, y), min(rows, y + height)):
                    if not marked[row * cols + x0]:
                        rank[row * cols + x0:row * cols + x1] = rank[row * cols + x0:row * cols + x1].translate(_BOOST)
                    marked[row * cols + x0:row * cols + x1] = b"\x01" * (x1 - x0)
        half = int.from_bytes(b"\x7f" * count, "little")
        summed = (int.from_bytes(rank, "little") >> 1 & half) + (int.from_bytes(self.age.translate(_aging(self.AGE)), "little") & half)
        rank = bytearray(summed.to_bytes(count, "little"))
        for index in compress(range(count), map(ne, canvas.chars, self.shown_chars)):
            rank[index] = 255
        shown_inks = self.shown_inks
        for index, ink in canvas.inks.items():
            if shown_inks.get(index) != ink:
                rank[index] = 254
        for index in self.unknown:
            rank[index] = 255
        return rank

    def error(self, canvas: Canvas) -> float:
        """Average difference between what the terminal shows and the picture, 0 to 1."""
        left = Truth(canvas.image, self.cols, self.rows).errors(int.from_bytes(self.shown, "little"))
        return sum(left) / len(left) / 255.0

    def encode(self, canvas: Canvas, budget: int = 0) -> str:
        """The string to write. With a budget it is never longer than that many bytes."""
        cols, rows = self.cols, self.rows
        count = cols * rows
        out: List[str] = []
        size = 0
        if self.fresh:
            self.fresh = False
            out.append("\x1b[0m\x1b[48;2;0;0;0m\x1b[2J")
            size = len(out[0])
        limit = (budget - 4) if budget else FULL
        truth = Truth(canvas.image, cols, rows)
        errors = truth.errors(int.from_bytes(self.shown, "little"))
        if budget and self.follow and size == 0:
            moves, errors = self._follow(canvas, truth, errors, limit)
            out.append(moves)
            size += len(moves)
            if moves:
                self.settled.clear()
        rank = self._priority(canvas, errors)
        floor = 1
        if budget:
            room = max(8, int((limit - size) / self.cost))
            tally = Counter(rank)
            tally.pop(0, None)
            taken = 0
            for level in sorted(tally, reverse=True):
                taken += tally[level]
                floor = level
                if taken >= room:
                    break
        self.floor = floor
        chosen = list(compress(range(count), rank.translate(_at_least(floor))))
        # The error one byte must remove to be worth sending. Rank is error in thirty-seconds.
        worth = self.worth = max(0.35, floor * 32 / 24.0 * self.THRIFT) if budget and floor > 1 else 0.35
        near_pair, near_flat = worth * self.K[0], worth * self.K[1]
        near_index = worth * self.K[2]
        flat = worth * self.K[3]
        image, shown, chars, marked = canvas.pixels, self.shown_pixels, canvas.chars, self.marked
        inks, width = canvas.inks, canvas.width
        shown_chars, shown_inks = self.shown_chars, self.shown_inks
        age, unknown = bytearray(self.age), self.unknown
        write = out.append
        ink = paper = -1
        expected = -9
        sent = 0
        only_palette = self.colors == "256"
        done = -1
        reach = self.REACH
        settled, exact = self.settled, worth <= 0.35
        for index in chosen:
            if index <= done:
                continue
            row, column = divmod(index, cols)
            a = row * 2 * width + column * 2
            b = a + width
            p, q, r, s = image[a], image[a + 1], image[b], image[b + 1]
            if index in settled:
                if settled[index] == (p, q, r, s) and not chars[index] and not shown_chars[index] and index not in unknown:
                    # Two colours are all a cell has. This one cannot get any closer.
                    age[index] = 0
                    continue
                del settled[index]
            piece = ""
            care = 0.3 if marked[index] else 1.0
            if index != expected:
                gap = index - expected
                if 0 < gap <= column and expected > 0:
                    piece = "\x1b[C" if gap == 1 else "\x1b[%dC" % gap
                else:
                    piece = "\x1b[%d;%dH" % (row + 1, column + 1)
            char = chars[index]
            run = 1
            bright = 1.0
            if char:
                front, back, mask = inks[index], p, -1
            elif p == q == r == s:
                front = back = p
                mask = 0
            else:
                lp = (p & 255) + (p >> 7 & 510) + (p >> 16)
                lq = (q & 255) + (q >> 7 & 510) + (q >> 16)
                lr = (r & 255) + (r >> 7 & 510) + (r >> 16)
                ls = (s & 255) + (s >> 7 & 510) + (s >> 16)
                low, high = min(lp, lq, lr, ls), max(lp, lq, lr, ls)
                front = back = _mean4(p, q, r, s)
                mask = 0
                bright = 0.35 + high / 700
                # A split costs a second colour. It has to earn it.
                if (high - low) * 2 > flat * care:
                    middle = (low + high) >> 1
                    mask = (lp > middle) | (lq > middle) << 1 | (lr > middle) << 2 | (ls > middle) << 3
                    if mask:
                        front, back = _MEANS[mask](p, q, r, s)
            if not mask and care == 1.0 and column + 1 < cols and worth > 1.0:
                # Carry the colour on over neighbours it improves. Each costs one byte.
                red, green, blue = back & 255, back >> 8 & 255, back >> 16
                last = index + min(reach, cols - column) - 1
                other = index + 1
                x = a + 2
                while other <= last and not chars[other]:
                    m = _mean4(image[x], image[x + 1], image[x + width], image[x + width + 1])
                    mr, mg, mb = m & 255, m >> 8 & 255, m >> 16
                    off = abs(red - mr * run) + 2 * abs(green - mg * run) + abs(blue - mb * run)
                    rough = distance(image[x], image[x + width + 1]) + distance(image[x + 1], image[x + width])
                    if off * 4 > flat * run or rough > flat or off * 4 // run + rough + worth > errors[other] * 16:
                        break
                    red, green, blue = red + mr, green + mg, blue + mb
                    run += 1
                    other += 1
                    x += 2
                if run > 1:
                    back = red // run | green // run << 8 | blue // run << 16
            # Pens. A split can be drawn either way round, whichever reuses more of what is set.
            near = (near_pair if mask > 0 else near_flat) * care * bright
            if mask > 0 and ink >= 0 and paper >= 0:
                straight = (distance(front, ink) > near) + (distance(back, paper) > near)
                if straight and (distance(back, ink) > near) + (distance(front, paper) > near) < straight:
                    front, back, mask = back, front, 15 - mask
            codes = ""
            if mask != 0 and char != 32:
                if ink < 0 or (distance(front, ink) > near if mask > 0 else front != ink):
                    number, value, off = palette(front)
                    if only_palette or (mask > 0 and off <= near_index):
                        codes, ink = "38;5;%d" % number, value
                    else:
                        codes, ink = "38;2;%d;%d;%d" % (front & 255, front >> 8 & 255, front >> 16), front
            if paper < 0 or distance(back, paper) > near:
                number, value, off = palette(back)
                if only_palette or off <= near_index:
                    more, paper = "48;5;%d" % number, value
                else:
                    more, paper = "48;2;%d;%d;%d" % (back & 255, back >> 8 & 255, back >> 16), back
                codes = codes + ";" + more if codes else more
            if codes:
                piece += "\x1b[" + codes + "m"
            if run > 1:
                room = limit - size - len(piece)
                if room < 1:
                    break
                run = min(run, room)
                out.append(piece + " " * run)
                size += len(piece) + run
                sent += run
                done = index + run - 1
                expected = done + 1 if column + run < cols else -9
                for cell in range(index, done + 1):
                    if shown_chars[cell]:
                        shown_inks.pop(cell, None)
                        shown_chars[cell] = 0
                    age[cell] = 0
                    unknown.discard(cell)
                line = array("I", [paper]) * (run * 2)
                shown[a:a + run * 2] = line
                shown[b:b + run * 2] = line
                continue
            glyph = chr(char) if char else BLOCKS[mask]
            piece += glyph
            cost = len(piece) if glyph < "\x80" else len(piece) + (2 if glyph >= "\u0800" else 1)
            if size + cost > limit:
                break
            size += cost
            sent += 1
            write(piece)
            expected = index + 1 if column + 1 < cols else -9
            if char:
                shown_inks[index] = inks[index]
                shown[a] = shown[a + 1] = shown[b] = shown[b + 1] = paper
            else:
                if shown_chars[index]:
                    shown_inks.pop(index, None)
                shown[a] = ink if mask & 1 else paper
                shown[a + 1] = ink if mask & 2 else paper
                shown[b] = ink if mask & 4 else paper
                shown[b + 1] = ink if mask & 8 else paper
            shown_chars[index] = char
            if exact and not char:
                settled[index] = (p, q, r, s)
            age[index] = 0
            unknown.discard(index)
        self.age = bytes(age)
        self.sent, self.late = sent, len(chosen) - sent
        if sent:
            write("\x1b[0m")
            size += 4
            self.cost += (size / sent - self.cost) * 0.25
        self.bytes = size
        return "".join(out)


def _mean4(p: int, q: int, r: int, s: int) -> int:
    return (((p & 0xFF00FF) + (q & 0xFF00FF) + (r & 0xFF00FF) + (s & 0xFF00FF) + 0x20002) >> 2 & 0xFF00FF
            | ((p & 0xFF00) + (q & 0xFF00) + (r & 0xFF00) + (s & 0xFF00) + 0x200) >> 2 & 0xFF00)


def _mean3(p: int, q: int, r: int) -> int:
    # 171 / 512 is a third to within one level.
    red = ((p & 255) + (q & 255) + (r & 255)) * 171 >> 9
    green = ((p >> 8 & 255) + (q >> 8 & 255) + (r >> 8 & 255)) * 171 >> 9
    return red | green << 8 | ((p >> 16) + (q >> 16) + (r >> 16)) * 171 >> 9 << 16


def _mean2(p: int, q: int) -> int:
    return ((p ^ q) >> 1 & 0x7F7F7F) + (p & q)


def _splitter(mask: int):
    inside = [i for i in range(4) if mask >> i & 1]
    outside = [i for i in range(4) if not mask >> i & 1]
    mean = {1: "{0}", 2: "_mean2({0}, {1})", 3: "_mean3({0}, {1}, {2})"}
    names = "pqrs"
    code = "lambda p, q, r, s: ({}, {})".format(mean[len(inside)].format(*(names[i] for i in inside)),
                                                mean[len(outside)].format(*(names[i] for i in outside)))
    return eval(code, {"_mean2": _mean2, "_mean3": _mean3})      # noqa: S307 (built from the constants above)


_MEANS = (None,) + tuple(_splitter(mask) for mask in range(1, 15))
_NONZERO = b"\x00" + b"\xff" * 255
_ONE = b"\x00" + b"\x01" * 255
_RANK = bytes(range(256))
_BOOST = bytes(min(255, index * 5 // 2) for index in range(256))


@lru_cache(maxsize=8)
def _aging(weight: float) -> bytes:
    return bytes(min(127, int(index * weight)) for index in range(256))


@lru_cache(maxsize=256)
def _at_least(floor: int) -> bytes:
    return bytes(1 if index >= max(1, floor) else 0 for index in range(256))


class PlainEncoder:
    """What most terminal programs do, kept as the yardstick: half blocks, 24-bit colour, changed cells only.

    It has no way to send part of a frame, so on a slow line the caller has to drop whole frames.
    """

    name = "plain"

    def __init__(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows
        self.shown: Optional[list] = None
        self.bytes = self.sent = 0

    def encode(self, canvas: Canvas, budget: int = 0) -> str:
        cols, rows, width, image, chars = self.cols, self.rows, canvas.width, canvas.pixels, canvas.chars
        cells = []
        for row in range(rows):
            top = image[row * 2 * width:(row * 2 + 1) * width].tolist()
            low = image[(row * 2 + 1) * width:(row * 2 + 2) * width].tolist()
            cells += zip(map(_mean2, top[0::2], top[1::2]), map(_mean2, low[0::2], low[1::2]))
        for index, char in enumerate(chars):
            if char:
                cells[index] = (canvas.inks[index], cells[index][1], char)
        out = []
        if self.shown is None:
            self.shown = [None] * len(cells)
            out.append("\x1b[0m\x1b[2J")
        ink = paper = -1
        expected = -9
        sent = 0
        for index in compress(range(len(cells)), map(ne, cells, self.shown)):
            cell = cells[index]
            if index != expected or index % cols == 0:
                out.append("\x1b[%d;%dH" % (index // cols + 1, index % cols + 1))
            expected = index + 1
            if cell[0] != ink:
                ink = cell[0]
                out.append("\x1b[38;2;%d;%d;%dm" % (ink & 255, ink >> 8 & 255, ink >> 16))
            if cell[1] != paper:
                paper = cell[1]
                out.append("\x1b[48;2;%d;%d;%dm" % (paper & 255, paper >> 8 & 255, paper >> 16))
            out.append(chr(cell[2]) if len(cell) > 2 else "▀")
            sent += 1
        self.shown = cells
        self.sent = sent
        frame = "".join(out)
        self.bytes = len(frame.encode())
        return frame


class CharEncoder:
    """--ascii and --no-color: brightness as characters, changed cells only."""

    name = "characters"

    def __init__(self, cols: int, rows: int, color: bool = True, unicode: bool = False, colors: str = "true") -> None:
        self.cols, self.rows, self.color, self.unicode, self.colors = cols, rows, color, unicode, colors
        self.shown: Optional[list] = None
        self.bytes = self.sent = 0
        self.focus = None

    def encode(self, canvas: Canvas, budget: int = 0) -> str:
        cols, rows, width, image, chars = self.cols, self.rows, canvas.width, canvas.pixels, canvas.chars
        cells = []
        last = len(RAMP) - 1
        for row in range(rows):
            a = row * 2 * width
            for column in range(cols):
                index = row * cols + column
                char = chars[index]
                if char:
                    word = chr(char)
                    cells.append((word if self.unicode or char < 127 else (word.translate(PLAIN) if word.translate(PLAIN) < "\x7f" else "?"),
                                  (canvas.inks[index] & 0xF0F0F0) if self.color else 0))
                    continue
                p = _mean4(image[a + column * 2], image[a + column * 2 + 1], image[a + width + column * 2], image[a + width + column * 2 + 1])
                level = (p & 255) + (p >> 7 & 510) + (p >> 16)
                glyph = RAMP[min(last, max(0, level - 40) * (last + 1) // 720)]
                if glyph == " " or not self.color:
                    cells.append((glyph, 0))
                else:
                    # A character covers little of its cell, so its colour is lifted to compensate.
                    r, g, b = (min(255, (p >> s & 255) * 3 // 2 + 40) & 0xF0 for s in (0, 8, 16))
                    cells.append((glyph, r | g << 8 | b << 16))
        out = []
        if self.shown is None:
            self.shown = [None] * len(cells)
            out.append("\x1b[0m\x1b[2J")
        order = list(compress(range(len(cells)), map(ne, cells, self.shown)))
        ink, expected, size = 0, -9, 0
        limit = budget - 4 if budget else FULL
        for position, index in enumerate(order):
            glyph, color = cells[index]
            piece = "" if index == expected and index % cols else "\x1b[%d;%dH" % (index // cols + 1, index % cols + 1)
            if self.color and glyph != " " and color != ink:
                ink = color
                piece += "\x1b[38;5;%dm" % palette(ink)[0] if self.colors == "256" else "\x1b[38;2;%d;%d;%dm" % (ink & 255, ink >> 8 & 255, ink >> 16)
            piece += glyph
            size += len(piece.encode())
            if size > limit:
                break
            out.append(piece)
            self.shown[index] = cells[index]
            expected = index + 1
        if out:
            out.append("\x1b[0m")
        frame = "".join(out)
        self.bytes, self.sent = len(frame.encode()), len(order)
        return frame


def still(canvas: Canvas, unicode: bool = True, color: bool = True, colors: str = "true") -> str:
    """A whole frame as rows of text with no cursor movement, for printing."""
    cols, rows = canvas.cols, canvas.rows
    if not unicode or not color:
        flat = CharEncoder(cols, rows, color, unicode, colors)
        flat.encode(canvas)
        cells = [(glyph, ink, 0) for glyph, ink in flat.shown or []]
    else:
        exact = Encoder(cols, rows, colors)
        exact.encode(canvas)
        cells = []
        for index in range(cols * rows):
            a = index // cols * 2 * canvas.width + index % cols * 2
            b = a + canvas.width
            four = [exact.shown_pixels[i] for i in (a, a + 1, b, b + 1)]
            if canvas.chars[index]:
                cells.append((chr(canvas.chars[index]), canvas.inks[index], four[0]))
                continue
            back = four[0]
            front = next((value for value in four if value != back), back)
            cells.append((BLOCKS[sum(1 << i for i in range(4) if four[i] != back)], front, back))
    lines = []
    for row in range(rows):
        line, last = [], None
        for glyph, ink, paper in cells[row * cols:(row + 1) * cols]:
            if color and (ink, paper) != last:
                last = (ink, paper)
                if colors == "256":
                    line.append("\x1b[38;5;{};48;5;{}m".format(palette(ink)[0], palette(paper)[0]))
                else:
                    line.append("\x1b[38;2;{};{};{};48;2;{};{};{}m".format(*(value >> shift & 255 for value in (ink, paper) for shift in (0, 8, 16))))
            line.append(glyph)
        lines.append("".join(line) + ("\x1b[0m" if color else ""))
    return "\n".join(lines)
