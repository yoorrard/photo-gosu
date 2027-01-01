// node --test tests/core.test.mjs
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { Gosu, LIKE, load, LOOKS, NEUTRAL, PARAMS } from '../cli/node.mjs';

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

test('soft glow spreads light but leaves blacks black, and every look can be told apart', () => {
  // a lamp in a dark room
  const w = 480, h = 360, px = new Uint8Array(w * h * 4);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) px.set(Math.hypot(x - 240, y - 180) < 24 ? [255, 250, 235, 255] : [26, 26, 28, 255], (y * w + x) * 4);
  g.openPixels(px, w, h);
  const at = (o, x) => pixel(shot({ ...NEUTRAL, strength: 0, ...o }), x, 180)[1];
  assert.ok(at({ glow: 1 }, 268) > at({}, 268) + 20, 'light reaches the surroundings');
  assert.ok(at({ glow: 1 }, 470) <= at({}, 470) + 2, 'the far corner stays dark');
  g.open(fixture('plain.png'));
  const looks = LOOKS.map((_, look) => shot({ ...g.auto, look }).data);
  for (let a = 0; a < looks.length; a++) for (let b = 0; b < a; b++) assert.ok(looks[a].some((v, i) => Math.abs(v - looks[b][i]) > 6), `${LOOKS[a]} and ${LOOKS[b]}`);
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

test('levelling, upright correction and cropping land where the map says, without empty corners', () => {
  const W = 240, H = 160, px = new Uint8Array(W * H * 4).fill(255);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) px.set([40 + (x / W) * 170, 40 + (y / H) * 170, 90], (y * W + x) * 4);
  g.openPixels(px, W, H);
  for (const place of [{ angle: 7 }, { upright: 14 }, { upright: -18, angle: -4 }, { upright: 9, angle: 3, cropX0: 0.2, cropY0: 0.1, cropX1: 0.75, cropY1: 0.9 }]) {
    const r = shot({ ...NEUTRAL, ...place }), m = r.map;
    for (const [u, v] of [[0.02, 0.03], [0.98, 0.02], [0.5, 0.5], [0.03, 0.97], [0.97, 0.96], [0.3, 0.7]]) {
      const z = m[6] * u + m[7] * v + m[8], x = (m[0] * u + m[1] * v + m[2]) / z, y = (m[3] * u + m[4] * v + m[5]) / z;
      assert.ok(x > -0.001 && x < 1.001 && y > -0.001 && y < 1.001, `${JSON.stringify(place)} looks outside the photo at ${u},${v}`);
      near(pixel(r, Math.floor(u * r.width), Math.floor(v * r.height)), [40 + x * 170, 40 + y * 170, 90], 4, JSON.stringify(place));
    }
  }
});

test('suggested frames keep the asked shape, stay inside the photo and never lose the subject', () => {
  const W = 480, H = 320, px = new Uint8Array(W * H * 4).fill(255);
  for (const cx of [110, 240, 380]) {
    // a red ball on a plain ground
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
      const d = Math.hypot(x - cx, y - 190) / 52, k = 1 - 0.5 * Math.min(1, Math.hypot(x - cx + 18, y - 172) / 80);
      px.set(d < 1 ? [235 * k, 50 * k, 40 * k] : [150 - y / 8, 165 - y / 8, 170 - y / 8], (y * W + x) * 4);
    }
    full.openPixels(px, W, H);
    assert.ok(full.facts.subjectTrust > 0.3, 'the ball is found');
    for (const ratio of [0, 1, 0.8, 9 / 16, 16 / 9]) {
      const c = full.compose(full.auto, ratio), w = (c.cropX1 - c.cropX0) * W, h = (c.cropY1 - c.cropY0) * H;
      assert.ok(Math.abs(w / h - (ratio || W / H)) < 0.02, `shape ${ratio}`);
      assert.ok(c.cropX0 >= 0 && c.cropY0 >= 0 && c.cropX1 <= 1.0001 && c.cropY1 <= 1.0001);
      assert.ok(c.cropX0 * W < cx - 50 && c.cropX1 * W > cx + 50 && c.cropY0 * H < 140 && c.cropY1 * H > 240, `ball at ${cx}, shape ${ratio}: ${JSON.stringify(c)}`);
    }
  }
  assert.throws(() => (full.close(), full.compose(NEUTRAL, 1)), { code: 'empty' });
});

test('a crop is cleaned and sharpened exactly like the same part of the whole photo', () => {
  const W = 640, H = 480, px = new Uint8Array(W * H * 4).fill(255);
  let seed = 7;
  const r = () => ((seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff - 0.5) * 44;
  for (let i = 0; i < W * H; i++) for (let c = 0; c < 3; c++) px[i * 4 + c] = 128 + r();
  g.openPixels(px, W, H);
  assert.ok(g.facts.noise > 0.01);
  const spread = (im, x0, y0, n) => {
    let a = 0, b = 0;
    for (let y = y0; y < y0 + n; y++) for (let x = x0; x < x0 + n; x++) { const v = pixel(im, x, y)[1]; a += v; b += v * v; }
    return Math.sqrt(b / n / n - (a / n / n) ** 2);
  };
  const p = { ...NEUTRAL, denoise: 1 }, whole = spread(shot(p), 200, 150, 120), part = spread(shot({ ...p, cropX0: 0.25, cropY0: 0.25, cropX1: 0.6, cropY1: 0.6 }), 40, 30, 120);
  assert.ok(whole < 8 && Math.abs(whole - part) < 0.6, `whole ${whole.toFixed(2)}, crop ${part.toFixed(2)}`);
});

test('a photo can follow the light and colour of another one', () => {
  const W = 96, H = 64, make = (f) => { const px = new Uint8Array(W * H * 4).fill(255); for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) px.set(f(x / W, y / H), (y * W + x) * 4); return px; };
  const plain = make((x, y) => [40 + 150 * x, 40 + 150 * x, 40 + 150 * x + 40 * (y > 0.5)]), warm = make((x) => [110 + 140 * x, 90 + 125 * x, 70 + 90 * x]);
  const like = g.measure(warm, W, H);
  assert.ok(like.length < 60 && like.every(Number.isFinite), 'a few numbers, never the picture');
  g.openPixels(plain, W, H);
  const mean = (d) => [0, 1, 2].map((c) => d.filter((_, i) => i % 4 === c).reduce((a, b) => a + b) / (W * H));
  const a = mean(shot({ ...NEUTRAL, strength: 0, lookAmount: 0 }).data), b = mean(shot({ ...NEUTRAL, strength: 0, look: LIKE, lookAmount: 1, like }).data);
  assert.ok(b[0] - b[2] > a[0] - a[2] + 4, `warmer: ${a} to ${b}`);
  assert.ok(b[1] > a[1] + 4, `brighter: ${a} to ${b}`);
  assert.throws(() => shot({ ...NEUTRAL, look: LIKE, like: [1, 2, 3] }), { code: 'style' });
  assert.throws(() => shot({ ...NEUTRAL, look: LIKE }), { code: 'style' });
  assert.throws(() => shot({ ...NEUTRAL, look: LIKE, like: like.map((v, i) => (i ? 1e9 : v)) }), { code: 'style' });
});

test('offered frames differ from each other and keep the photo inside', () => {
  const W = 480, H = 320, px = new Uint8Array(W * H * 4).fill(255);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) px.set(Math.hypot(x - 90, y - 230) < 40 ? [220, 60, 40] : [170 - y / 6, 180 - y / 6, 190 - y / 6], (y * W + x) * 4);
  full.openPixels(px, W, H);
  const list = full.frames(full.auto);
  assert.ok(list.length <= 3);
  for (const f of list) assert.ok(f.cropX0 >= 0 && f.cropY0 >= 0 && f.cropX1 <= 1.0001 && f.cropY1 <= 1.0001 && f.cropX0 * W < 50 && f.cropY1 * H > 270, JSON.stringify(f));
});

test('command line writes new files and never overwrites', () => {
  const out = mkdtempSync(join(tmpdir(), 'gosu-'));
  try {
    const run = () => execFileSync(process.execPath, [join(HERE, '../cli/gosu.mjs'), join(HERE, 'fixtures/turn6.jpg'), '-o', out, '--json', '--look', 'film', '--ratio', '1:1'], { encoding: 'utf8' });
    const a = JSON.parse(run()), b = JSON.parse(run());
    assert.equal(a.width, a.height);
    assert.ok(a.width >= 40 && a.width <= 64);
    assert.notEqual(a.output, b.output);
    assert.equal(readdirSync(out).length, 2);
  } finally {
    rmSync(out, { recursive: true });
  }
});

test('a photo lying on its side is stood up, one that stands is left alone', () => {
  const photo = readFileSync(new URL('../web/demo/c-b.jpg', import.meta.url));
  for (const [lie, want] of [[1, 1], [6, 8], [8, 6]]) {
    full.open(photo, lie);
    const { data } = full.render({}, { format: 'jpeg', quality: 92 });
    assert.equal(full.open(data).turned, want, `turned by ${lie}`);
    assert.equal(full.open(data, 1).turned, 1);
  }
});

test('less glare takes white light off a coloured surface and leaves white things alone', () => {
  const w = 240, h = 160, px = new Uint8Array(w * h * 4).fill(255);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const shine = 130 * Math.exp(-((x - 60) ** 2 + (y - 80) ** 2) / 80);
    px.set(x < 120 ? [40 + shine, 110 + shine, 30 + shine, 255] : [235, 235, 235, 255], (y * w + x) * 4);
  }
  full.openPixels(px, w, h, 1);
  const at = (r, x, y) => [...r.data.slice((y * r.width + x) * 4, (y * r.width + x) * 4 + 3)], off = full.render({}, { format: 'rgba' }), on = full.render({ sheen: 1 }, { format: 'rgba' });
  const red = (r) => at(r, 60, 80)[0];
  assert.ok(red(on) < red(off) - 25, `${red(off)} -> ${red(on)}`);
  for (const x of [20, 200]) at(on, x, 20).forEach((v, k) => assert.ok(Math.abs(v - at(off, x, 20)[k]) <= 2));
});
