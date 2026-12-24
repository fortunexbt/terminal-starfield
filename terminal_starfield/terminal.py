"""The real terminal: raw mode, input decoding, and giving it all back however the program ends."""

from __future__ import annotations

import fcntl
import os
import select
import shutil
import signal
import sys
import termios
import time
import tty
from contextlib import AbstractContextManager
from typing import List, Optional, Tuple, Union

from .app import InputEvent, MouseEvent, Release

# Alternate screen, no cursor, no wrapping. Then ask for key releases (kitty protocol) and focus changes,
# which terminals that do not know them ignore.
ENTER_SCREEN = "\x1b[?1049h\x1b[2J\x1b[H\x1b[?25l\x1b[?7l\x1b[?1004h\x1b[>11u\x1b[?u"
LEAVE_SCREEN = "\x1b[<u\x1b[?2026l\x1b[?1004l\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l"
MOUSE_ON, MOUSE_OFF = "\x1b[?1003h\x1b[?1006h", "\x1b[?1003l\x1b[?1006l"
ARROWS = {65: "UP", 66: "DOWN", 67: "RIGHT", 68: "LEFT"}


class Signal:
    """Something the terminal told us that is not a key."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return "Signal({})".format(self.name)


DRAWN, HOLDS, BLUR = Signal("drawn"), Signal("holds"), Signal("blur")
Event = Union[InputEvent, Signal]


class KeyDecoder:
    """Incremental ANSI, SGR mouse and kitty keyboard decoder with bounded storage for half-received escapes."""

    def __init__(self) -> None:
        self.pending = b""
        self.escape_started: Optional[float] = None

    @staticmethod
    def _mouse(sequence: bytes) -> Optional[MouseEvent]:
        fields = sequence[3:-1].split(b";")
        if sequence[-1:] not in (b"M", b"m") or len(fields) != 3 or any(not field.isdigit() or len(field) > 5 for field in fields):
            return None
        button, x, y = map(int, fields)
        if 0 <= button <= 255 and 1 <= x <= 65535 and 1 <= y <= 65535:
            return MouseEvent(button, x, y, sequence[-1:] == b"m")
        return None

    @staticmethod
    def _sequence(sequence: bytes) -> Optional[Event]:
        if sequence.startswith(b"\x1b[<"):
            return KeyDecoder._mouse(sequence)
        final, body = sequence[-1], sequence[2:-1]
        if final == ord("R") and b";" in body:
            return DRAWN
        if final == ord("u") and body.startswith(b"?"):
            return HOLDS
        if sequence == b"\x1b[O":
            return BLUR
        fields = [part.split(b":") for part in body.split(b";")]

        def number(field: int, part: int, default: int) -> int:
            try:
                text = fields[field][part]
            except IndexError:
                return default
            return int(text) if text.isdigit() and len(text) < 8 else default

        kind = number(1, 1, 1)
        held = max(0, number(1, 0, 1) - 1)
        if final in ARROWS:
            key = ARROWS[final]
        elif final == ord("u"):
            code = number(0, 0, 0)
            if code == 27:
                key = "ESC"
            elif 8 <= code < 0x2000:
                key = chr(code).lower()
            else:
                return None
            if held & 4:
                if key != "c":
                    return None
                key = "\x03"
            elif held & 1 and key == "/":
                key = "?"
        else:
            return None
        if kind == 3:
            return Release(key)
        # Repeats add nothing once releases are reported.
        return None if kind == 2 else key

    def feed(self, data: bytes, now: Optional[float] = None) -> List[Event]:
        now = time.monotonic() if now is None else now
        buffer = self.pending + data
        cursor = 0
        keys: List[Event] = []
        while cursor < len(buffer):
            char = buffer[cursor]
            if char != 27:
                if char < 128:
                    keys.append(chr(char))
                cursor += 1
                self.escape_started = None
                continue
            if self.escape_started is None:
                self.escape_started = now
            if cursor + 1 < len(buffer) and buffer[cursor + 1] not in (ord("["), ord("O")):
                keys.append("ESC")
                cursor += 1
                self.escape_started = None
                continue
            end = next((index for index in range(cursor + 2, min(len(buffer), cursor + 65)) if 64 <= buffer[index] <= 126), None)
            if end is not None:
                event = self._sequence(buffer[cursor:end + 1])
                if event is not None:
                    keys.append(event)
                cursor = end + 1
                self.escape_started = None
            elif len(buffer) - cursor > 64:
                # Nothing we understand is this long.
                cursor = len(buffer)
                self.escape_started = None
            elif now - self.escape_started >= 0.04:
                keys.append("ESC")
                cursor = len(buffer)
                self.escape_started = None
            else:
                break
        self.pending = buffer[cursor:]
        return keys


class TerminalSession(AbstractContextManager):
    """Owns terminal state and guarantees restoration on every exit path."""

    def __init__(self, mouse: bool = True) -> None:
        self.mouse = mouse
        self.fd = sys.stdin.fileno()
        self.out = sys.stdout.fileno()
        self.settings = None
        self.flags = 0
        self.resized = False
        self.old_winch = None
        self.old_term = None
        self.decoder = KeyDecoder()
        self.outbox = b""

    def __enter__(self) -> "TerminalSession":
        self.settings = termios.tcgetattr(self.fd)
        self.flags = fcntl.fcntl(self.out, fcntl.F_GETFL)
        tty.setcbreak(self.fd)
        self.old_winch = signal.getsignal(signal.SIGWINCH)
        self.old_term = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGWINCH, self._on_resize)
        signal.signal(signal.SIGTERM, self._on_terminate)
        sys.stdout.write(ENTER_SCREEN + (MOUSE_ON if self.mouse else ""))
        sys.stdout.flush()
        # A slow line must never stop the game, so writes take what fits and the rest waits.
        fcntl.fcntl(self.out, fcntl.F_SETFL, self.flags | os.O_NONBLOCK)
        return self

    def _on_resize(self, _signum: int, _frame: object) -> None:
        self.resized = True

    def _on_terminate(self, _signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        fcntl.fcntl(self.out, fcntl.F_SETFL, self.flags)
        sys.stdout.write((MOUSE_OFF if self.mouse else "") + LEAVE_SCREEN)
        sys.stdout.flush()
        if self.settings is not None:
            # Late cursor reports would otherwise be typed at the shell prompt.
            termios.tcsetattr(self.fd, termios.TCSAFLUSH, self.settings)
        if self.old_winch is not None:
            signal.signal(signal.SIGWINCH, self.old_winch)
        if self.old_term is not None:
            signal.signal(signal.SIGTERM, self.old_term)

    @staticmethod
    def size() -> Tuple[int, int]:
        size = shutil.get_terminal_size((100, 30))
        return max(20, size.columns), max(8, size.lines)

    def read(self, wait: float = 0.0) -> List[Event]:
        data = bytearray()
        while select.select([self.fd], [], [], 0.0 if data else wait)[0]:
            try:
                chunk = os.read(self.fd, 4096)
            except BlockingIOError:
                break
            if not chunk:
                break
            data.extend(chunk)
        return self.decoder.feed(bytes(data))

    def write(self, data: bytes = b"") -> bool:
        """Queue bytes and send what fits. True when nothing is left waiting."""
        self.outbox += data
        while self.outbox:
            try:
                sent = os.write(self.out, self.outbox[:65536])
            except BlockingIOError:
                return False
            self.outbox = self.outbox[sent:]
        return True
