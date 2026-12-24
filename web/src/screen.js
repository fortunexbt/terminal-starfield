// A terminal for the sequences the game sends, and a WebGL2 painter for its cells.
// Quarter-cell blocks are computed in the shader, so they stay sharp at any size. Letters come from an atlas.

const BLOCKS = ' ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█';
const LEVELS = [0, 95, 135, 175, 215, 255];
const PALETTE = new Uint32Array(256);
for (let n = 16; n < 232; n++) {
  const i = n - 16;
  PALETTE[n] = LEVELS[Math.floor(i / 36)] | LEVELS[Math.floor(i / 6) % 6] << 8 | LEVELS[i % 6] << 16;
}
for (let n = 232; n < 256; n++) PALETTE[n] = (8 + 10 * (n - 232)) * 0x010101;

export class Grid {
  constructor(cols, rows) {
    this.cols = cols;
    this.rows = rows;
    this.ink = new Uint8Array(cols * rows * 4);     // r, g, b, glyph
    this.paper = new Uint8Array(cols * rows * 4);   // r, g, b, frames since written
    this.glyphs = new Map([...BLOCKS].map((char, index) => [char, index]));
    this.names = [...BLOCKS];
    this.x = this.y = 0;
    this.i = 0xffffff;
    this.p = 0;
    this.top = 0;
    this.bottom = rows;
    this.written = 0;
    this.dirtyAtlas = true;
  }

  glyph(char) {
    let index = this.glyphs.get(char);
    if (index === undefined) {
      index = this.names.length;
      if (index > 255) return 0;
      this.glyphs.set(char, index);
      this.names.push(char);
      this.dirtyAtlas = true;
    }
    return index;
  }

  age() {
    const { paper } = this;
    for (let i = 3; i < paper.length; i += 4) if (paper[i] < 255) paper[i]++;
  }

  write(text) {
    this.written = 0;
    const { cols, rows, ink, paper } = this;
    let k = 0;
    while (k < text.length) {
      const code = text.charCodeAt(k);
      if (code === 27) {
        let end = k + 2;
        while (end < text.length && (text.charCodeAt(end) < 64)) end++;
        this.control(text.slice(k + 2, end), text[end]);
        k = end + 1;
        continue;
      }
      if (code === 10) {
        this.y++;
        k++;
        continue;
      }
      if (this.x < cols && this.y < rows) {
        const at = (this.y * cols + this.x) * 4;
        ink[at] = this.i;
        ink[at + 1] = this.i >> 8;
        ink[at + 2] = this.i >> 16;
        ink[at + 3] = this.glyph(text[k]);
        paper[at] = this.p;
        paper[at + 1] = this.p >> 8;
        paper[at + 2] = this.p >> 16;
        paper[at + 3] = 0;
        this.written++;
      }
      this.x++;
      k++;
    }
  }

  control(body, final) {
    if (body[0] === '?' || body[0] === '>') return;
    const n = body ? body.split(';').map(Number) : [];
    if (final === 'm') {
      for (let k = 0; k < Math.max(1, n.length); k++) {
        if (n[k] === 38 || n[k] === 48) {
          let color;
          const which = n[k];
          if (n[k + 1] === 2) {
            color = n[k + 2] | n[k + 3] << 8 | n[k + 4] << 16;
            k += 4;
          } else {
            color = PALETTE[n[k + 2]];
            k += 2;
          }
          if (which === 38) this.i = color; else this.p = color;
        } else {
          this.i = 0xffffff;
          this.p = 0;
        }
      }
    } else if (final === 'H') {
      this.y = (n[0] || 1) - 1;
      this.x = (n[1] || 1) - 1;
    } else if (final === 'C') {
      this.x += n[0] || 1;
    } else if (final === 'J') {
      this.ink.fill(0);
      for (let at = 0; at < this.paper.length; at += 4) {
        this.paper[at] = this.p;
        this.paper[at + 1] = this.p >> 8;
        this.paper[at + 2] = this.p >> 16;
      }
    } else if (final === 'r') {
      [this.top, this.bottom] = n.length ? [n[0] - 1, n[1]] : [0, this.rows];
      this.x = this.y = 0;
    } else if (final === 'S' || final === 'T') {
      const line = this.cols * 4;
      const [a, b] = [this.top * line, this.bottom * line];
      for (const plane of [this.ink, this.paper]) {
        if (final === 'S') plane.copyWithin(a, a + line, b); else plane.copyWithin(a + line, a, b - line);
      }
    } else if (final === 'P' || final === '@') {
      const a = this.y * this.cols * 4;
      const b = a + this.cols * 4;
      for (const plane of [this.ink, this.paper]) {
        if (final === 'P') plane.copyWithin(a, a + 4, b); else plane.copyWithin(a + 4, a, b - 4);
      }
    }
  }

  /** What the encoder needs to carry on from this screen: two by two colours per cell, and the letters. */
  snapshot() {
    const { cols, rows, ink, paper } = this;
    const image = new Uint8Array(cols * rows * 16);
    const letters = [];
    for (let y = 0; y < rows; y++) {
      for (let x = 0; x < cols; x++) {
        const at = (y * cols + x) * 4;
        const glyph = ink[at + 3];
        const mask = glyph < 16 ? glyph : 0;
        if (glyph > 15) letters.push([y * cols + x, this.names[glyph].charCodeAt(0), ink[at] | ink[at + 1] << 8 | ink[at + 2] << 16]);
        for (let q = 0; q < 4; q++) {
          const from = mask >> q & 1 ? ink : paper;
          const to = ((y * 2 + (q >> 1)) * cols * 2 + x * 2 + (q & 1)) * 4;
          image[to] = from[at];
          image[to + 1] = from[at + 1];
          image[to + 2] = from[at + 2];
        }
      }
    }
    return { image, letters };
  }
}

const VERTEX = `#version 300 es
void main() { gl_Position = vec4(vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4.0 - 1.0, 0, 1); }`;

const FRAGMENT = `#version 300 es
precision highp float;
precision highp usampler2D;
uniform usampler2D ink, paper;
uniform sampler2D atlas;
uniform vec2 size, grid;
uniform float sent;
out vec4 color;
void main() {
  vec2 at = vec2(gl_FragCoord.x, size.y - gl_FragCoord.y) / size * grid;
  ivec2 cell = ivec2(at);
  vec2 inside = at - vec2(cell);
  uvec4 a = texelFetch(ink, cell, 0), b = texelFetch(paper, cell, 0);
  float cover;
  if (a.a < 16u) {
    uint q = (inside.x >= 0.5 ? 1u : 0u) + (inside.y >= 0.5 ? 2u : 0u);
    cover = float(a.a >> q & 1u);
  } else {
    vec2 slot = vec2(a.a & 15u, a.a >> 4);
    cover = texture(atlas, (slot + inside) / 16.0).r;
  }
  vec3 shown = mix(vec3(b.rgb), vec3(a.rgb), cover) / 255.0;
  if (sent > 0.0) {
    float fresh = exp(-float(b.a) * 0.45);
    vec3 old = vec3(dot(shown, vec3(0.21, 0.70, 0.09))) * 0.16;
    shown = mix(shown, mix(old, shown * 1.15 + 0.03, fresh), sent);
  }
  color = vec4(shown, 1);
}`;

export class Painter {
  constructor(canvas) {
    this.canvas = canvas;
    this.sent = 0;
    this.atlasCanvas = document.createElement('canvas');
    this.setup();
    canvas.addEventListener('webglcontextlost', (event) => event.preventDefault());
    canvas.addEventListener('webglcontextrestored', () => this.setup());
  }

  setup() {
    const gl = this.gl = this.canvas.getContext('webgl2', { alpha: false, antialias: false, preserveDrawingBuffer: false, powerPreference: 'low-power' });
    if (!gl) return;
    const program = gl.createProgram();
    for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    gl.useProgram(program);
    gl.bindVertexArray(gl.createVertexArray());
    this.where = Object.fromEntries(['ink', 'paper', 'atlas', 'size', 'grid', 'sent'].map((name) => [name, gl.getUniformLocation(program, name)]));
    this.textures = [gl.createTexture(), gl.createTexture(), gl.createTexture()];
    this.textures.forEach((texture, unit) => {
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, texture);
      const filter = unit === 2 ? gl.LINEAR : gl.NEAREST;
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filter);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filter);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    });
    gl.uniform1i(this.where.ink, 0);
    gl.uniform1i(this.where.paper, 1);
    gl.uniform1i(this.where.atlas, 2);
    this.shape = '';
    this.atlasFor = '';
  }

  /** Letters are drawn at the size they will be seen, once per size. */
  letters(grid) {
    const { gl, canvas, atlasCanvas } = this;
    const w = Math.max(4, Math.round(canvas.width / grid.cols));
    const h = Math.max(8, Math.round(canvas.height / grid.rows));
    const key = `${w}x${h}x${grid.names.length}x${document.fonts?.status}`;
    if (key === this.atlasFor) return;
    this.atlasFor = key;
    grid.dirtyAtlas = false;
    atlasCanvas.width = w * 16;
    atlasCanvas.height = h * 16;
    const pen = atlasCanvas.getContext('2d', { willReadFrequently: true });
    pen.fillStyle = '#000';
    pen.fillRect(0, 0, atlasCanvas.width, atlasCanvas.height);
    pen.fillStyle = '#fff';
    pen.textBaseline = 'alphabetic';
    const size = Math.min(h * 0.80, w / 0.60);
    pen.font = `${size}px "B612 Mono", ui-monospace, Menlo, monospace`;
    grid.names.forEach((char, index) => {
      if (index < 16) return;
      const x = (index & 15) * w;
      const y = (index >> 4) * h;
      pen.save();
      pen.beginPath();
      pen.rect(x, y, w, h);
      pen.clip();
      const wide = pen.measureText(char).width;
      pen.fillText(char, x + (w - wide) / 2, y + h * 0.5 + size * 0.36);
      pen.restore();
    });
    gl.activeTexture(gl.TEXTURE2);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, atlasCanvas);
  }

  paint(grid) {
    const { gl, canvas } = this;
    if (!gl || gl.isContextLost() || !canvas.width) return;
    this.letters(grid);
    const shape = `${grid.cols}x${grid.rows}`;
    [grid.ink, grid.paper].forEach((plane, unit) => {
      gl.activeTexture(gl.TEXTURE0 + unit);
      if (this.shape !== shape) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8UI, grid.cols, grid.rows, 0, gl.RGBA_INTEGER, gl.UNSIGNED_BYTE, plane);
      else gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, grid.cols, grid.rows, gl.RGBA_INTEGER, gl.UNSIGNED_BYTE, plane);
    });
    this.shape = shape;
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.uniform2f(this.where.size, canvas.width, canvas.height);
    gl.uniform2f(this.where.grid, grid.cols, grid.rows);
    gl.uniform1f(this.where.sent, this.sent);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}

/** Read a recorded run: gzip around a JSON header line and length-prefixed frames of terminal text. */
export async function* readRun(url, signal) {
  const response = await fetch(url, { signal });
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  let body = response.body;
  // Some hosts unpack .gz themselves. The first two bytes say whether that happened.
  const [peek, rest] = body.tee();
  const first = await peek.getReader().read();
  body = first.value[0] === 0x1f && first.value[1] === 0x8b ? rest.pipeThrough(new DecompressionStream('gzip')) : rest;
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = new Uint8Array(0);
  let header = null;
  for (;;) {
    const { done, value } = await reader.read();
    if (value) {
      const joined = new Uint8Array(buffer.length + value.length);
      joined.set(buffer);
      joined.set(value, buffer.length);
      buffer = joined;
    }
    let at = 0;
    if (!header) {
      const line = buffer.indexOf(10);
      if (line >= 0) {
        header = JSON.parse(decoder.decode(buffer.subarray(0, line)));
        at = line + 1;
        yield header;
      }
    }
    while (header && at + 4 <= buffer.length) {
      const size = buffer[at] | buffer[at + 1] << 8 | buffer[at + 2] << 16 | buffer[at + 3] << 24;
      if (at + 4 + size > buffer.length) break;
      yield decoder.decode(buffer.subarray(at + 4, at + 4 + size));
      at += 4 + size;
    }
    buffer = buffer.slice(at);
    if (done) return;
  }
}
