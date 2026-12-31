// End-to-end check of the web app in a real browser.
//   node tests/web.mjs [photo ...]      needs Playwright with Chromium
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const BROWSER = process.env.BROWSER ?? 'chromium'; // or firefox, webkit (the engine of Safari)
const { [BROWSER]: kind } = createRequire(process.env.PLAYWRIGHT_FROM ?? '/')('playwright');
const WEB = fileURLToPath(new URL('../web/', import.meta.url));
const SHOT = process.env.SHOT;
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.wasm': 'application/wasm', '.jpg': 'image/jpeg', '.png': 'image/png', '.svg': 'image/svg+xml', '.webmanifest': 'application/manifest+json', '.woff2': 'font/woff2', '.txt': 'text/plain; charset=utf-8' };

async function serve() {
  const asked = [], line = { cut: false };
  const server = createServer(async (q, r) => {
    // browsers re-check the service worker file on their own; it carries no data
    if (q.url !== '/sw.js') asked.push(`${q.method} ${q.url}`);
    if (line.cut) return q.socket.destroy();
    const p = normalize(decodeURIComponent(q.url.split('?')[0]));
    const f = join(WEB, p.endsWith('/') ? `${p}index.html` : p);
    try {
      const body = await readFile(f);
      r.writeHead(200, { 'content-type': TYPES[extname(f)] ?? 'application/octet-stream', 'content-length': body.length }).end(body);
    } catch {
      r.writeHead(404).end();
    }
  }).listen(0);
  await new Promise((ok) => server.once('listening', ok));
  return { asked, line, server, url: `http://localhost:${server.address().port}/` };
}
const photos = process.argv.slice(2);
if (!photos.length) photos.push(join(WEB, 'demo/hero-b.jpg'), join(WEB, 'demo/a-b.jpg'), join(WEB, 'demo/b-b.jpg'));

const browser = await kind.launch();
const done = [];
let turn = Promise.resolve();
// Firefox keeps the pages of a test in one process, so there they take turns
const visit = (...a) => (BROWSER === 'chromium' ? open(...a) : (turn = turn.then(() => open(...a))));
async function open(name, options, run) {
  const start = Date.now();
  const { at, ...rest } = options;
  const context = await browser.newContext({ locale: 'ko-KR', acceptDownloads: true, ...rest });
  const page = await context.newPage();
  const { asked, line, server, url } = await serve();
  const problems = [];
  // the first is caused by this test reading pixels, the second by demo pictures while offline
  page.on('console', (m) => ['error', 'warning'].includes(m.type()) && !/willReadFrequently|ERR_FAILED|ERR_INTERNET|example\.com/.test(m.text()) && problems.push(m.text()));
  page.on('pageerror', (e) => problems.push(e.message));
  if (process.env.ONLY && !name.includes(process.env.ONLY)) return server.close(), context.close();
  try {
    await page.goto(at ?? url);
    await run(page, context, asked, line);
    assert.deepEqual(problems, [], 'browser console');
    done.push(`ok   ${name}  ${((Date.now() - start) / 1000).toFixed(0)}s`);
  } catch (e) {
    done.push(`FAIL ${name}  ${((Date.now() - start) / 1000).toFixed(0)}s\n     ${e.message.split('\n').slice(0, 12).join('\n     ')}\n     ${problems.join(' | ')}`);
    process.exitCode = 1;
    if (SHOT) await page.screenshot({ path: `${SHOT}/fail-${name.replace(/\W+/g, '-')}.png` });
  } finally {
    await context.close();
    server.close();
  }
}
const shot = (page, n) => SHOT && page.screenshot({ path: `${SHOT}/${n}.png` });
const developed = (page) => page.waitForFunction(() => !document.getElementById('frame').classList.contains('off') && document.getElementById('busy').hidden, null, { timeout: 60000 });
const still = (page) => page.waitForTimeout(700);
const look = (page, id = 'after') => page.evaluate((id) => {
  const c = document.getElementById(id), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
  let s = 0, k = 0, chroma = 0;
  for (let i = 0; i < d.length; i += 397 * 4) (s += d[i] + d[i + 1] + d[i + 2]), (chroma += Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2])), k++;
  return { w: c.width, h: c.height, mean: s / k / 3, chroma: chroma / k };
}, id);
const change = async (page, act, id) => {
  const a = await look(page, id);
  await act();
  await page.waitForTimeout(150);
  for (let i = 0; i < 80; i++) {
    const b = await look(page, id);
    if (JSON.stringify(a) !== JSON.stringify(b)) return still(page).then(() => look(page, id)).then((b) => [a, b]);
    await page.waitForTimeout(100);
  }
  throw new Error('picture did not change');
};
const slide = (page, id, v) => page.locator(`#s-${id}`).evaluate((e, v) => ((e.value = v), e.dispatchEvent(new Event('input')), e.dispatchEvent(new Event('change'))), v);
const save = async (page) => {
  await page.waitForFunction(() => !document.getElementById('down').disabled, null, { timeout: 90000 });
  const [d] = await Promise.all([page.waitForEvent('download'), page.click('#down')]);
  return [d.suggestedFilename(), await readFile(await d.path())];
};

const desk = { viewport: { width: 1280, height: 800 } };
const phone = { viewport: { width: 390, height: 844 }, hasTouch: true, ...(BROWSER !== 'firefox' && { isMobile: true }), deviceScaleFactor: 2 };

const editing = (tag) => async (page) => {
  await shot(page, `${tag}-start`);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'no sideways scroll');
  await page.setInputFiles('#file', photos[0]);
  await developed(page);
  await page.waitForTimeout(1600);
  await shot(page, `${tag}-look`);
  const [a, b] = await change(page, () => page.locator('#looks button').nth(15).click());
  assert.ok(b.chroma < 2 && a.chroma > 4, 'silver look removes colour');
  await change(page, () => page.click('#undo'));
  await page.click('#t-light');
  const own = await page.locator('#s-exposure').inputValue(); // what the automatic developing chose
  const [c, d] = await change(page, () => slide(page, 'exposure', 1));
  assert.ok(d.mean > c.mean + 8, 'exposure brightens');
  await change(page, () => page.click('#undo'));
  assert.equal(await page.locator('#s-exposure').inputValue(), own);
  await change(page, () => page.click('#redo'));
  await page.click('#undo');
  await still(page);
  await page.click('#compare');
  assert.equal(await page.locator('#cut').isVisible(), true);
  await shot(page, `${tag}-compare`);
  await page.click('#compare');
  await page.click('#t-frame');
  await still(page);
  await page.getByText('1:1', { exact: true }).click();
  await still(page);
  await shot(page, `${tag}-crop`);
  const h = await page.locator('#crop [data-h=se]').boundingBox();
  await page.mouse.move(h.x + 20, h.y + 20);
  await page.mouse.down();
  await page.mouse.move(h.x - 40, h.y - 40, { steps: 4 });
  await page.mouse.up();
  await slide(page, 'angle', 3);
  await still(page);
  await page.click('#t-look');
  await page.waitForFunction(() => Math.abs(document.getElementById('after').width - document.getElementById('after').height) <= 2, null, { timeout: 10000 }).catch(() => {});
  const e = await look(page);
  assert.ok(Math.abs(e.w - e.h) <= 2, `square crop is ${e.w}x${e.h}`);
  await page.click('#t-frame');
  await page.getByText('오른쪽 회전').click();
  await page.waitForTimeout(400);
  await developed(page);
  const f = await look(page), o = await look(page, 'before');
  assert.deepEqual([f.w, f.h], [o.w, o.h]);
  await page.getByText('초기화', { exact: true }).click();
  await still(page);
  await page.click('#t-look');
  await still(page);
  await page.click('#zoom');
  await page.waitForFunction(() => document.getElementById('busy').hidden, null, { timeout: 60000 });
  await page.click('#zoom');
  await still(page);
  await page.click('#keep');
  await still(page);
  await shot(page, `${tag}-save`);
  const [name, bytes] = await save(page);
  assert.match(name, /^photo-gosu-[a-z0-9]+\.jpg$/);
  assert.equal(bytes.includes(Buffer.from('Exif')), false, 'no metadata');
  assert.ok(bytes.length > 20000);
  await page.locator('#format span').nth(2).click();
  const [, png] = await save(page);
  assert.equal(png[24], 16, '16-bit PNG');
};

await Promise.all([
  visit('desktop editing', desk, editing('desk')),
  visit('phone editing', phone, editing('phone')),
]);
await Promise.all([
  visit('several photos and ZIP', desk, async (page) => {
    await page.setInputFiles('#file', photos);
    await developed(page);
    await page.waitForTimeout(800);
    await page.locator('#looks button').nth(3).click();
    await page.getByText('모든 사진에 적용').click();
    await page.locator('#film div').nth(1).locator('button').first().click();
    await page.waitForTimeout(300);
    await developed(page);
    assert.equal(await page.locator('#looks button').nth(3).getAttribute('aria-pressed'), 'true');
    await page.click('#keep');
    await page.locator('#scope span').nth(1).click();
    await page.locator('#size span').nth(2).click();
    const [name, zip] = await save(page);
    assert.match(name, /\.zip$/);
    assert.equal(zip.readUInt16LE(zip.length - 12), photos.length, 'entries');
    if (SHOT) await import('node:fs/promises').then((f) => f.writeFile(`${SHOT}/batch.zip`, zip));
    await page.locator('#save button[value=close]').click();
    await page.click('#leave');
    assert.equal(await page.locator('#start').isVisible(), true);
    await page.click('.lang');
    assert.equal(await page.locator('h1').textContent(), 'Pick a photo. Done.');
  }),
  visit('broken files are explained', desk, async (page) => {
    await page.setInputFiles('#file', { name: 'x.jpg', mimeType: 'image/jpeg', buffer: Buffer.concat([Buffer.from([0xff, 0xd8, 0xff]), Buffer.alloc(4000, 7)]) });
    await page.waitForFunction(() => document.getElementById('say').textContent.length > 5);
    await page.setInputFiles('#file', { name: 'x.avif', mimeType: 'image/avif', buffer: Buffer.alloc(4000, 7) });
    await page.waitForFunction(() => document.getElementById('say').textContent.includes('형식'));
    await page.setInputFiles('#file', photos[0]);
    await developed(page);
  }),
  visit('works offline and sends nothing', desk, async (page, context, asked, line) => {
    await page.waitForFunction(() => navigator.serviceWorker.controller, null, { timeout: 30000 });
    line.cut = true; // the server is gone; this holds in every browser, unlike the offline switch
    const from = asked.length;
    await page.reload();
    const empty = await page.evaluate(() => Promise.all([...document.images].map(async (i) => ((i.loading = 'eager'), await i.decode().catch(() => {}), i.naturalWidth ? '' : i.src))));
    assert.deepEqual(empty.filter(Boolean), [], 'the start screen is whole');
    await page.setInputFiles('#file', photos[0]);
    await developed(page);
    await page.click('#keep');
    await save(page);
    assert.deepEqual(asked.slice(from), [], 'no request reached the server');
  }),
  visit('one-file version', { ...desk, at: new URL('../web/photo-gosu.html', import.meta.url).href }, async (page) => {
    const out = [];
    page.on('request', (r) => /^https?:/.test(r.url()) && out.push(r.url()));
    await page.click('.sample');
    await developed(page);
    await page.waitForTimeout(1500);
    await shot(page, 'single');
    await page.click('#keep');
    const [, bytes] = await save(page);
    assert.ok(bytes.length > 20000);
    await page.evaluate(() => fetch('https://example.com').then(() => { throw new Error('connected'); }, () => {}));
    assert.deepEqual(out, []);
  }),
  visit('lens', desk, async (page, context, asked) => {
    await page.setInputFiles('#file', photos[0]);
    await developed(page);
    await page.click('#t-lens');
    const from = asked.length;
    await change(page, () => page.getByText('다운로드 (24MB)').click());
    await page.waitForFunction(() => !document.querySelector('.pack'), null, { timeout: 60000 });
    assert.deepEqual(asked.slice(from), ['GET /core/depth.gsu']);
    await page.locator('#frame').click({ position: { x: 200, y: 150 } });
    await page.waitForTimeout(2500);
    await shot(page, 'desk-lens');
  }),
]);
await browser.close();
console.log(done.join('\n'));
