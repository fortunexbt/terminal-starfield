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
from typing import Dict, List, Optional, Tuple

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


def error_map(target, shown, cols: int, rows: int) -> bytes:
    """How wrong each cell is, 0..255: summed absolute error of its sub-pixels, green counted twice."""
    pixels = cols * rows * 4
    m = _masks(pixels)
    low, carry, one = m["low"], m["carry"], m["one"]
    a, b = int.from_bytes(target, "little"), int.from_bytes(shown, "little")
    parts = []
    for shift in (0, 8):
        # Bit 8 of each lane survives when target >= shown; otherwise the lane is negated.
        delta = ((a >> shift & low) | carry) - (b >> shift & low)
        negative = (delta >> 8 & one) ^ one
        parts.append(((delta & low) ^ (negative << 8) - negative) + negative)
    red_blue, green = parts
    each = (red_blue & m["sixteen"]) + (red_blue >> 16 & m["sixteen"]) + (green << 1)
    data = (each + (each >> 32)).to_bytes(pixels * 4 + 8, "little")
    stride = cols * 8
    top = b"".join([data[y * stride:(y + 1) * stride] for y in range(0, rows * 2, 2)])
    under = b"".join([data[y * stride:(y + 1) * stride] for y in range(1, rows * 2, 2)])
    total = int.from_bytes(top, "little") + int.from_bytes(under, "little")
    return (total >> 4).to_bytes(cols * rows * 8 + 1, "little")[0:cols * rows * 8:8]


@lru_cache(maxsize=40000)
def palette(color: int) -> Tuple[int, int]:
    """Nearest xterm-256 entry to a colour, and that entry's own colour."""
    r, g, b = color & 255, color >> 8 & 255, color >> 16 & 255
    steps = (0, 95, 135, 175, 215, 255)
    i, j, k = (0 if c < 48 else 1 if c < 115 else min(5, (c - 35) // 40) for c in (r, g, b))
    cube = (steps[i], steps[j], steps[k])
    grey = max(0, min(23, ((r + 2 * g + b) // 4 - 3) // 10))
    level = 8 + 10 * grey
    if abs(level - r) + 2 * abs(level - g) + abs(level - b) < abs(cube[0] - r) + 2 * abs(cube[1] - g) + abs(cube[2] - b):
        return 232 + grey, level * 0x010101
    return 16 + 36 * i + 6 * j + k, cube[0] | cube[1] << 8 | cube[2] << 16


def distance(first: int, second: int) -> int:
    return (abs((first & 255) - (second & 255)) + 2 * abs((first >> 8 & 255) - (second >> 8 & 255))
            + abs((first >> 16 & 255) - (second >> 16 & 255)))


class Encoder:
    """Turns canvases into the shortest useful ANSI. One per terminal, because it tracks that terminal."""

    name = "coded"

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
        self.floor = 1                  # the error below which a cell was left alone this frame
        self.focus: Optional[Tuple[int, int, int, int]] = None      # a block of cells that matters more

    def _priority(self, canvas: Canvas) -> bytearray:
        cols, rows = self.cols, self.rows
        errors = error_map(canvas.image, self.shown, cols, rows)
        wrong = errors.translate(_NONZERO)
        count = cols * rows
        # A cell that keeps losing gains priority with age, so nothing stays stale for good.
        aged = int.from_bytes(self.age, "little") + int.from_bytes(wrong.translate(_ONE), "little")
        self.age = (aged & int.from_bytes(wrong, "little") & int.from_bytes(b"\x7f" * count, "little")).to_bytes(count, "little")
        rank = bytearray(errors.translate(_RANK))
        if self.focus:
            x, y, width, height = self.focus
            x0, x1 = max(0, x), min(cols, x + width)
            for row in range(max(0, y), min(rows, y + height)):
                rank[row * cols + x0:row * cols + x1] = rank[row * cols + x0:row * cols + x1].translate(_BOOST)
        half = int.from_bytes(b"\x7f" * count, "little")
        summed = (int.from_bytes(rank, "little") >> 1 & half) + (int.from_bytes(self.age.translate(_AGE), "little") & half)
        rank = bytearray(summed.to_bytes(count, "little"))
        for index in compress(range(count), map(ne, canvas.chars, self.shown_chars)):
            rank[index] = 255
        shown_inks = self.shown_inks
        for index, ink in canvas.inks.items():
            if shown_inks.get(index) != ink:
                rank[index] = 254
        return rank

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
        rank = self._priority(canvas)
        floor = 1
        if budget:
            room = max(8, int(limit / self.cost))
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
        # Error one byte must remove. Rank is halved error in sixteenths, so undo both.
        worth = floor * 32 / 24.0 if budget and floor > 1 else 0.35
        # A pen colours about two of the four sub-pixels, so its error counts twice.
        near_ink = near_paper = worth * 7.5
        near_index = worth * 4
        flat = worth * 7
        image, shown, chars = canvas.pixels, self.shown_pixels, canvas.chars
        inks, width = canvas.inks, canvas.width
        shown_chars, shown_inks = self.shown_chars, self.shown_inks
        age = bytearray(self.age)
        write = out.append
        ink = paper = -1
        expected = -9
        sent = 0
        only_palette = self.colors == "256"
        for index in chosen:
            row, column = divmod(index, cols)
            a = row * 2 * width + column * 2
            b = a + width
            piece = ""
            if index != expected:
                gap = index - expected
                if 0 < gap <= column and expected > 0:
                    piece = "\x1b[C" if gap == 1 else "\x1b[%dC" % gap
                else:
                    piece = "\x1b[%d;%dH" % (row + 1, column + 1)
            char = chars[index]
            p, q, r, s = image[a], image[a + 1], image[b], image[b + 1]
            if char:
                front, back, mask = inks[index], p, -1
            else:
                if p == q and r == s:
                    front, back, mask = p, r, 3
                    if p == r:
                        mask = 0
                else:
                    lp = (p & 255) + (p >> 7 & 510) + (p >> 16)
                    lq = (q & 255) + (q >> 7 & 510) + (q >> 16)
                    lr = (r & 255) + (r >> 7 & 510) + (r >> 16)
                    ls = (s & 255) + (s >> 7 & 510) + (s >> 16)
                    middle = (min(lp, lq, lr, ls) + max(lp, lq, lr, ls)) >> 1
                    mask = (lp > middle) | (lq > middle) << 1 | (lr > middle) << 2 | (ls > middle) << 3
                    if mask:
                        front, back = _MEANS[mask](p, q, r, s)
                    else:
                        front = back = _mean4(p, q, r, s)
                if mask and (front == back or distance(front, back) < flat):
                    if mask in (3, 12, 5, 10, 6, 9):
                        back = ((front ^ back) >> 1 & 0x7F7F7F) + (front & back)
                    else:
                        back = _mean4(p, q, r, s)
                    front, mask = back, 0
            # Pens. A split can be drawn either way round, whichever reuses more of what is set.
            if mask > 0 and ink >= 0 and paper >= 0:
                straight = (distance(front, ink) > near_ink) + (distance(back, paper) > near_paper)
                if straight and (distance(back, ink) > near_ink) + (distance(front, paper) > near_paper) < straight:
                    front, back, mask = back, front, 15 - mask
            codes = ""
            if mask != 0 and char != 32:
                if ink < 0 or (distance(front, ink) > near_ink if mask > 0 else front != ink):
                    number, value = palette(front)
                    if only_palette or (mask > 0 and distance(front, value) <= near_index):
                        codes, ink = "38;5;%d" % number, value
                    else:
                        codes, ink = "38;2;%d;%d;%d" % (front & 255, front >> 8 & 255, front >> 16), front
            if paper < 0 or distance(back, paper) > near_paper:
                number, value = palette(back)
                if only_palette or distance(back, value) <= near_index:
                    more, paper = "48;5;%d" % number, value
                else:
                    more, paper = "48;2;%d;%d;%d" % (back & 255, back >> 8 & 255, back >> 16), back
                codes = codes + ";" + more if codes else more
            if codes:
                piece += "\x1b[" + codes + "m"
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
            age[index] = 0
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
_BOOST = bytes(min(255, index * 3) for index in range(256))
_AGE = bytes(min(127, index * 2) for index in range(256))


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
