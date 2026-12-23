"""The browser's end of terminal_starfield.app. Runs inside Pyodide, in a worker."""

import json
from pathlib import Path

from terminal_starfield.app import App, Drag, MouseEvent, Release, Settings
from terminal_starfield.codec import Encoder, Truth

LOG = Path("/home/pyodide/.local/share/terminal-starfield/flight-log.json")
FPS = 30


class Cockpit:
    def __init__(self):
        self.app = None
        self.saved = ""
        self.frames = 0

    def attach(self, run_json, target, warm):
        """Fly the recorded run again from its first frame, without drawing, to just before `target`."""
        run = json.loads(run_json)
        self.app = app = App(Settings(seed=run["seed"], hull=run["hull"], mode="campaign", demo=True, skill=run["skill"], record_file=LOG))
        app.saver = self._save
        app.true_keys = True
        for index in range(run["skip"] + target):
            if index >= run["skip"] + target - warm:
                app.frame(1 / FPS, run["cols"], run["rows"], 1)
            else:
                app.advance(1 / FPS)
                if app.run.battle is not None and app.run.battle.events:
                    app.run.battle.events.clear()
        app.heard.clear()
        return json.dumps(app.run.battle.signature() if app.run.battle else [])

    def adopt(self, cols, rows, image, letters_json):
        """Carry on from what the page's terminal is showing."""
        encoder = Encoder(cols, rows)
        encoder.fresh = False
        encoder.shown[:] = image.tobytes()
        for index, char, ink in json.loads(letters_json):
            encoder.shown_chars[index] = char
            encoder.shown_inks[index] = ink
        self.app.encoder = encoder

    def frame(self, events_json, dt, cols, rows, budget):
        app = self.app
        for event in json.loads(events_json):
            kind = event[0]
            if kind == "down":
                app.handle(event[1])
            elif kind == "up":
                app.handle(Release(event[1]))
            elif kind == "mouse":
                app.handle(MouseEvent(event[1], event[2], event[3], event[4]))
            elif kind == "drag":
                app.handle(Drag(event[1], event[2]))
            elif kind == "blur":
                app.axes.clear()
                app.fire_until = 0.0
            elif kind == "pause":
                app.paused = app.screen in ("run", "zen")
            elif kind == "auto":
                app.auto = event[1]
        text = app.frame(dt, cols, rows, budget)
        self.frames += 1
        return text

    def status(self):
        """Everything the page shows beside the picture."""
        app = self.app
        encoder, run = app.encoder, app.run
        error = -1.0
        if self.frames % 6 == 0 and app.canvas is not None and isinstance(encoder, Encoder):
            left = Truth(app.canvas.image, app.canvas.cols, app.canvas.rows).errors(int.from_bytes(encoder.shown, "little"))
            error = sum(left) / len(left) / 63.75
        heard, app.heard = app.heard[:80], []
        ship = run.ship
        return json.dumps(dict(bytes=encoder.bytes, sent=encoder.sent, error=error, heard=heard, screen=app.screen, phase=run.phase, pilot=app.pilot is not None,
                               paused=app.paused, seekers=ship.seekers, nova=ship.nova, dash=ship.dash_ready, lock=run.battle.lock if run.battle else 0,
                               share=app.summary() if app.screen == "debrief" else "", saved=self._take_saved()))

    def _save(self, text):
        self.saved = text
        return "The flight file is in your downloads."

    def _take_saved(self):
        text, self.saved = self.saved, ""
        return text

    def log_stamp(self):
        try:
            return LOG.stat().st_mtime_ns
        except OSError:
            return 0
