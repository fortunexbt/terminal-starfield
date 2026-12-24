// Drives the built page the way a visitor would: watch the recording, let Python take over, fly, scroll.
//   npm run build && npm test            with `npm run preview` running
import { mkdirSync } from 'node:fs';
import * as engines from 'playwright';

const URL = process.env.PAGE ?? 'http://localhost:4232/';
const OUT = new globalThis.URL('../shots/', import.meta.url).pathname;
const SIZES = { desktop: { viewport: { width: 1440, height: 900 } }, phone: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, hasTouch: true } };
const only = process.argv.slice(2);
let failed = false;
mkdirSync(OUT, { recursive: true });

function check(name, ok, detail) {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}: ${JSON.stringify(detail)}`);
  if (!ok) failed = true;
}

async function drive(engine, size) {
  const browser = await engines[engine].launch();
  const page = await (await browser.newContext(SIZES[size])).newPage();
  const errors = [];
  const strangers = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => message.type() === 'error' && errors.push(message.text()));
  page.context().on('request', (request) => new globalThis.URL(request.url()).origin !== new globalThis.URL(URL).origin && strangers.push(request.url()));
  const name = `${engine} ${size}`;
  const shot = (part, options) => page.screenshot({ path: `${OUT}${engine}-${size}-${part}.png`, ...options });
  const state = () => page.evaluate(() => ({ frame: starfield.at, live: starfield.live, error: starfield.status.error, bytes: starfield.status.bytes, pilot: starfield.status.pilot, phase: starfield.status.phase }));

  await page.goto(URL, { waitUntil: 'load' });
  await page.waitForFunction(() => starfield.at > 20, null, { timeout: 30000 });
  await shot('first');
  check(`${name} plays at once`, !(await state()).live, await state());
  check(`${name} fits the width`, await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), size);

  await page.waitForFunction(() => starfield.live && starfield.status.error >= 0, null, { timeout: 120000 });
  const joined = await state();
  // A recording that no longer matches the rules shows up here: the live picture would start out all wrong.
  check(`${name} hands over without a jump`, joined.error < 0.12 && joined.pilot, joined);

  if (size === 'phone') {
    const box = await page.locator('.screen').boundingBox();
    await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2);
  } else await page.keyboard.press('Enter');
  await page.waitForFunction(() => starfield.status.pilot === false, null, { timeout: 30000 });
  if (size === 'phone') await page.locator('.pad button').first().tap();
  else {
    await page.keyboard.down('d');
    await page.keyboard.down(' ');
    await page.waitForTimeout(600);
    await page.keyboard.up('d');
    await page.keyboard.press('2');
  }
  await page.waitForTimeout(900);
  await shot('flying');
  check(`${name} is yours to fly`, (await state()).bytes <= 128000 / 30, await state());
  const work = await page.evaluate(() => {
    const at = (list, share) => Math.round([...list].sort((a, b) => a - b)[Math.floor(list.length * share)] * 10) / 10;
    return { mainMedian: at(starfield.main, 0.5), main95th: at(starfield.main, 0.95), workerMedian: at(starfield.worker, 0.5) };
  });
  console.log(`     ${name} milliseconds a frame: ${JSON.stringify(work)}`);

  const height = await page.evaluate(() => document.documentElement.scrollHeight);
  for (let y = 0; y < height; y += 500) {
    await page.evaluate((top) => scrollTo(0, top), y);
    await page.waitForTimeout(150);
  }
  await page.waitForTimeout(600);
  await shot('page', { fullPage: true });
  check(`${name} asks no other site for anything`, strangers.length === 0, strangers);
  check(`${name} has a quiet console`, errors.length === 0, errors);
  await browser.close();
}

for (const engine of ['chromium', 'webkit']) {
  for (const size of Object.keys(SIZES)) {
    if (!only.length || only.includes(engine) || only.includes(size)) {
      await drive(engine, size).catch((error) => check(`${engine} ${size}`, false, error.message.slice(0, 600)));
    }
  }
}
process.exit(failed ? 1 : 0);
