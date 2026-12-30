// node --test tests/core.test.mjs
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { Gosu, load, NEUTRAL, PARAMS } from '../cli/node.mjs';

const HERE = fileURLToPath(new URL('.', import.meta.url));
const fixture = (n) => readFileSync(join(HERE, 'fixtures', n));
const wasm = readFileSync(join(HERE, '../web/core/gosu.wasm'));
const full = await load({ lens: true });
const g = await Gosu.create({ wasm }); // no models: enough for files and geometry, and much faster
const pixel = (r, x, y) => [...r.data.subarray((y * r.width + x) * 4, (y * r.width + x) * 4 + 3)];
const near = (a, b, d, m) => a.forEach((v, i) => assert.ok(Math.abs(v - b[i]) <= d, `${m}: ${a} vs ${b}`));
const RED = [230, 51, 38], shot = (p, o) => g.render(p, { format: 'rgba', ...o });

test('the module has no imports, so it cannot reach the network, files or the clock', async () => {
  const m = await WebAssembly.compile(wasm);
  assert.deepEqual(WebAssembly.Module.imports(m), []);
});

test('the web app has no way to post a photo anywhere', () => {
  const web = (n) => readFileSync(join(HERE, '../web', n), 'utf8');
  assert.equal(JSON.parse(web('manifest.webmanifest')).share_target, undefined, 'a share target posts photos to the host when the service worker is gone');
  for (const n of ['app.js', 'worker.js', 'zip.js', 'sw.js', 'core/engine.js']) assert.doesNotMatch(web(n), /XMLHttpRequest|sendBeacon|WebSocket|EventSource|method:\s*['"]?(POST|PUT)|https?:\/\//i, n);
});

test('formats decode to the same picture', () => {
  g.open(fixture('plain.png'));
  const base = shot(NEUTRAL);
  for (const [n, d] of [['progressive.jpg', 9], ['plain.webp', 0], ['plain.heic', 9], ['palette.png', 14], ['alpha.png', 0], ['deep.png', 1], ['cmyk.jpg', 26]]) {
    g.open(fixture(n));
    assert.deepEqual([g.facts.width, g.facts.height], [96, 64], n);
    const r = shot(NEUTRAL);
    for (const [x, y] of [[20, 16], [50, 30], [70, 10]]) near(pixel(r, x, y), pixel(base, x, y), d, n);
  }
  assert.equal(g.facts.deep, 0);
  g.open(fixture('deep.png'));
  assert.equal(g.facts.deep, 1);
  g.open(fixture('gray.jpg'));
  assert.equal(g.facts.mono, 1);
  g.open(fixture('alpha.png'));
  near(pixel(shot(NEUTRAL), 90, 60), [255, 255, 255], 0, 'transparent areas become white paper');
});

test('every stored orientation is turned upright', () => {
  for (let o = 1; o <= 8; o++) {
    g.open(fixture(`turn${o}.jpg`));
    assert.deepEqual([g.facts.width, g.facts.height], [96, 64], `orientation ${o}`);
    near(pixel(shot(NEUTRAL), 20, 16), RED, 8, `orientation ${o}`);
  }
  g.open(fixture('plain.png'), 6);
  assert.deepEqual([g.facts.width, g.facts.height], [64, 96]);
  near(pixel(shot(NEUTRAL), 47, 20), RED, 3, 'clockwise turn');
});

test('wide gamut colours are converted, not reinterpreted', () => {
  g.open(fixture('p3.png'));
  const [r, gr, b] = pixel(shot(NEUTRAL), 20, 16);
  assert.ok(r > 236 && gr < 44 && b < 40, `${[r, gr, b]}`);
});

test('neutral settings leave the photo as it was', () => {
  g.open(fixture('plain.png'));
  const a = g.render(NEUTRAL, { format: 'original' }), b = shot({ ...NEUTRAL, strength: 0 });
  let worst = 0;
  a.data.forEach((v, i) => (worst = Math.max(worst, Math.abs(v - b.data[i]))));
  assert.ok(worst <= 2, `differs by ${worst}`);
});

test('results carry no metadata and state their colour space', () => {
  g.open(fixture('turn6.jpg'));
  for (const format of ['jpeg', 'png', 'png16']) {
    const s = Buffer.from(g.render(g.auto, { format }).data).toString('latin1');
    for (const w of ['SecretCam', 'Exif', 'GPS', 'eXIf', 'http', 'tEXt', 'tIME']) assert.ok(!s.includes(w), `${format} contains ${w}`);
    assert.ok(s.includes(format === 'jpeg' ? 'ICC_PROFILE' : 'iCCP') || s.includes('sRGB'), format);
    g.open(Buffer.from(s, 'latin1'));
    assert.equal(g.facts.width, 96);
    g.open(fixture('turn6.jpg'));
  }
});

test('automatic result keeps white paper white and draws no glow around a subject', () => {
  // a dark disc on white, the worst case for halos and for greyed backgrounds
  const w = 480, h = 360, px = new Uint8Array(w * h * 4).fill(255);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (Math.hypot(x - 240, y - 190) < 90) px.set([92, 70, 58], (y * w + x) * 4);
  full.openPixels(px, w, h);
  const { data } = full.render(full.auto);
  const at = (x, y) => Math.min(...data.subarray((y * w + x) * 4, (y * w + x) * 4 + 3));
  for (const [x, y] of [[8, 8], [240, 60], [240, 94], [140, 190], [470, 350]]) assert.ok(at(x, y) >= 250, `white at ${x},${y} became ${at(x, y)}`);
  const mid = (190 * w + 240) * 4, luma = 0.2126 * data[mid] + 0.7152 * data[mid + 1] + 0.0722 * data[mid + 2];
  assert.ok(luma > 60, `the dark subject (74) is not pushed further down: ${luma}`);
});

test('size, crop, straighten and lens settings', () => {
  g.open(fixture('plain.png'));
  assert.deepEqual((({ width, height }) => [width, height])(shot(g.auto, { edge: 48 })), [48, 32]);
  const c = shot({ ...g.auto, cropX0: 0.25, cropX1: 0.75, angle: 4 });
  assert.ok(c.width < 48 && c.width > 38 && c.height < 64, `${c.width}x${c.height}`);
  full.open(fixture('plain.png'));
  assert.equal(full.depth(), true);
  assert.equal(full.render({ ...full.auto, blur: 1, focusX: 0.2, focusY: 0.2 }, { format: 'rgba' }).width, 96);
  for (const k of PARAMS) for (const v of [NaN, -1e9, 1e9, Infinity]) assert.ok(shot({ ...g.auto, [k]: v }, { edge: 40 }).width >= 1, k);
});

test('the same photo and settings always give the same file', () => {
  const once = () => (full.open(fixture('plain.png')), full.render({ ...full.auto, look: 3 }, { format: 'jpeg' }).data);
  assert.deepEqual(once(), once());
});

test('damaged files are refused without breaking the engine', () => {
  const kinds = ['plain.png', 'progressive.jpg', 'plain.webp', 'plain.heic', 'deep.png', 'p3.png', 'turn6.jpg'];
  let seed = 7;
  const rnd = (n) => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) % n;
  let refused = 0;
  for (const n of kinds) {
    for (let i = 0; i < 40; i++) {
      const b = Buffer.from(fixture(n));
      const cut = i % 4 ? b : b.subarray(0, rnd(b.length));
      for (let k = 0; k < 1 + (i % 9); k++) if (cut.length) cut[rnd(cut.length)] = rnd(256);
      try {
        g.open(cut);
      } catch (e) {
        assert.equal(e.name, 'GosuError', `${n} #${i}: ${e.stack}`);
        refused++;
      }
    }
  }
  assert.ok(refused > 40);
  assert.throws(() => g.open(Buffer.alloc(0)), { code: 'corrupt' });
  assert.throws(() => g.open(Buffer.from('not a photo, only some text in a file')), { code: 'unsupported' });
  g.open(fixture('plain.png'));
});

test('closing forgets the photo', () => {
  g.open(fixture('plain.png'));
  g.close();
  assert.throws(() => shot(NEUTRAL), { code: 'empty' });
});

test('command line writes new files and never overwrites', () => {
  const out = mkdtempSync(join(tmpdir(), 'gosu-'));
  try {
    const run = () => execFileSync(process.execPath, [join(HERE, '../cli/gosu.mjs'), join(HERE, 'fixtures/turn6.jpg'), '-o', out, '--json', '--look', 'film', '--ratio', '1:1'], { encoding: 'utf8' });
    const a = JSON.parse(run()), b = JSON.parse(run());
    assert.deepEqual([a.width, a.height], [64, 64]);
    assert.notEqual(a.output, b.output);
    assert.equal(readdirSync(out).length, 2);
  } finally {
    rmSync(out, { recursive: true });
  }
});
