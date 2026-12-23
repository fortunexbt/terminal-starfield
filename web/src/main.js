import './style.css';
import { Grid, Painter, readRun } from './screen.js';
import { Sound } from './sound.js';
import { sections } from './sections.js';

const $ = (selector) => document.querySelector(selector);
const SPEEDS = [8, 16, 32, 64, 128, 256, 0];
const FPS = 30;
const wide = matchMedia('(min-width: 760px)').matches;
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
const stage = $('.stage');
const canvas = $('.screen');
const painter = new Painter(canvas);
const sound = new Sound();

let grid = new Grid(wide ? 144 : 46, wide ? 44 : 40);
let tape = null;            // the recorded run's header
const frames = [];
let at = 0;                 // next recorded frame
let taped = false;          // the whole recording has arrived
let playing = !calm;
let live = false;
let booted = false;
let handover = -1;          // the recorded frame Python takes over at
let share = 0;
let busy = false;           // a frame is being made in the worker
let status = { pilot: true, phase: 'battle', screen: 'run' };
let wants = false;          // someone pressed a key before Python was ready
let visible = true;
let events = [];
let pointer = null;
let worker = null;
let clock = 0;
let last = 0;
const sizes = new Uint32Array(120);
let error = 0;
let rate = 0;

// The line

const speed = $('#speed');
const trace = $('.trace');
const pen = trace.getContext('2d');
const SPECTRUM = ['#230a37', '#792be2', '#8230ff', '#305cfe', '#135b65', '#2ff8be', '#187f50', '#2def49', '#d8ea2c', '#ff9a30', '#df392a', '#e02f50', '#d3284b', '#ce273d', '#7c2433'];
const budget = () => Math.floor(SPEEDS[speed.value] * 1000 / FPS);
const label = (kbs) => (kbs ? `${kbs} KB/s` : 'No limit');

function drawTrace() {
  const { width, height } = trace;
  pen.clearRect(0, 0, width, height);
  const cap = budget() || Math.max(...sizes, 1);
  const step = width / sizes.length;
  const top = height * 0.12;
  for (let i = 0; i < sizes.length; i++) {
    const tall = Math.min(1, sizes[i] / cap) * (height - top);
    pen.fillStyle = SPECTRUM[Math.floor(i / sizes.length * SPECTRUM.length)];
    pen.fillRect(Math.floor(i * step), height - tall, Math.max(1, Math.ceil(step) - 1), tall);
  }
  pen.fillStyle = '#eee5d6';
  pen.globalAlpha = 0.55;
  if (budget()) pen.fillRect(0, Math.round(top), width, Math.max(1, devicePixelRatio));
  pen.globalAlpha = 1;
}

function note(size) {
  sizes.copyWithin(0, 1);
  sizes[sizes.length - 1] = size;
  rate += (size * FPS / 1000 - rate) * 0.08;
}

function showLine() {
  $('[data-speed]').textContent = label(SPEEDS[live ? speed.value : SPEEDS.indexOf(tape?.speed ?? 64)]);
  const ready = live || !worker ? '' : ` Python ${Math.round(share * 100)}%`;
  const picture = error ? `, picture ${(100 - error * 100).toFixed(1)}% right` : '';
  $('[data-now]').textContent = live || Number(speed.value) === SPEEDS.indexOf(tape?.speed)
    ? `${(sizes[sizes.length - 1]).toLocaleString('en')} bytes a frame${wide ? picture : ''}${ready && wide ? '.' + ready : ''}`
    : `${label(SPEEDS[speed.value])} once Python is ready, ${Math.round(share * 100)}%`;
}

speed.addEventListener('input', () => {
  boot();
  showLine();
  drawTrace();
});

// Messages on the picture

let quiet = 0;
function say(text, seconds = 3) {
  $('[data-say]').textContent = text;
  $('[data-say]').classList.add('on');
  clearTimeout(quiet);
  if (seconds) quiet = setTimeout(() => $('[data-say]').classList.remove('on'), seconds * 1000);
}

// Size

function fit() {
  const box = stage.getBoundingClientRect();
  if (live && !fit.locked) {
    const cols = wide ? Math.max(96, Math.min(168, Math.round(box.width / 10))) : 46;
    const cell = box.width / cols;
    const rows = Math.max(wide ? 30 : 34, Math.min(wide ? 60 : 52, Math.round(box.height / (cell * 2.04))));
    if (cols !== grid.cols || rows !== grid.rows) fit.next = [cols, rows];
  }
  // Cells may stretch a little to fill the window. Past that, the picture keeps its shape.
  let width = box.width;
  let height = box.height;
  const shape = (height / grid.rows) / (width / grid.cols);
  if (shape > 2.4) height = width / grid.cols * 2.4 * grid.rows;
  if (shape < 1.72) width = height / grid.rows / 1.72 * grid.cols;
  const ratio = Math.min(devicePixelRatio || 1, 2);
  for (const element of [canvas, $('.poster img')]) {
    element.style.width = `${width}px`;
    element.style.height = `${height}px`;
  }
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  trace.width = trace.clientWidth * ratio;
  trace.height = trace.clientHeight * ratio;
  painter.paint(grid);
  drawTrace();
}
fit.locked = true;
fit.next = null;
addEventListener('resize', () => {
  fit.locked = false;
  fit();
});

// The recording

async function load() {
  for await (const part of readRun(`/run/${wide ? 'wide' : 'tall'}.run.gz`)) {
    if (!tape) {
      tape = part;
      grid = new Grid(tape.cols, tape.rows);
      speed.value = SPEEDS.indexOf(tape.speed);
      fit();
      continue;
    }
    frames.push(part);
    if (frames.length === 1) {
      step();
      painter.paint(grid);
      $('.poster').classList.add('gone');
    }
  }
  taped = true;
}

function step() {
  if (at >= frames.length) {
    if (!taped) return;
    at = 0;
    handover = -1;
    if (booted) meet();
  }
  grid.age();
  grid.write(frames[at]);
  note(tape.bytes?.[at] ?? new TextEncoder().encode(frames[at]).length);
  if (tape.errors) error = tape.errors[Math.floor(at / tape.every)] ?? error;
  at++;
}

// Python

function boot() {
  if (worker) return;
  worker = new Worker(new URL('./engine.worker.js', import.meta.url), { type: 'module' });
  worker.onmessage = ({ data }) => replies[data.type](data);
  worker.postMessage({ type: 'boot' });
}

/** Agree on a recorded frame a little ahead. Python flies there while the recording keeps playing. */
function meet(lead = 75) {
  handover = -2;
  const target = Math.min(at + lead, frames.length - 1);
  worker.postMessage({ type: 'attach', run: JSON.stringify(tape), target });
}

const replies = {
  progress(data) {
    share = data.share;
  },
  booted() {
    booted = true;
    if (tape) meet(playing ? 75 : 0);
  },
  attached({ target, took, signature }) {
    if (at > target + 1) {
      meet(Math.ceil(took / 1000 * FPS * 1.5) + 30);
      return;
    }
    handover = target;
    window.dispatchEvent(new CustomEvent('starfield:attached', { detail: { target, signature } }));
  },
  frame(data) {
    busy = false;
    if (data.cols !== grid.cols || data.rows !== grid.rows) {
      grid = new Grid(data.cols, data.rows);
      fit();
    }
    grid.age();
    grid.write(data.text);
    painter.paint(grid);
    const next = JSON.parse(data.status);
    note(next.bytes);
    if (next.error >= 0) error = next.error;
    sound.play(next.heard);
    if (status.pilot && !next.pilot) {
      sound.start();
      canvas.setAttribute('aria-label', 'Terminal Starfield. You are flying.');
    }
    status = next;
    sound.hum(next.phase === 'battle' && next.screen === 'run' && !next.paused ? 0.05 : 0);
    document.body.classList.toggle('flying', !next.pilot && next.phase === 'battle' && !next.paused);
    $('[data-after]').hidden = !next.share;
    if (next.saved) download(next.saved);
    pad();
    perf.worker.push(data.took);
    if (perf.worker.length > 300) perf.worker.shift();
  },
  notice({ text }) {
    say(text, 5);
  },
  error({ message }) {
    busy = false;
    console.error(message);
    if (!live) say('Python could not start here, so this stays a recording. The commands below run the game on your machine.', 0);
  },
};

function goLive() {
  const { image, letters } = grid.snapshot();
  worker.postMessage({ type: 'adopt', cols: grid.cols, rows: grid.rows, image, letters: JSON.stringify(letters) }, [image.buffer]);
  live = true;
  if (wants) {
    events.unshift(['down', '\t'], ['up', '\t']);
    say(wide ? 'You have the ship. W A S D or the mouse to fly, Space to fire.' : 'You have the ship. Drag to fly. The guns fire on their own.', 4);
  }
}

// The clock

const perf = window.starfield = { main: [], worker: [], get live() { return live; }, get status() { return status; }, get grid() { return grid; }, get at() { return at; }, get handover() { return handover; } };

function tick(now) {
  requestAnimationFrame(tick);
  const dt = Math.min(0.1, (now - last) / 1000);
  last = now;
  if (!visible || document.hidden) return;
  const began = performance.now();
  clock += dt;
  if (live) {
    if (!busy && clock >= 1 / FPS - 0.004) {
      flushPointer();
      if (fit.next && status.screen) {
        fit.wanted = fit.next;
        fit.next = null;
      }
      const [cols, rows] = fit.wanted ?? [grid.cols, grid.rows];
      busy = true;
      worker.postMessage({ type: 'frame', events: JSON.stringify(events), dt: Math.min(0.1, clock), cols, rows, budget: budget() });
      events = [];
      clock = 0;
    }
  } else if (playing && tape && clock >= 1 / FPS) {
    clock = Math.min(clock - 1 / FPS, 1 / FPS);
    if (handover >= 0 && at >= handover) goLive();
    else {
      step();
      painter.paint(grid);
    }
  } else if (!playing && handover >= 0) {
    playing = true;
  }
  if (Math.floor(now / 200) !== tick.last) {
    tick.last = Math.floor(now / 200);
    showLine();
  }
  drawTrace();
  perf.main.push(performance.now() - began);
  if (perf.main.length > 600) perf.main.shift();
}

// Hands

const KEYS = { ArrowUp: 'UP', ArrowDown: 'DOWN', ArrowLeft: 'LEFT', ArrowRight: 'RIGHT', Enter: '\r', Escape: 'ESC', ' ': ' ' };
function named(event) {
  if (KEYS[event.key]) return KEYS[event.key];
  if (/^Key[WASD]$/.test(event.code)) return event.code[3].toLowerCase();
  return event.key.length === 1 ? event.key.toLowerCase() : '';
}

function reach() {
  boot();
  sound.start();
  if (!live && !wants) {
    wants = true;
    say(calm && !playing ? 'Starting Python. You fly as soon as it is ready.' : 'You have the ship as soon as Python is ready. Until then this is a recording.', 4);
  }
}

const busyWith = (target) => target.closest?.('input, a, button, main');
addEventListener('keydown', (event) => {
  if (!visible || event.metaKey || event.ctrlKey || event.altKey || busyWith(event.target)) return;
  const key = named(event);
  if (!key) return;
  event.preventDefault();
  if (event.repeat) return;
  if (!live) {
    reach();
    return;
  }
  events.push(['down', key]);
});
addEventListener('keyup', (event) => {
  const key = named(event);
  if (live && key) events.push(['up', key]);
});
addEventListener('blur', () => live && events.push(['blur']));

const cellAt = (event) => {
  const box = canvas.getBoundingClientRect();
  return [1 + (event.clientX - box.left) / box.width * grid.cols, 1 + (event.clientY - box.top) / box.height * grid.rows];
};
let finger = null;
let pending = null;
canvas.addEventListener('pointerdown', (event) => {
  if (!live) {
    reach();
    return;
  }
  sound.start();
  const [x, y] = cellAt(event);
  if (event.pointerType === 'mouse') {
    events.push(['mouse', event.button, x, y, false]);
    canvas.setPointerCapture(event.pointerId);
    return;
  }
  const panel = status.phase === 'battle' && !status.pilot && y > grid.rows - 5;
  if (status.phase !== 'battle' || status.screen !== 'run' || status.paused || panel) {
    events.push(['mouse', 0, x, y, false], ['mouse', 0, x, y, true]);
    return;
  }
  if (finger) return;
  finger = { id: event.pointerId, x, y };
  canvas.setPointerCapture(event.pointerId);
  if (status.pilot) events.push(['auto', true]);
  events.push(['drag', 0, 0]);
});
canvas.addEventListener('pointermove', (event) => {
  if (!live) return;
  const [x, y] = cellAt(event);
  if (event.pointerType === 'mouse') pending = ['mouse', 35, x, y, false];
  else if (finger?.id === event.pointerId) {
    const moved = pending?.[0] === 'drag' ? pending : ['drag', 0, 0];
    pending = ['drag', moved[1] + x - finger.x, moved[2] + y - finger.y];
    finger.x = x;
    finger.y = y;
  }
});
function flushPointer() {
  if (pending) events.push(pending);
  pending = null;
}
for (const name of ['pointerup', 'pointercancel']) {
  canvas.addEventListener(name, (event) => {
    if (finger?.id === event.pointerId) finger = null;
    else if (live && event.pointerType === 'mouse') events.push(['mouse', event.button, ...cellAt(event), true]);
  });
}
canvas.addEventListener('contextmenu', (event) => event.preventDefault());

const buttons = [...document.querySelectorAll('.pad button')];
buttons.forEach((button) => button.addEventListener('pointerdown', (event) => {
  event.preventDefault();
  if (!live) reach();
  else {
    sound.start();
    events.push(['down', button.dataset.key], ['up', button.dataset.key]);
  }
}));
function pad() {
  const fighting = status.phase === 'battle' && status.screen === 'run';
  const state = {
    f: [`Dash`, fighting && status.dash >= 1, 'var(--amber)'],
    q: [`Seeker ${status.seekers}`, fighting && status.seekers > 0 && status.lock >= 1, 'var(--violet)'],
    e: [status.nova >= 100 ? 'Nova' : `Nova ${Math.floor(status.nova)}%`, fighting && status.nova >= 100, 'var(--ink)'],
    p: [status.paused ? 'Resume' : 'Pause', fighting, 'transparent'],
  };
  for (const button of buttons) {
    const [text, ready, color] = state[button.dataset.key];
    if (button.textContent !== text) button.textContent = text;
    button.classList.toggle('ready', Boolean(ready));
    button.style.setProperty('--c', color);
  }
}

// Switches

$('[data-sent]').addEventListener('click', ({ currentTarget }) => {
  painter.sent = painter.sent ? 0 : 1;
  currentTarget.setAttribute('aria-pressed', String(Boolean(painter.sent)));
  painter.paint(grid);
});
const soundButton = $('[data-sound]');
const showSound = () => {
  soundButton.setAttribute('aria-pressed', String(sound.on));
  soundButton.textContent = sound.on ? 'Sound on' : 'Sound off';
};
soundButton.addEventListener('click', () => {
  sound.toggle();
  showSound();
});
showSound();

function download(text) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
  link.download = `starfield-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '')}.flight`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 5000);
}
async function copy(button, text) {
  const before = button.textContent;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = 'Copied';
  } catch {
    button.textContent = 'Select it by hand';
  }
  setTimeout(() => { button.textContent = before; }, 1600);
}
$('[data-copy-run]').addEventListener('click', ({ currentTarget }) => copy(currentTarget, status.share));
document.querySelectorAll('[data-copy]').forEach((button) => button.addEventListener('click', () => copy(button, button.previousElementSibling.textContent)));

new IntersectionObserver(([entry]) => {
  const now = entry.intersectionRatio > 0.3;
  if (visible && !now && live && !status.pilot) {
    // Scrolling away pauses the fight. The last tick has to be sent by hand because the clock stops too.
    worker.postMessage({ type: 'frame', events: JSON.stringify([['pause']]), dt: 0, cols: grid.cols, rows: grid.rows, budget: 0 });
    busy = true;
  }
  visible = now;
  if (!now) sound.hum(0);
}, { threshold: [0, 0.3, 0.6] }).observe(stage);

fit();
load().catch((problem) => {
  console.error(problem);
  boot();
});
if (!calm && !navigator.connection?.saveData) setTimeout(boot, 1200);
if (calm) say('Tap or press any key to play.', 0);
document.fonts.ready.then(() => painter.paint(grid));
sections({ Grid, Painter, readRun, main: () => grid, calm });
requestAnimationFrame(tick);
