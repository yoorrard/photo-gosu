#!/usr/bin/env node
// Photo Gosu on the command line. Reads local photos, writes new copies, never overwrites, never connects anywhere.
import { mkdir, readdir, readFile, stat, writeFile } from 'node:fs/promises';
import { availableParallelism, cpus, freemem } from 'node:os';
import { basename, dirname, extname, join, resolve } from 'node:path';
import { randomBytes } from 'node:crypto';
import { parseArgs } from 'node:util';
import { fileURLToPath } from 'node:url';
import { isMainThread, parentPort, Worker, workerData } from 'node:worker_threads';
import { LIKE, load, LOOKS, NEUTRAL } from './node.mjs';

const HELP = `photo-gosu PHOTO|FOLDER ... [options]

  -o, --out DIR        where to put results (default: a "gosu" folder beside each photo)
  -l, --look NAME      ${LOOKS.join(' ')}
      --like PHOTO     follow the light and colour of this photo instead of a look
      --strength N     0..1.5   automatic developing (default 1)
      --look-amount N  0..1.5   strength of the look (default 1)
      --blur N         0..1     background blur, uses the depth model
      --compose        crop to the best frame, keeping the shape of the photo
      --ratio W:H      crop to the best frame of this shape, e.g. 4:5
      --set K=V        any setting, repeatable, e.g. --set exposure=0.3 --set warmth=-0.2
  -s, --size PX        longest side of the result (default: original size)
  -f, --format NAME    jpeg png png16 (default jpeg)
  -q, --quality N      JPEG quality 40..100 (default 95)
      --compare        also write a before/after picture
      --anonymous      random result names instead of the original ones
      --jobs N         photos processed at once
      --json           one JSON line per photo
  -h, --help

Reads JPG, PNG, WebP and HEIC. Location, time and camera details are never copied to the result.`;

const TYPES = /\.(jpe?g|png|webp|hei[cf])$/i;
const EXT = { jpeg: 'jpg', png: 'png', png16: 'png' };

// takes the first free name; 'wx' never overwrites, even when two photos race for the same one
async function keep(dir, stem, ext, data) {
  for (let n = 1; ; n++) {
    const f = join(dir, `${stem}${n > 1 ? `-${n}` : ''}.${ext}`);
    try {
      await writeFile(f, data, { flag: 'wx' });
      return f;
    } catch (e) {
      if (e.code !== 'EEXIST') throw e;
    }
  }
}

async function develop(g, path, o) {
  const started = performance.now();
  g.open(await readFile(path));
  const p = { ...g.auto, ...o.params, ...(o.like && { look: LIKE, like: o.like }) };
  if (o.ratio || o.compose) {
    const [a, b] = (o.ratio ?? '0:1').split(':').map(Number), { gain, mark, ...crop } = g.compose(p, a / b);
    Object.assign(p, crop);
  }
  if (p.blur > 0) g.depth();
  const r = g.render(p, { edge: o.size, format: o.format, quality: o.quality });
  const dir = o.out ?? join(dirname(resolve(path)), 'gosu');
  await mkdir(dir, { recursive: true });
  const stem = o.anonymous ? `photo-gosu-${randomBytes(4).toString('hex')}` : basename(path, extname(path));
  const out = await keep(dir, stem, EXT[o.format], r.data);
  const line = { input: path, output: out, width: r.width, height: r.height, ms: Math.round(performance.now() - started) };
  if (o.compare) {
    const e = { edge: 1000, format: 'rgba' }, [a, b] = [g.render(p, { ...e, format: 'original' }), g.render(p, e)];
    const wide = a.width <= a.height * 1.2, gap = 12;
    const [W, H] = wide ? [a.width * 2 + gap, a.height] : [a.width, a.height * 2 + gap];
    const px = new Uint8Array(W * H * 4).fill(255);
    for (const [k, im] of [a, b].entries()) for (let y = 0; y < im.height; y++) {
      const at = wide ? (y * W + k * (a.width + gap)) * 4 : (y + k * (a.height + gap)) * W * 4;
      px.set(im.data.subarray(y * im.width * 4, (y + 1) * im.width * 4), at);
    }
    g.openPixels(px, W, H);
    line.compare = await keep(dir, `${stem}-compare`, 'jpg', g.render(NEUTRAL, { format: 'jpeg', quality: 88 }).data);
  }
  g.close();
  return line;
}

const REASON = { unsupported: 'this format is not supported', corrupt: 'the file is damaged', 'too-large': 'larger than 110 megapixels', color: 'damaged colour data' };

if (!isMainThread) {
  const start = () => load({ lens: workerData.params.blur > 0 });
  let g = await start();
  parentPort.on('message', async (path) => {
    if (!path) return parentPort.close();
    let said;
    try {
      said = await develop(g, path, workerData);
    } catch (e) {
      said = { input: path, error: REASON[e.code] ?? e.code ?? 'not enough memory' };
      if (e.name !== 'GosuError') g = await start(); // the engine may have stopped halfway
    }
    parentPort.postMessage(said);
  });
  parentPort.postMessage(null);
} else {
  process.exitCode = await main();
}

async function main() {
  const fail = (m) => (console.error(m), 2);
  let a;
  try {
    const s = (short) => ({ type: 'string', ...(short && { short }) }), b = { type: 'boolean' };
    a = parseArgs({ allowPositionals: true, options: { out: s('o'), look: s('l'), like: s(), strength: s(), 'look-amount': s(), blur: s(), ratio: s(), set: { ...s(), multiple: true }, size: s('s'), format: s('f'), quality: s('q'), compare: b, compose: b, anonymous: b, jobs: s(), json: b, help: { ...b, short: 'h' } } });
  } catch (e) {
    return fail(e.message);
  }
  const v = a.values;
  if (v.help || !a.positionals.length) return console.log(HELP), v.help ? 0 : 2;
  const params = {};
  const put = (k, x) => {
    if (!(k in NEUTRAL)) throw new Error(`unknown setting: ${k}\nsettings: ${Object.keys(NEUTRAL).join(' ')}`);
    if (x === '' || !Number.isFinite(+x)) throw new Error(`${k} needs a number`);
    params[k] = +x;
  };
  try {
    for (const [k, n] of [['strength', 'strength'], ['look-amount', 'lookAmount'], ['blur', 'blur']]) if (v[k] !== undefined) put(n, v[k]);
    for (const e of v.set ?? []) put(...[e.split('=')[0], e.split('=')[1] ?? '']);
    if (v.look !== undefined) {
      if (!LOOKS.includes(v.look)) throw new Error(`looks: ${LOOKS.join(' ')}`);
      params.look = LOOKS.indexOf(v.look);
    }
    if (v.look !== undefined && v.like !== undefined) throw new Error('choose either --look or --like');
    if (v.format && !EXT[v.format]) throw new Error(`formats: ${Object.keys(EXT).join(' ')}`);
    if (v.ratio && !/^\d+(\.\d+)?:\d+(\.\d+)?$/.test(v.ratio)) throw new Error('ratio looks like 4:5');
    if (v.ratio && v.ratio.split(':').some((n) => !(+n > 0))) throw new Error('ratio needs two numbers above zero');
    for (const k of ['size', 'quality', 'jobs']) if (v[k] !== undefined && !(+v[k] > 0)) throw new Error(`--${k} needs a positive number`);
  } catch (e) {
    return fail(e.message);
  }
  const photos = [];
  for (const p of a.positionals) {
    const s = await stat(p).catch(() => null);
    if (!s) return fail(`not found: ${p}`);
    if (s.isDirectory()) photos.push(...(await readdir(p)).filter((f) => TYPES.test(f)).sort().map((f) => join(p, f)));
    else photos.push(p);
  }
  if (!photos.length) return fail('no photos found');
  let like;
  if (v.like !== undefined) {
    const g = await load();
    try {
      g.open(await readFile(v.like));
      const r = g.render(NEUTRAL, { edge: 256, format: 'original' });
      like = g.measure(r.data, r.width, r.height);
    } catch (e) {
      return fail(`${v.like}: ${REASON[e.code] ?? e.code ?? e.message}`);
    }
  }
  const job = { params, like, ratio: v.ratio, compose: v.compose, size: Math.round(+(v.size ?? 0)), format: v.format ?? 'jpeg', quality: +(v.quality ?? 95), compare: v.compare, anonymous: v.anonymous, out: v.out && resolve(v.out) };
  const cores = availableParallelism?.() ?? cpus().length;
  const jobs = Math.min(photos.length, Math.round(+(v.jobs ?? Math.max(1, Math.min(cores - 1, 6, Math.floor(freemem() / 1e9))))));
  let bad = 0;
  const say = (r) => {
    if (r.error) bad++;
    if (v.json) console.log(JSON.stringify(r));
    else if (r.error) console.error(`${r.input}: ${r.error}`);
    else console.log(`${r.output}  ${r.width}x${r.height}  ${(r.ms / 1000).toFixed(1)}s${r.compare ? `\n${r.compare}` : ''}`);
  };
  const queue = [...photos];
  const run = () => new Promise((ok) => {
    const w = new Worker(fileURLToPath(import.meta.url), { workerData: job });
    let now = null;
    w.on('message', (r) => {
      if (r) say(r);
      now = queue.shift() ?? null;
      w.postMessage(now);
    });
    w.on('error', () => {});
    w.on('exit', (c) => {
      // killed by the system: say which photo it was and carry on with a clean one
      if (c && now) say({ input: now, error: 'not enough memory' });
      ok(c && queue.length ? run() : undefined);
    });
  });
  await Promise.all(Array.from({ length: jobs }, run));
  return bad ? 1 : 0;
}
