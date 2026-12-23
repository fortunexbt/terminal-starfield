"""A small terminal, written separately from the encoder so it can catch the encoder lying.

It understands exactly the sequences the game sends, raises on anything else, and can say what each
quarter of each cell looks like.
"""

import re

TOKEN = re.compile(r"\x1b\[([?>]?)([0-9;]*)([@A-Za-z])|(\n|[^\x1b])")
QUADRANTS = {" ": 0, "▘": 1, "▝": 2, "▀": 3, "▖": 4, "▌": 5, "▞": 6, "▛": 7, "▗": 8, "▚": 9, "▐": 10, "▜": 11, "▄": 12, "▙": 13, "▟": 14, "█": 15}
# Share of a quarter cell that the two Braille dots in it cover when both are set (a dot is about 0.4 of its slot).
BRAILLE_COVER = 0.4
LEVELS = (0, 95, 135, 175, 215, 255)


def index_color(number):
    if number >= 232:
        level = 8 + 10 * (number - 232)
        return (level, level, level)
    number -= 16
    return (LEVELS[number // 36], LEVELS[number // 6 % 6], LEVELS[number % 6])


class Terminal:
    def __init__(self, cols, rows):
        self.cols, self.rows = cols, rows
        self.glyphs = [" "] * (cols * rows)
        self.picture = bytearray(cols * rows * 16)          # RGB0, two by two per cell
        self.ink, self.paper = (255, 255, 255), (0, 0, 0)
        self.x = self.y = 0
        self.rest = b""
        self.region = (1, rows)
        self.writes = 0

    def feed(self, data):
        """Accepts bytes cut anywhere, the way a line delivers them."""
        data = self.rest + data
        text = data.decode("utf-8", "ignore") if data else ""
        # Keep back an unfinished character or sequence.
        keep = 0
        for back in range(1, min(4, len(data)) + 1):
            byte = data[-back]
            if byte & 0xC0 == 0xC0:
                keep = back if (2 if byte < 0xE0 else 3 if byte < 0xF0 else 4) > back else 0
                break
            if byte < 0x80:
                break
        tail = data.rfind(b"\x1b", max(0, len(data) - 48))
        if tail >= 0 and not re.match(rb"\x1b\[[?>]?[0-9;]*[@A-Za-z]", data[tail:]):
            keep = max(keep, len(data) - tail)
        self.rest = data[len(data) - keep:] if keep else b""
        if keep:
            text = data[:len(data) - keep].decode("utf-8")
        position = 0
        for match in TOKEN.finditer(text):
            if match.start() != position:
                raise ValueError("cannot read {!r}".format(text[position:position + 20]))
            position = match.end()
            private, body, final, char = match.groups()
            if char == "\n":
                self.y += 1
            elif char:
                self._put(char)
            elif private:
                if final not in "hlu":
                    raise ValueError("unknown private sequence")
            elif final == "m":
                self._sgr(body)
            elif final == "H":
                fields = [int(f or 1) for f in body.split(";")] if body else [1, 1]
                self.y, self.x = fields[0] - 1, (fields[1] if len(fields) > 1 else 1) - 1
            elif final == "C":
                self.x += int(body or 1)
            elif final == "r":
                self.region = tuple(int(f) for f in body.split(";")) if body else (1, self.rows)
                self.x = self.y = 0
            elif final in "ST":
                self._scroll(1 if final == "S" else -1)
            elif final in "P@":
                self._slide(1 if final == "P" else -1)
            elif final == "J":
                self.glyphs = [" "] * (self.cols * self.rows)
                self.picture[:] = bytes((*self.paper, 0)) * (self.cols * self.rows * 4)
            elif final != "n":
                raise ValueError("unknown sequence " + final)
        if position != len(text):
            raise ValueError("cannot read {!r}".format(text[position:position + 20]))

    # What a scroll uncovers differs between terminals, so here it is a colour nobody would leave there.
    BLANK = bytes((255, 0, 255, 0))

    def _scroll(self, step):
        first, last, size = self.region[0] - 1, self.region[1], self.cols * 16
        block = self.picture[first * size:last * size]
        blank = self.BLANK * (self.cols * 4)
        self.picture[first * size:last * size] = block[size:] + blank if step > 0 else blank + block[:-size]
        glyphs = self.glyphs[first * self.cols:last * self.cols]
        empty = [" "] * self.cols
        self.glyphs[first * self.cols:last * self.cols] = glyphs[self.cols:] + empty if step > 0 else empty + glyphs[:-self.cols]

    def _slide(self, step):
        if self.x:
            raise ValueError("rows only slide as a whole")
        for line in (self.y * 2, self.y * 2 + 1):
            a, b = line * self.cols * 8, (line + 1) * self.cols * 8
            row = self.picture[a:b]
            self.picture[a:b] = row[8:] + self.BLANK * 2 if step > 0 else self.BLANK * 2 + row[:-8]
        a, b = self.y * self.cols, (self.y + 1) * self.cols
        row = self.glyphs[a:b]
        self.glyphs[a:b] = row[1:] + [" "] if step > 0 else [" "] + row[:-1]

    def _sgr(self, body):
        codes = [int(c or 0) for c in body.split(";")]
        i = 0
        while i < len(codes):
            code = codes[i]
            if code == 0:
                self.ink, self.paper = (255, 255, 255), (0, 0, 0)
                i += 1
            elif code in (38, 48):
                if codes[i + 1] == 2:
                    color, i = tuple(codes[i + 2:i + 5]), i + 5
                    if len(color) != 3 or max(color) > 255:
                        raise ValueError("bad colour")
                else:
                    color, i = index_color(codes[i + 2]), i + 3
                if code == 38:
                    self.ink = color
                else:
                    self.paper = color
            else:
                raise ValueError("unknown SGR {}".format(code))

    def _put(self, char):
        if not (0 <= self.x < self.cols and 0 <= self.y < self.rows):
            raise ValueError("wrote outside the screen at {},{}".format(self.x, self.y))
        self.writes += 1
        ink, paper = self.ink, self.paper
        self.glyphs[self.y * self.cols + self.x] = char
        point = ord(char)
        if char in QUADRANTS:
            mask = QUADRANTS[char]
            four = [ink if mask >> i & 1 else paper for i in range(4)]
        elif 0x2800 <= point < 0x2900:
            dots = point - 0x2800
            four = []
            for pair in ((0x01, 0x02), (0x08, 0x10), (0x04, 0x40), (0x20, 0x80)):
                cover = BRAILLE_COVER * sum(1 for bit in pair if dots & bit) / 2
                four.append(tuple(round(b + (a - b) * cover) for a, b in zip(ink, paper)))
        else:
            four = [paper] * 4
        stride = self.cols * 8
        at = self.y * 2 * stride + self.x * 8
        self.picture[at:at + 8] = bytes((*four[0], 0, *four[1], 0))
        at += stride
        self.picture[at:at + 8] = bytes((*four[2], 0, *four[3], 0))
        self.x += 1
