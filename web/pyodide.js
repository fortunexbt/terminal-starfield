// Puts the pinned Pyodide files in public/pyodide, so visitors load them from this site and not a CDN.
// A file that does not match its SHA-256 in src/pyodide.json stops the build.
import { createHash } from 'node:crypto';
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises';

const { version, files } = JSON.parse(await readFile(new URL('src/pyodide.json', import.meta.url), 'utf8'));
const all = new URL('public/pyodide/', import.meta.url);
const folder = new URL(`${version}/`, all);
const matches = (name, bytes) => createHash('sha256').update(bytes).digest('hex') === files[name].sha256;

const kept = {};
for (const name of Object.keys(files)) kept[name] = await readFile(new URL(name, folder)).catch(() => null);
await rm(all, { recursive: true, force: true });
await mkdir(folder, { recursive: true });
for (const name of Object.keys(files)) {
  let bytes = kept[name];
  if (!bytes || !matches(name, bytes)) {
    const response = await fetch(`https://cdn.jsdelivr.net/pyodide/v${version}/full/${name}`);
    if (!response.ok) throw new Error(`Pyodide ${version} ${name}: HTTP ${response.status}`);
    bytes = Buffer.from(await response.arrayBuffer());
    if (!matches(name, bytes)) throw new Error(`Pyodide ${version} ${name}: SHA-256 does not match src/pyodide.json`);
  }
  await writeFile(new URL(name, folder), bytes);
}
console.log(`Pyodide ${version}: ${Object.keys(files).length} files match their SHA-256`);
