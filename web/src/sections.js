// Everything below the game: the magnifier, how hard it is and the crews.
import balance from './data/balance.json';

const $ = (selector) => document.querySelector(selector);
const SVG = 'http://www.w3.org/2000/svg';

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
    const left = Math.floor(Math.max(0, Math.min(grid.cols - across, cx - across / 2)));
    const top = Math.floor(Math.max(0, Math.min(grid.rows - down, cy - down / 2)));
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
    strong.textContent = `ESC[${code}48;2;${grid.paper[i]};${grid.paper[i + 1]};${grid.paper[i + 2]}m${glyph === ' ' ? ' and a space' : glyph}`;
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
  const width = matchMedia('(min-width: 760px)').matches ? 640 : 400;
  const height = 330;
  const groups = Object.entries(balance.show).map(([label, key]) => [label, balance.groups[key]]);
  const colors = ['#ff943f', '#9c6dfa', '#40dbba'];
  const stops = groups[0][1].reached.length;
  const x = (stop) => 44 + stop / (stops - 1) * (width - 186);
  const y = (part) => height - 44 - part * (height - 74);
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `Share of runs still flying at each stop. ${groups.map(([label, group]) => `${label}: ${Math.round(group.win_rate * 100)} percent finish.`).join(' ')}`);
  for (const part of [0, 0.5, 1]) {
    draw(svg, 'line', { x1: 44, x2: x(stops - 1), y1: y(part), y2: y(part), stroke: '#342d38' });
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
  cell(tools);
  crews(tools);
  odds();
}
