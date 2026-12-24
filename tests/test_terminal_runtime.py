"""Exercise real terminal setup, input, resizing, and cleanup on supported OSes."""

import fcntl
import os
from pathlib import Path
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from vt import Terminal  # noqa: E402


class TerminalHarness:
    initial_marker = b"Daily run"

    def startup_args(self):
        return ["--no-record"]

    def setUp(self):
        self.master, self.slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.slave)
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        self.settings = termios.tcgetattr(self.slave)
        env = dict(os.environ, TERM="xterm-256color", PYTHONDONTWRITEBYTECODE="1")
        env.pop("COLUMNS", None)
        env.pop("LINES", None)
        self.process = subprocess.Popen(
            [sys.executable, "starfield.py", "--ascii", "--no-color", "--fps", "30", "--seed", "7"] + self.startup_args(),
            cwd=Path(__file__).resolve().parents[1], stdin=self.slave, stdout=self.slave,
            stderr=self.slave, env=env, start_new_session=True,
        )
        self.addCleanup(self.stop_child)
        self.output = b""
        self.read_until(self.initial_marker)

    def stop_child(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=20)

    def screen_shows(self, words, size=(80, 24)):
        """Wait until a terminal reading this output would show `words`. Frames only carry what changed."""
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            if select.select([self.master], [], [], .1)[0]:
                self.output += os.read(self.master, 65536)
            terminal = Terminal(*size)
            whole = self.output[:self.output.rfind(b"\x1b[?2026l") + 8]
            terminal.feed(re.sub(rb"\x1b\[[<>?][0-9;]*[a-z]", b"", whole))
            if words in "".join(terminal.glyphs):
                return
        self.fail("never showed " + words)

    def read_until(self, marker):
        deadline = time.monotonic() + 40
        while marker not in self.output and time.monotonic() < deadline:
            if select.select([self.master], [], [], .1)[0]:
                self.output += os.read(self.master, 65536)
        self.assertTrue(marker in self.output, repr(self.output[-4000:]))

    def assert_restored(self):
        while select.select([self.master], [], [], 0)[0]:
            self.output += os.read(self.master, 65536)
        settings = termios.tcgetattr(self.slave)
        # macOS sets its pending-input bookkeeping flag on tcsetattr itself.
        settings[3] &= ~getattr(termios, "PENDIN", 0)
        expected = list(self.settings)
        expected[3] &= ~getattr(termios, "PENDIN", 0)
        self.assertEqual(settings, expected)
        self.assertNotIn(b"Traceback", self.output)


class TerminalRuntimeTests(TerminalHarness, unittest.TestCase):
    def test_fly_pause_resize_and_quit(self):
        os.write(self.master, b"\r")
        self.screen_shows("sector 1 of 3")
        os.write(self.master, b"\r")
        self.screen_shows("Shield")
        os.write(self.master, b"p")
        self.screen_shows("Paused")
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 12, 30, 0, 0))
        self.process.send_signal(signal.SIGWINCH)
        self.read_until(b"Needs 40 by 16")
        self.process.send_signal(signal.SIGINT)
        self.read_until(b"\x1b[?1049l")
        self.assertEqual(self.process.wait(timeout=20), 0)
        self.assert_restored()

    def test_fragmented_mouse_and_quit_restore_mouse_modes(self):
        self.assertIn(b"\x1b[?1003h\x1b[?1006h", self.output)
        # A click on empty sky, cut in half on the way.
        os.write(self.master, b"\x1b[<0;79;")
        os.write(self.master, b"1M\x1b[<0;79;1m")
        os.write(self.master, b"q")
        self.read_until(b"\x1b[?1003l\x1b[?1006l")
        self.assertEqual(self.process.wait(timeout=20), 0)
        self.assert_restored()

    def test_sigterm_restores_the_terminal_without_a_traceback(self):
        self.process.send_signal(signal.SIGTERM)
        self.read_until(b"\x1b[?1049l")
        self.process.wait(timeout=20)
        self.assert_restored()


class DemoTerminalTests(TerminalHarness, unittest.TestCase):
    initial_marker = b"Autopilot"

    def startup_args(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.record_path = Path(temporary.name) / "records.json"
        return ["--demo", "--record-file", str(self.record_path)]

    def test_any_key_takes_the_ship_and_leaves_no_log(self):
        os.write(self.master, b" ")
        self.screen_shows("You have the ship")
        self.process.send_signal(signal.SIGINT)
        self.read_until(b"\x1b[?1049l")
        self.assertEqual(self.process.wait(timeout=20), 0)
        self.assertFalse(self.record_path.exists())
        self.assert_restored()
