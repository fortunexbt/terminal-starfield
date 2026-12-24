# Terminal Starfield

A space roguelite drawn with text. It is written in Python, and it stays playable when the line between you and the machine is slow.

**Zero dependencies.** The terminal game is Python and its standard library, with no third-party packages. The browser version runs on [Pyodide](https://pyodide.org), which is Python compiled for the browser, served from the page's own address and checked against a SHA-256 at every build. setuptools builds the package, and Vite and Playwright build and test the page.

[Play it in your browser](https://terminal-starfield.vercel.app). It is the same Python.

![A ship fighting beside a ringed planet, drawn with coloured block characters](https://raw.githubusercontent.com/fortunexbt/terminal-starfield/main/docs/flight.png)

## Fly it

```bash
pipx install git+https://github.com/fortunexbt/terminal-starfield
starfield
```

Or from a clone, with nothing to install:

```bash
git clone https://github.com/fortunexbt/terminal-starfield.git
cd terminal-starfield
python3 starfield.py
```

You need Python 3.9 or newer on macOS or Linux, or Windows through WSL. Any terminal with 256 colours works, and 24-bit colour looks better. `--ascii` uses plain ASCII characters, and `--no-color` or the `NO_COLOR` variable removes the colour.

## Why it plays over a slow line

A full-colour picture of 120 by 36 cells costs tens of kilobytes. At 30 pictures a second that is more than many ssh links carry, so terminal games either look plain or fall seconds behind your hands.

At any line speed you set, no frame here exceeds its byte budget. The encoder in [`codec.py`](terminal_starfield/codec.py) does it like this:

1. It keeps a copy of what your terminal shows and compares it with the new picture, a quarter of a cell at a time.
2. It ranks the cells by how wrong they look, how long they have waited and whether they are near your ship or its target.
3. It writes each cell in the cheapest form that is close enough: two colours split by a block character, a run of spaces, a colour that is already set, or a palette entry. When bytes are short, close enough gets looser.
4. When the sky slides sideways it asks the terminal to scroll what it already has.
5. It stops before the budget runs out.

Over ssh the game asks your terminal for its cursor position after every frame (`CSI 6n`). The answer comes back when the frame has been drawn, so the game measures the real speed of the line and sets its own budget. Press `L` to watch it. `--link 16` caps it at 16 KB/s.

The tests check the budget on frames from a real fight at four budgets, and check that an independent terminal in [`tools/vt.py`](tools/vt.py) ends up showing what the encoder thinks it shows.

Two limits. On a very slow line a picture that stops moving stays slightly rough instead of sharpening all the way. And I have not yet measured the finished encoder against half-block or Braille drawing. `tools/codec_bench.py` is written to do that.

## The game

Three sectors, each held by one faction, each ending at a flagship. A run takes about seven minutes in the cockpit.

| Who | How they fight | What helps |
|:--|:--|:--|
| Wreckers | Dive, fire, and break off when you aim at them. Hookships steal your salvage and run. | Power to guns |
| The Line | Hold formation and fire one volley with one gap in it. A Warden shields the rest. | Power to sensors |
| The Choir | Fire at where you are about to be. Leeches knock out a system. | Power to engines |

Your reactor feeds four systems, and you move its power while you fight.

| Key | System | More power gives you |
|:--|:--|:--|
| `1` | Sensors | More warning before a shot lands, and a faster seeker lock |
| `2` | Shields | A bigger shield that comes back sooner |
| `3` | Engines | More speed and a quicker dash |
| `4` | Guns | More shots and less heat |

| Key | Action |
|:--|:--|
| `W A S D`, arrows or mouse | Fly |
| `Space` or left button | Fire. `T` lets the guns fire on their own |
| `F` | Dash |
| `Q` or right button | Launch a seeker |
| `E` | Nova, when it is charged |
| `5` | Spread the power evenly |
| `P` | Pause, and read the manual |
| `L` | Show the speed of the line |

Between fights you pick your way across a chart of fights, stations, signals and debris fields. Signals ask a question and the answers have different costs. Finished runs earn marks, which buy modules and starting fits, and winning opens a harder depth.

`starfield --daily` is one shared run a day, with the same sky and the same ship for everyone and no unlocks.

### How hard it is

<!-- balance-table:start -->
| Autopilot | Runs | Finishes the campaign |
|:--|--:|--:|
| Good reactions, moves power | 64 | 55% (±12.2) |
| Good reactions, never moves it | 64 | 48% (±12.2) |
| Slow reactions, never moves it | 32 | 13% (±11.5) |
<!-- balance-table:end -->

The autopilot is a program, so these numbers compare builds of the game with each other. They do not say how often you will win.

## Flights you can share

The simulation runs in fixed steps of 1/60 s and uses only arithmetic that gives the same answer on every machine. A run is its seed plus the commands you gave, so press `S` at the end and you get a small text file that flies the whole run again.

```bash
starfield --verify last.flight                     # fly it again and check the score
starfield --replay last.flight                     # watch it
starfield --replay last.flight --cast last.cast    # turn it into an asciinema recording
```

Finished runs go into `~/.local/share/terminal-starfield/flight-log.json`. Logs from version 4 still open. `--records` prints yours and `--no-record` turns it off.

## Stills

```bash
starfield --snapshot 120x36
starfield --snapshot 100x34 --snapshot-screen boss --seed 7
```

`--snapshot-screen` takes `playing`, `title`, `chart`, `draft`, `event`, `station`, `boss`, `debrief`, `hangar` or `manual`. The same options always print the same frame.

## The web page

The page in [`web`](web) opens on a recording of a real run, stored as the exact terminal text the engine wrote. While it plays, Python loads in a worker and flies the same run from its seed to a frame just ahead. When the recording reaches that frame, the live game carries on from it.

```bash
cd web
npm ci
npm run dev        # http://localhost:4231
```

Run `python3 tools/record_web.py` after any change to the rules, the renderer or the encoder. The recording has to match the code.

`npm run dev` and `npm run build` first download the Pyodide files listed in [`web/src/pyodide.json`](web/src/pyodide.json) and stop if one doesn't match its SHA-256.

## Checks

```bash
python3 -m unittest discover -s tests
python3 tools/balance.py --runs 100
```

## Licence

[MIT](LICENSE). The page uses B612 and B612 Mono under the SIL Open Font License 1.1, with the files and licences in [web/src/fonts](web/src/fonts). It also serves [Pyodide 314.0.7](https://github.com/pyodide/pyodide/tree/314.0.7), unmodified, under the Mozilla Public License 2.0.
