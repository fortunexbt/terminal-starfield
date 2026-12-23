// Everything below the game: the race, the measurements, the magnifier and the crews.
import codec from './data/codec.json';
import balance from './data/balance.json';

const $ = (selector) => document.querySelector(selector);
const SVG = 'http://www.w3.org/2000/svg';
const COLORS = { coded: '#ff943f', turn: '#9c6dfa', half: '#40dbba', braille: '#ff3f5f' };
const NAMES = { coded: 'This encoder', turn: 'Half blocks, a slice at a time', half: 'Half blocks, whole frames', braille: 'Braille, whole frames' };

function draw(parent, name, attributes, text) {
  const element = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  if (text !== undefined) element.textContent = text;
  parent.append(element);
  return element;
}

function whenSeen(element, start, stop = () => {}, margin = '200px') {
  new IntersectionObserver(([entry]) => (entry.isIntersecting ? start() : stop()), { rootMargin: margin }).observe(element);
}

function sizeCanvas(canvas) {
  const ratio = Math.min(devicePixelRatio || 1, 2);
  const width = Math.round(canvas.clientWidth * ratio);
  const height = Math.round(canvas.clientHeight * ratio);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
}

function race({ Grid, Painter, readRun, calm }) {
  const sides = ['coded', 'half'].map((name) => ({ name, canvas: $(`[data-race="${name}"]`), label: $(`[data-race-now="${name}"]`) }));
  let header = null;
  let frames = [];
  let at = 0;
  let timer = 0;
  let seen = false;
  let token = 0;
  async function load() {
    const mine = ++token;
    const speed = $('input[name="race"]:checked').value;
    header = null;
    frames = [];
    at = 0;
    for await (const part of readRun(`/run/race-${speed}.run.gz`)) {
      if (mine !== token) return;
      if (!header) {
        header = part;
        for (const side of sides) {
          side.grid = new Grid(part.cols, part.rows);
          side.painter ??= new Painter(side.canvas);
          side.label.textContent = `${part.psnr[side.name].toFixed(1)} dB`;
        }
      } else frames.push(part);
    }
    if (calm) while (at < header.frames - 1) step();
  }
  function step() {
    if (!header || frames.length < (at + 1) * 2) return;
    sides.forEach((side, index) => {
      if (at === 0) side.grid = new Grid(header.cols, header.rows);
      side.grid.write(frames[at * 2 + index]);
      sizeCanvas(side.canvas);
      side.painter.paint(side.grid);
    });
    at = (at + 1) % header.frames;
  }
  whenSeen($('.pair'), () => {
    if (!header && !token) load();
    seen = true;
    clearInterval(timer);
    if (!calm) timer = setInterval(() => seen && !document.hidden && step(), 1000 / 30);
  }, () => {
    seen = false;
    clearInterval(timer);
  });
  document.querySelectorAll('input[name="race"]').forEach((input) => input.addEventListener('change', load));
}

function proof() {
  const width = 640;
  const height = 380;
  const speeds = [...new Set(codec.rows.map((row) => row.speed))].filter(Boolean);
  const rows = codec.rows.filter((row) => row.speed);
  const low = Math.floor(Math.min(...rows.map((row) => row.psnr)) / 2) * 2;
  const high = Math.ceil(Math.max(...rows.map((row) => row.psnr)) / 2) * 2;
  const x = (speed) => 34 + (Math.log2(speed / speeds[0]) / Math.log2(speeds.at(-1) / speeds[0])) * (width - 60);
  const y = (psnr) => height - 40 - (psnr - low) / (high - low) * (height - 64);
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `Picture quality in decibels against line speed for four ways of drawing. ${speeds.map((speed) => `At ${speed} kilobytes a second: ${rows.filter((row) => row.speed === speed).map((row) => `${NAMES[row.encoder]} ${row.psnr}`).join(', ')}.`).join(' ')}`);
  for (let level = low; level <= high; level += 4) {
    draw(svg, 'line', { x1: 34, x2: width - 26, y1: y(level), y2: y(level), stroke: '#342d38' });
    draw(svg, 'text', { x: 0, y: y(level) + 4 }, level);
  }
  draw(svg, 'text', { x: 0, y: 12 }, 'dB, higher is closer to the true picture');
  for (const speed of speeds) draw(svg, 'text', { x: x(speed), y: height - 16, 'text-anchor': 'middle' }, speed === speeds.at(-1) ? `${speed} KB/s` : speed);
  for (const encoder of ['braille', 'half', 'turn', 'coded']) {
    const line = rows.filter((row) => row.encoder === encoder);
    draw(svg, 'path', { d: line.map((row, i) => `${i ? 'L' : 'M'}${x(row.speed).toFixed(1)} ${y(row.psnr).toFixed(1)}`).join(''), fill: 'none', stroke: COLORS[encoder], 'stroke-width': encoder === 'coded' ? 4 : 2, 'stroke-dasharray': encoder === 'braille' ? '3 4' : 'none' });
    for (const row of line) draw(svg, 'circle', { cx: x(row.speed), cy: y(row.psnr), r: encoder === 'coded' ? 5 : 3, fill: COLORS[encoder] });
  }
  ['coded', 'turn', 'half', 'braille'].forEach((encoder, index) => {
    draw(svg, 'line', { x1: 52, x2: 76, y1: 44 + index * 21, y2: 44 + index * 21, stroke: COLORS[encoder], 'stroke-width': encoder === 'coded' ? 4 : 2, 'stroke-dasharray': encoder === 'braille' ? '3 4' : 'none' });
    draw(svg, 'text', { x: 84, y: 48 + index * 21, class: 'key' }, NAMES[encoder]);
  });
  $('[data-chart]').append(svg);
  const pick = (speed, encoder) => rows.find((row) => row.speed === speed && row.encoder === encoder);
  const best = (speed) => Math.max(...['turn', 'half', 'braille'].map((encoder) => pick(speed, encoder).psnr));
  const gap = (speed) => (pick(speed, 'coded').psnr - best(speed)).toFixed(1);
  const sample = codec.seeds.split(',').length;
  $('[data-proof-intro]').textContent = `I flew ${sample} fights with the autopilot and sent each one down a simulated line to a separate terminal program. Thirty times a second I compared what that terminal showed with what the game was showing. At 32 KB/s this encoder is ${gap(32)} dB closer to the true picture than the best of the other three. At 128 KB/s it is ${gap(128)} dB closer. No frame went over its budget.`;
}

function cell({ Painter, main }) {
  const canvas = $('[data-cell-view]');
  const words = $('[data-cell-text]');
  const context = canvas.getContext('2d');
  let where = null;
  let timer = 0;
  const SPAN = 14;
  function show() {
    const grid = main();
    const [cx, cy] = where ?? [Math.floor(grid.cols / 2), Math.floor(grid.rows / 2)];
    const across = SPAN;
    const down = SPAN / 2;
    const left = Math.max(0, Math.min(grid.cols - across, cx - across / 2));
    const top = Math.max(0, Math.min(grid.rows - down, cy - down / 2));
    sizeCanvas(canvas);
    const w = canvas.width / across;
    const h = canvas.height / down;
    const color = (plane, i) => `rgb(${plane[i]},${plane[i + 1]},${plane[i + 2]})`;
    for (let y = 0; y < down; y++) {
      for (let x = 0; x < across; x++) {
        const i = ((top + y) * grid.cols + left + x) * 4;
        const glyph = grid.ink[i + 3];
        context.fillStyle = color(grid.paper, i);
        context.fillRect(x * w, y * h, w - 1, h - 1);
        context.fillStyle = color(grid.ink, i);
        if (glyph < 16) {
          for (let q = 0; q < 4; q++) if (glyph >> q & 1) context.fillRect(x * w + (q & 1) * w / 2, y * h + (q >> 1) * h / 2, w / 2 - (q & 1), h / 2 - (q >> 1));
        } else {
          context.font = `${h * 0.72}px "B612 Mono"`;
          context.fillText(grid.names[glyph], x * w + w * 0.05, y * h + h * 0.74);
        }
      }
    }
    const mx = Math.min(across - 1, show.x ?? across / 2);
    const my = Math.min(down - 1, show.y ?? 3);
    context.strokeStyle = '#eee5d6';
    context.lineWidth = Math.max(2, w / 14);
    context.strokeRect(mx * w, my * h, w, h);
    const i = ((top + my) * grid.cols + left + mx) * 4;
    const glyph = grid.names[grid.ink[i + 3]];
    const code = glyph === ' ' ? '' : `38;2;${grid.ink[i]};${grid.ink[i + 1]};${grid.ink[i + 2]};`;
    words.innerHTML = '';
    const strong = document.createElement('b');
    strong.textContent = `ESC[${code}48;2;${grid.paper[i]};${grid.paper[i + 1]};${grid.paper[i + 2]}m${glyph === ' ' ? 'a space' : glyph}`;
    words.append(`Column ${left + mx + 1}, row ${top + my + 1}, written out in full: `, strong, '. Point at another cell.');
  }
  canvas.addEventListener('pointermove', (event) => {
    const box = canvas.getBoundingClientRect();
    show.x = Math.floor((event.clientX - box.left) / box.width * SPAN);
    show.y = Math.floor((event.clientY - box.top) / box.height * (SPAN / 2));
    show();
  });
  whenSeen(canvas, () => {
    // Magnify the ship if it can be found: the brightest cell in the lower middle of the picture.
    const grid = main();
    let best = -1;
    for (let y = Math.floor(grid.rows * 0.35); y < grid.rows * 0.75; y++) {
      for (let x = Math.floor(grid.cols * 0.2); x < grid.cols * 0.8; x++) {
        const i = (y * grid.cols + x) * 4;
        const glyph = grid.ink[i + 3];
        const contrast = glyph && glyph < 16 ? Math.abs(grid.ink[i] - grid.paper[i]) + Math.abs(grid.ink[i + 2] - grid.paper[i + 2]) : 0;
        if (contrast > best) {
          best = contrast;
          where = [x, y];
        }
      }
    }
    show();
    clearInterval(timer);
    timer = setInterval(show, 500);
  }, () => clearInterval(timer), '0px');
  void Painter;
}

function crews({ Grid, Painter, readRun }) {
  document.querySelectorAll('[data-still]').forEach((canvas) => whenSeen(canvas, async () => {
    if (canvas.dataset.done) return;
    canvas.dataset.done = '1';
    const tall = canvas.clientHeight / canvas.clientWidth > 0.8;
    let grid;
    for await (const part of readRun(`/run/still-${canvas.dataset.still}${tall ? '-tall' : ''}.run.gz`)) {
      if (!grid) grid = new Grid(part.cols, part.rows);
      else grid.write(part);
    }
    sizeCanvas(canvas);
    const painter = new Painter(canvas);
    painter.paint(grid);
    addEventListener('resize', () => {
      sizeCanvas(canvas);
      painter.paint(grid);
    });
  }));
}

function odds() {
  const width = 640;
  const height = 330;
  const groups = Object.entries(balance.show).map(([label, key]) => [label, balance.groups[key]]);
  const colors = ['#ff943f', '#9c6dfa', '#40dbba'];
  const stops = groups[0][1].reached.length;
  const x = (stop) => 34 + stop / (stops - 1) * (width - 150);
  const y = (part) => height - 44 - part * (height - 74);
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `Share of runs still flying at each stop. ${groups.map(([label, group]) => `${label}: ${Math.round(group.win_rate * 100)} percent finish.`).join(' ')}`);
  for (const part of [0, 0.5, 1]) {
    draw(svg, 'line', { x1: 34, x2: x(stops - 1), y1: y(part), y2: y(part), stroke: '#342d38' });
    draw(svg, 'text', { x: 0, y: y(part) + 4 }, `${part * 100}%`);
  }
  for (const [stop, name] of [[4, 'flagship 1'], [9, 'flagship 2'], [14, 'flagship 3']]) draw(svg, 'text', { x: x(stop), y: height - 20, 'text-anchor': 'middle' }, name);
  const taken = [];
  groups.forEach(([label, group], index) => {
    draw(svg, 'path', { d: group.reached.map((part, stop) => `${stop ? 'L' : 'M'}${x(stop).toFixed(1)} ${y(part).toFixed(1)}`).join(''), fill: 'none', stroke: colors[index], 'stroke-width': 3 });
    let place = y(group.reached.at(-1)) + 4;
    while (taken.some((other) => Math.abs(other - place) < 32)) place += 4;
    taken.push(place);
    draw(svg, 'text', { x: x(stops - 1) + 10, y: place, class: 'key' }, `${Math.round(group.win_rate * 100)}%`);
    draw(svg, 'text', { x: x(stops - 1) + 10, y: place + 15 }, label);
  });
  $('[data-odds]').append(svg);
  $('[data-odds-intro]').textContent = balance.words;
}

export function sections(tools) {
  race(tools);
  proof();
  cell(tools);
  crews(tools);
  odds();
}
