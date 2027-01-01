// End-to-end check of the app the way GitHub Pages serves it: in a sub folder, without headers of its own.
//   node tests/app.mjs      needs Playwright; BROWSER=firefox or webkit for the others, ONLY=part of a name for one check
//   LIVE=https://address/ node tests/app.mjs      the same checks on a published address
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { load } from '../cli/node.mjs';

const BROWSER = process.env.BROWSER ?? 'chromium', ROOT = fileURLToPath(new URL('..', import.meta.url)), SITE = join(ROOT, 'site'), SUB = '/photo-gosu/';
const { [BROWSER]: kind } = createRequire(process.env.PLAYWRIGHT_FROM ?? '/')('playwright');
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.wasm': 'application/wasm', '.webp': 'image/webp', '.jpg': 'image/jpeg', '.png': 'image/png', '.svg': 'image/svg+xml', '.webmanifest': 'application/manifest+json', '.woff2': 'font/woff2', '.txt': 'text/plain; charset=utf-8' };
const LIVE = process.env.LIVE;
if (!LIVE) execFileSync('node', [join(ROOT, 'tools/site.mjs')], { stdio: 'inherit' });

const PHOTO = readFileSync(join(ROOT, 'app/demo/try.jpg')), OTHER = readFileSync(join(ROOT, 'web/demo/c-b.jpg'));
const engine = await load();
engine.open(OTHER, 6);
const LYING = Buffer.from(engine.render({}, { format: 'jpeg', quality: 92 }).data);
const jpg = (name, buffer) => ({ name, mimeType: 'image/jpeg', buffer });

async function serve() {
  const line = { cut: false, asked: [] };
  const server = createServer(async (q, r) => {
    if (line.cut) return q.socket.destroy();
    line.asked.push(q.method + ' ' + q.url);
    const p = normalize(decodeURIComponent(q.url.split('?')[0]));
    if (!p.startsWith(SUB)) return r.writeHead(404).end();
    const f = join(SITE, p.slice(SUB.length) || 'index.html');
    try {
      const body = await readFile(f);
      r.writeHead(200, { 'content-type': TYPES[extname(f)] ?? 'application/octet-stream', 'content-length': body.length }).end(body);
    } catch {
      r.writeHead(404).end();
    }
  }).listen(0);
  await new Promise((ok) => server.once('listening', ok));
  return { line, server, url: `http://localhost:${server.address().port}${SUB}` };
}

const browser = await kind.launch(), done = [];
// three at a time; one at a time outside Chromium, where the pages of a test share a process
const lanes = Array(BROWSER === 'chromium' ? 3 : 1).fill(Promise.resolve());
let next = 0;
const visit = (...a) => { const k = next++ % lanes.length; lanes[k] = lanes[k].then(() => open(...a)); };
async function open(name, options, run) {
  if (process.env.ONLY && !name.includes(process.env.ONLY)) return;
  const start = Date.now(), { line, server, url } = LIVE ? { line: { cut: false, asked: [] }, url: LIVE } : await serve();
  const context = await browser.newContext({ viewport: { width: 390, height: 800 }, locale: 'ko-KR', acceptDownloads: true, ...options });
  const page = await context.newPage(), problems = [];
  page.setDefaultTimeout(60000);
  page.on('console', (m) => m.type() === 'error' && !line.cut && problems.push(m.text()));
  // Safari's engine also reports as an error of the page that a file was out of reach, though the page expects that
  page.on('pageerror', (e) => !(line.cut && /Load failed|\.webp/.test(e.message)) && problems.push(e.message));
  if (LIVE) page.on('request', (r) => /^http/.test(r.url()) && line.asked.push(`${r.method()} ${r.url()}`));
  page.on('request', (r) => /^(https?|wss?):/.test(r.url()) && !r.url().startsWith(url) && problems.push(`asked ${r.url()}`));
  try {
    await page.goto(url);
    await run(page, line);
    assert.deepEqual(problems, [], 'browser console');
    assert.deepEqual(line.asked.filter((a) => !a.startsWith('GET ')), [], 'the page only fetches, it never sends');
    done.push(`ok   ${name}  ${((Date.now() - start) / 1000).toFixed(0)}s`);
  } catch (e) {
    done.push(`FAIL ${name}  ${((Date.now() - start) / 1000).toFixed(0)}s\n     ${e.message.split('\n').slice(0, 12).join('\n     ')}\n     ${problems.join(' | ')}  ${e.stack.match(/app\.mjs:\d+(?=:\d+\)?\n\s+at async open)/)?.[0] ?? ''}`);
    process.exitCode = 1;
  }
  console.log(done.at(-1));
  await context.close();
  server?.close();
}
const ready = (p) => p.waitForFunction(() => !document.querySelector('#save').disabled && document.querySelectorAll('#strip canvas').length > 2);
const mean = (p) => p.evaluate(() => {
  const c = document.getElementById('now'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data, s = [0, 0, 0];
  for (let i = 0; i < d.length; i += 4) for (let k = 0; k < 3; k++) s[k] += d[i + k];
  return s.map((v) => v / (d.length / 4));
});
const near = (a, b, by = 1) => a.every((v, k) => Math.abs(v - b[k]) <= by);
const until = async (p, test, what) => {
  for (let i = 0, m; i < 80; i++, await p.waitForTimeout(250)) if (test((m = await mean(p)))) return m;
  assert.fail(what);
};
const tab = (p, name) => p.locator('#tabs button', { hasText: name }).click();
const save = async (p) => {
  await p.click('#save');
  await p.waitForFunction(() => !document.querySelector('#down').disabled);
  const [d] = await Promise.all([p.waitForEvent('download'), p.click('#down')]);
  const file = readFileSync(await d.path());
  await p.click('#shut');
  return [d.suggestedFilename(), file];
};

for (const [width, height] of [[390, 800], [844, 390], [1440, 900]]) visit(`front page ${width} x ${height}: a sharp photo with the headline in it`, { viewport: { width, height } }, async (p) => {
  await p.waitForFunction(() => document.querySelector('#table canvas.on') || document.querySelector('.still img')?.naturalWidth > 0);
  assert.ok(await p.isVisible('#pick'));
  // read back in the frame it was drawn in: neighbours differ where there is detail, and the headline has a colour of its own
  if (await p.locator('#table canvas').count()) await p.waitForFunction(() => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(() => {
    const cv = document.querySelector('#table canvas'), s = Object.assign(document.createElement('canvas'), { width: cv.width, height: cv.height >> 1 }), x = s.getContext('2d');
    x.drawImage(cv, 0, 0);
    const d = x.getImageData(0, 0, s.width, s.height).data;
    let rough = 0, ink = 0;
    for (let i = 4; i < d.length; i += 4) (rough += Math.abs(d[i] - d[i - 4]) > 3), (ink += Math.abs(d[i] - 255) + Math.abs(d[i + 1] - 241) + Math.abs(d[i + 2] - 194) < 9);
    ok(rough / (d.length / 4) > 0.01 && ink / (d.length / 4) > 0.03);
  }))), null, { timeout: 30000 });
  else if (BROWSER === 'chromium') assert.fail('no moving front page');
});
visit('front page with less motion', { reducedMotion: 'reduce' }, async (p) => {
  await p.waitForFunction(() => document.querySelector('.still img')?.naturalWidth > 0);
});
visit('privacy policy and terms', {}, async (p) => {
  for (const [name, title] of [['개인정보처리방침', /개인정보처리방침/], ['이용약관', /이용약관/]]) {
    await p.click(`#legal a:has-text("${name}")`);
    await p.waitForFunction((t) => document.querySelector('h1')?.textContent.trim() === t, name);
    assert.match(await p.title(), title);
    assert.match(await p.getAttribute('meta[http-equiv="Content-Security-Policy"]', 'content'), /default-src 'none'/);
    assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${name} fits the screen`);
    await p.click('header a');
    await p.waitForSelector('#legal a');
  }
});
visit('edit and save', {}, async (p) => {
  await p.click('#try');
  await ready(p);
  await p.waitForTimeout(2500);
  const undo = p.locator('#say button');
  if (await undo.isVisible()) await undo.click(), await p.waitForTimeout(1500);
  const auto = await mean(p);
  await tab(p, '밝기');
  await p.waitForFunction(() => document.querySelector('#strip.steps') && document.querySelectorAll('#strip button').length > 4);
  await p.locator('#strip button').nth(4).click();
  await until(p, (m) => m[1] > auto[1] + 5, 'brighter');
  await p.click('#undo');
  await until(p, (m) => near(m, auto), 'undone');
  await tab(p, '필터');
  await ready(p);
  await p.locator('#strip button').filter({ hasText: /^(추천)?\s*흑백$/ }).first().click();
  await until(p, (m) => Math.abs(m[0] - m[2]) < 6, 'black and white');
  await tab(p, '구도');
  await p.click('#subs button:has-text("비율")');
  await p.locator('#strip button', { hasText: '1:1' }).click();
  await p.locator('#strip button[aria-pressed=true]', { hasText: '1:1' }).waitFor();
  const [name, file] = await save(p), sof = file.indexOf(Buffer.from([0xff, 0xc0])), head = file.subarray(0, file.indexOf(Buffer.from([0xff, 0xda])));
  assert.match(name, /\.jpg$/);
  assert.ok(Math.abs(file.readUInt16BE(sof + 5) - file.readUInt16BE(sof + 7)) <= 2, 'square file');
  assert.ok(head.length < 4000 && !head.includes('Exif') && !head.includes('GPS') && !head.includes('http'), 'no camera data');
  await p.click('#home');
  await p.waitForSelector('#start', { state: 'visible' });
  assert.equal(await p.evaluate(() => document.querySelector('#now').width), 0, 'the photo is gone from memory');
});
visit('a lying photo is stood up and can be put back', {}, async (p) => {
  await p.setInputFiles('#file', jpg('a.jpg', LYING));
  await ready(p);
  await p.waitForFunction(() => /세웠|세우고/.test(document.querySelector('#say').textContent));
  const shape = () => p.evaluate(() => Math.sign(document.querySelector('#now').width - document.querySelector('#now').height)), stood = await shape();
  await p.locator('#say button').click();
  await p.waitForFunction((s) => Math.sign(document.querySelector('#now').width - document.querySelector('#now').height) === -s, stood);
});
visit('several photos, one of them broken', {}, async (p) => {
  await p.setInputFiles('#file', [jpg('a.jpg', PHOTO), jpg('b.jpg', Buffer.concat([Buffer.from([0xff, 0xd8, 0xff]), Buffer.alloc(900, 7)])), jpg('c.jpg', OTHER)]);
  await p.waitForFunction(() => /손상|지원하지/.test(document.querySelector('#rolls figure:nth-child(2)')?.textContent));
  await p.waitForFunction(() => document.querySelector('#save').textContent === '2장 저장');
  const [name, file] = await save(p);
  assert.match(name, /\.zip$/);
  assert.equal(file.readUInt32LE(0), 0x04034b50);
});
visit('works with the server gone', {}, async (p, line) => {
  await p.evaluate(() => navigator.serviceWorker.ready);
  await p.waitForFunction(() => navigator.serviceWorker.controller);
  line.cut = true;
  if (LIVE) await p.context().setOffline(true);
  await p.reload();
  await p.waitForFunction(() => document.querySelector('#table canvas.on') || document.querySelector('.still img')?.naturalWidth > 0);
  await p.click('#try');
  await ready(p);
});
for (const [width, height] of [[320, 568], [844, 390], [1600, 1000]]) visit(`fits ${width} x ${height}`, { viewport: { width, height } }, async (p) => {
  const fits = () => p.evaluate(() => document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('button')].filter((b) => b.offsetParent && !b.closest('#strip,#subs')).every((b) => {
    const r = b.getBoundingClientRect();
    return r.left >= -1 && r.right <= innerWidth + 1 && r.top >= -1 && r.bottom <= innerHeight + 1;
  }));
  await p.waitForTimeout(1600);
  assert.ok(await fits(), 'front page');
  await p.click('#try');
  await ready(p);
  assert.ok(await fits(), 'editing');
});
await Promise.all(lanes);
await browser.close();
