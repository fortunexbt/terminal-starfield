// The unmodified terminal_starfield package on Pyodide, off the main thread.
import bridge from './bridge.py?raw';
import { files, version } from './pyodide.json';

// pyodide.js puts these files on our own address when the page is built.
const PYODIDE = `${self.location.origin}/pyodide/${version}/`;
const LOG_DIR = '/home/pyodide/.local/share/terminal-starfield';
const sources = import.meta.glob(['../../terminal_starfield/*.py', '!../../terminal_starfield/{cli,terminal,link,__main__}.py'], { query: '?raw', import: 'default', eager: true });

let pyodide;
let cockpit;
let stamp = 0;
const post = (message) => self.postMessage(message);

async function prefetch() {
  // Fill the HTTP cache with a byte count. loadPyodide then reads the same URLs from it.
  const total = Object.values(files).reduce((sum, { bytes }) => sum + bytes, 0);
  let received = 0;
  await Promise.all(Object.keys(files).map(async (name) => {
    const response = await fetch(PYODIDE + name);
    if (!response.ok) throw new Error(`${name}: HTTP ${response.status}`);
    const reader = response.body.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      received += value.byteLength;
      post({ type: 'progress', share: Math.min(0.9, received / total * 0.9) });
    }
  }));
}

const syncLog = (populate) => new Promise((resolve) => pyodide.FS.syncfs(populate, (error) => {
  if (error) post({ type: 'notice', text: 'This browser is not keeping the flight log.' });
  resolve();
}));

async function boot() {
  await prefetch();
  const { loadPyodide } = await import(/* @vite-ignore */ PYODIDE + 'pyodide.mjs');
  pyodide = await loadPyodide({ indexURL: PYODIDE, env: { HOME: '/home/pyodide' } });
  pyodide.FS.mkdirTree(LOG_DIR);
  pyodide.FS.mount(pyodide.FS.filesystems.IDBFS, {}, LOG_DIR);
  await syncLog(true);
  pyodide.FS.mkdirTree('/game/terminal_starfield');
  for (const [path, source] of Object.entries(sources)) pyodide.FS.writeFile('/game/terminal_starfield/' + path.split('/').pop(), source);
  pyodide.FS.writeFile('/game/bridge.py', bridge);
  pyodide.runPython("import sys; sys.path.insert(0, '/game')");
  cockpit = pyodide.pyimport('bridge').Cockpit();
  stamp = cockpit.log_stamp();
  post({ type: 'progress', share: 0.96 });
  post({ type: 'booted' });
}

const actions = {
  boot,
  attach({ run, target }) {
    const began = performance.now();
    const signature = cockpit.attach(run, target, 14);
    post({ type: 'attached', target, signature, took: performance.now() - began });
  },
  adopt({ cols, rows, image, letters }) {
    const bytes = pyodide.toPy(image);
    cockpit.adopt(cols, rows, bytes, letters);
    bytes.destroy();
  },
  frame({ events, dt, cols, rows, budget }) {
    const began = performance.now();
    const text = cockpit.frame(events, dt, cols, rows, budget);
    const status = cockpit.status();
    post({ type: 'frame', text, status, cols, rows, took: performance.now() - began });
    const now = cockpit.log_stamp();
    if (now !== stamp) {
      stamp = now;
      syncLog(false);
    }
  },
};

self.onmessage = async ({ data }) => {
  try {
    await actions[data.type](data);
  } catch (error) {
    post({ type: 'error', message: String((error && error.message) || error) });
  }
};
