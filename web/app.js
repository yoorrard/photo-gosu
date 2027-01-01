import { LIKE, LOOKS, NEUTRAL } from './core/engine.js';
import { language, paint as speak, t } from './i18n.js';
import { Zip } from './zip.js';

const $ = (id) => document.getElementById(id);
const root = document.documentElement;
const stage = $('stage'), frame = $('frame'), after = $('after'), before = $('before'), handle = $('cut'), box = $('crop');

/* ---------- engine ---------- */

const EMBED = globalThis.GOSU_FILES; // set only in the single-file version
const NAMES = { wasm: 'gosu.wasm', tone: 'tone.gsu', basis: 'basis.bin', subject: 'subject.gsu', frame: 'frame.gsu', level: 'level.gsu', turn: 'turn.gsu', aim: 'aim.gsu', glare: 'glare.gsu' };
let worker, seq = 0;
const wait = new Map();

// a page opened from disk hands over the bytes: there Safari lets no worker read the file itself
const call = async (op, arg, move = []) => (EMBED && arg?.file ? post(op, { ...arg, file: await arg.file.arrayBuffer() }) : post(op, arg, move));
const post = (op, arg, move = []) => new Promise((ok, no) => {
  wait.set(++seq, { ok, no });
  worker.postMessage({ id: seq, op, arg }, move);
});

async function fetchFile(name, step = () => {}) {
  if (EMBED) {
    const s = EMBED[name];
    if (!s) throw new Error('network');
    return (await fetchData(s)).buffer;
  }
  const r = await fetch(`core/${name}`).catch(() => null);
  if (!r?.ok) throw new Error('network');
  const parts = [], total = +r.headers.get('content-length') || 0;
  let got = 0;
  for (const b = r.body.getReader(); ;) {
    const { done, value } = await b.read();
    if (done) break;
    parts.push(value);
    got += value.length;
    step(total && !r.headers.get('content-encoding') ? got / total : 0);
  }
  return new Blob(parts).arrayBuffer();
}
const fetchData = async (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));

// (module (func (result v128) i32.const 0 i8x16.splat))
const SIMD = Uint8Array.of(0, 97, 115, 109, 1, 0, 0, 0, 1, 5, 1, 96, 0, 1, 123, 3, 2, 1, 0, 10, 8, 1, 6, 0, 65, 0, 253, 15, 11);

// the one-file version carries its worker as data: Safari loads no blob worker for a page opened from disk
function boot() {
  if (!globalThis.WebAssembly?.validate(SIMD) || !globalThis.OffscreenCanvas) return Promise.reject(new Error('old'));
  worker = EMBED ? new Worker(`data:text/javascript;charset=utf-8,${encodeURIComponent(EMBED.worker)}`) : new Worker('worker.js', { type: 'module' });
  worker.onmessage = ({ data: { id, r, error } }) => {
    const w = wait.get(id);
    wait.delete(id);
    error ? w.no(new Error(error)) : w.ok(r);
  };
  worker.onerror = () => {
    for (const w of wait.values()) w.no(new Error('unknown'));
    wait.clear();
  };
  const k = Object.keys(NAMES);
  return Promise.all(k.map((n) => fetchFile(NAMES[n]))).then((b) => call('init', Object.fromEntries(k.map((n, i) => [n, b[i]])), b));
}
let ready = null;
const engine = () => (ready ??= boot().catch((e) => { ready = null; throw e; }));

// one job at a time, in order
let tail = Promise.resolve();
const lane = (fn) => {
  const p = tail.then(fn);
  tail = p.catch(() => {});
  return p;
};

/* ---------- photos ---------- */

const items = [];
let cur = null, loaded = null, tab = 'look', ratio = null, compare = false, zoom = false, lensReady = false, lensBusy = false;

const TOOLS = {
  look: [['strength', 0, 1.5], ['lookAmount', 0, 1.5]],
  light: [['exposure', -2, 2], ['contrast', -1, 1], ['highlights', -1, 1], ['shadows', -1, 1], ['glow', -1, 1], ['sheen', 0, 1]],
  hue: [['warmth', -1, 1], ['tint', -1, 1], ['saturation', -1, 1]],
  detail: [['clarity', -1, 1.5], ['sharpen', 0, 2], ['denoise', 0, 1.5], ['grain', 0, 1]],
  lens: [['blur', 0, 1], ['subject', 0, 1.5], ['vignette', -1, 1]],
  frame: [['angle', -15, 15], ['upright', -20, 20]],
};
const RATIOS = [['best', -1], ['whole', 0], ['free', null], ['1:1', 1], ['4:5', 0.8], ['3:4', 0.75], ['9:16', 9 / 16], ['3:2', 1.5], ['4:3', 4 / 3], ['16:9', 16 / 9]];
const FILTERS = [0, LIKE, 2, 10, 9, 13, 3, 12, 4, 5, 11, 14, 15, 6, 1, 7, 8, 16]; // order on screen
const FULL = { cropX0: 0, cropY0: 0, cropX1: 1, cropY1: 1 };
const DEGREES = ['angle', 'upright'];
const PLACE = ['angle', 'upright', 'focusX', 'focusY', 'turn', ...Object.keys(FULL)];
const params = (i) => ({ ...NEUTRAL, ...i.auto, ...i.over });
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

const make = (file) => ({ file, over: {}, past: [], next: [], auto: null, facts: null, thumb: null, error: null });

function add(files) {
  const list = [...files].filter((f) => f.type.startsWith('image/') || /\.(jpe?g|png|webp|avif|hei[cf])$/i.test(f.name));
  if (!list.length) return files.length && tell(t('only'));
  const fresh = list.map(make);
  items.push(...fresh);
  root.dataset.view = 'desk';
  $('start').hidden = true;
  $('desk').hidden = false;
  if (history.state !== 'desk') history.pushState('desk', '');
  film();
  show(fresh[0]);
  thumbs(fresh);
}

async function thumbs(list) {
  // one at a time: a hundred phone photos decoded at once would exhaust a phone
  for (const i of list) {
    if (i.thumb || !items.includes(i)) continue;
    try {
      const b = await createImageBitmap(i.file, { resizeWidth: 160, resizeQuality: 'medium' });
      const c = new OffscreenCanvas(b.width, b.height);
      c.getContext('2d').drawImage(b, 0, 0);
      b.close();
      const blob = await c.convertToBlob({ type: 'image/jpeg', quality: 0.8 });
      if (!i.thumb && items.includes(i)) setThumb(i, blob);
    } catch {}
  }
}

function setThumb(i, blob) {
  if (i.thumb) URL.revokeObjectURL(i.thumb);
  i.thumb = URL.createObjectURL(blob);
  const e = $('film').children[items.indexOf(i)]?.querySelector('img');
  if (e) e.src = i.thumb;
}

function leave() {
  dirty = false;
  if ($('save').open) $('save').close();
  // ending the worker releases every byte of the photos it held
  worker?.terminate();
  for (const w of wait.values()) w.no(new Error('empty'));
  wait.clear();
  ready = loaded = cur = null;
  lensReady = lensBusy = false;
  items.splice(0).forEach((i) => i.thumb && URL.revokeObjectURL(i.thumb));
  for (const c of [before, after]) c.width = c.height = 0;
  $('panel').replaceChildren();
  root.dataset.view = 'start';
  $('desk').hidden = true;
  $('start').hidden = false;
  engine().catch(() => {});
}

function drop(i) {
  const at = items.indexOf(i);
  items.splice(at, 1);
  if (i.thumb) URL.revokeObjectURL(i.thumb);
  if (!items.length) return history.back();
  film();
  if (i === cur) show(items[Math.min(at, items.length - 1)]);
}

async function open(i) {
  if (loaded === i) return;
  loaded = null;
  lensReady = false;
  const r = await call('open', { file: i.file, turn: i.over.turn ?? 0 });
  Object.assign(i, { auto: r.auto, facts: r.facts, error: null });
  loaded = i;
  if (r.reduced) tell(t('reduced'));
}

async function show(i, wipe = true) {
  cur = i;
  zoom = false;
  frame.classList.add('off');
  tell('');
  film();
  buttons();
  busy(t('reading'));
  try {
    await engine();
    await lane(() => cur === i && open(i));
    if (cur !== i) return;
    panel();
    await paint();
    if (cur !== i) return;
    frame.classList.remove('off');
    busy();
    if (wipe) reveal();
    looks();
  } catch (e) {
    if (cur !== i) return;
    busy();
    i.error = e.message;
    $('panel').replaceChildren();
    tell(t(e.message));
  }
}

/* ---------- painting ---------- */

const quarter = () => tab === 'frame';
let slow = false, queued = null, base = '';
const shown = (i) => (quarter() ? { ...params(i), ...FULL } : params(i));

function target() {
  if (zoom) return 4096;
  const r = stage.getBoundingClientRect(), k = Math.max(r.width, r.height) * Math.min(devicePixelRatio, 2);
  // while a slider moves, slower devices get a smaller picture and the full one follows on release
  return slow && gesture ? 720 : k > 1200 ? 1600 : k > 800 ? 1200 : 900;
}

function paint() {
  return (queued ??= lane(async () => {
    queued = null;
    const i = cur;
    if (!i || loaded !== i) return;
    const p = shown(i), e = target(), from = performance.now();
    if (p.blur > 0 && !lensReady && !i.facts.subjectTrust) p.blur = 0;
    const r = await call('render', { params: p, edge: e, format: 'rgba' });
    if (cur !== i) return;
    i.map = r.map;
    put(after, r);
    if (!zoom && gesture) slow = performance.now() - from > (slow ? 45 : 90);
    const key = [p.angle, p.upright, p.cropX0, p.cropY0, p.cropX1, p.cropY1, e, items.indexOf(i), i.over.turn].join();
    if (key !== base && !(slow && gesture)) {
      put(before, await call('render', { params: p, edge: e, format: 'original' }));
      base = key;
    }
    fit();
    thumbSoon();
  }));
}

function put(c, r) {
  c.width = r.width;
  c.height = r.height;
  c.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(r.data.buffer), r.width, r.height), 0, 0);
}

function fit() {
  const { width: w, height: h } = after;
  if (!w) return;
  const pad = quarter() ? 28 : 0;
  const W = stage.clientWidth - pad * 2, H = stage.clientHeight - pad * 2;
  const k = zoom ? 1 / devicePixelRatio : Math.min(W / w, H / h);
  frame.style.width = `${Math.round(w * k)}px`;
  frame.style.height = `${Math.round(h * k)}px`;
  drawCrop();
  drawFocus();
}

let thumbTimer;
function thumbSoon() {
  clearTimeout(thumbTimer);
  thumbTimer = setTimeout(() => {
    const i = cur;
    if (!i || loaded !== i || !after.width) return;
    const k = 160 / Math.min(after.width, after.height), c = new OffscreenCanvas(after.width * k, after.height * k), x = c.getContext('2d');
    x.imageSmoothingQuality = 'high';
    x.drawImage(after, 0, 0, c.width, c.height);
    c.convertToBlob({ type: 'image/jpeg', quality: 0.85 }).then((b) => items.includes(i) && setThumb(i, b));
    if (tab === 'look') looks();
  }, 500);
}

function busy(text) {
  $('busy').hidden = !text;
  $('busy').firstChild.textContent = text ?? '';
}
let sayTimer;
function tell(text) {
  $('say').textContent = text;
  clearTimeout(sayTimer);
  if (text && !cur?.error) sayTimer = setTimeout(() => ($('say').textContent = ''), 5000);
}

/* ---------- comparing ---------- */

let at = 0;
function split(v) {
  at = clamp(v, 0, 100);
  after.style.clipPath = at ? `inset(0 0 0 ${at}%)` : '';
  handle.style.left = `${at}%`;
  handle.ariaValueNow = Math.round(at);
}
function reveal() {
  if (compare) return split(50);
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return split(0);
  const i = cur, t0 = performance.now(), D = 1100;
  handle.hidden = false;
  const step = (now) => {
    if (cur !== i || compare) return;
    const k = clamp((now - t0 - 250) / D, 0, 1);
    split(100 * (1 - k * k * (3 - 2 * k)));
    if (k < 1) return requestAnimationFrame(step);
    handle.hidden = true;
  };
  split(100);
  requestAnimationFrame(step);
}
function setCompare(on) {
  compare = on;
  handle.hidden = !on;
  split(on ? 50 : 0);
  buttons();
}
function drag(e, move, done = () => {}) {
  const el = e.currentTarget;
  el.setPointerCapture(e.pointerId);
  const stop = () => {
    el.removeEventListener('pointermove', move);
    done();
  };
  el.addEventListener('pointermove', move);
  el.addEventListener('pointerup', stop, { once: true });
  el.addEventListener('pointercancel', stop, { once: true });
}
handle.addEventListener('pointerdown', (e) => {
  e.stopPropagation();
  const r = frame.getBoundingClientRect();
  drag(e, (m) => split(((m.clientX - r.left) / r.width) * 100));
});
handle.addEventListener('keydown', (e) => {
  const d = { ArrowLeft: -4, ArrowRight: 4 }[e.key];
  if (d) e.stopPropagation(), split(at + d);
});

let held = false;
function hold(on) {
  if (held === on || !cur || !after.width) return;
  held = on;
  after.classList.toggle('off', on);
  $('say').textContent = on ? t('original') : '';
}
stage.addEventListener('pointerdown', (e) => {
  if (e.button || !cur?.auto || e.target.closest('#cut, #crop')) return;
  if (tab === 'lens' && !zoom && !compare) {
    const r = frame.getBoundingClientRect(), [x, y] = [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height];
    if (x < 0 || y < 0 || x > 1 || y > 1) return;
    const [fx, fy] = toSource(x, y);
    edit({ focusX: fx, focusY: fy, ...(params(cur).blur ? {} : { blur: 0.45 }) }, true);
    panel();
    return;
  }
  if (zoom && e.pointerType === 'mouse') {
    const [x, y, l, u] = [e.clientX, e.clientY, stage.scrollLeft, stage.scrollTop];
    return drag(e, (m) => stage.scrollTo(l + x - m.clientX, u + y - m.clientY));
  }
  if (zoom || compare) return;
  const timer = setTimeout(() => hold(true), 160);
  const end = () => (clearTimeout(timer), hold(false));
  addEventListener('pointerup', end, { once: true });
  addEventListener('pointercancel', end, { once: true });
});
stage.addEventListener('contextmenu', (e) => e.preventDefault());
stage.addEventListener('dblclick', (e) => tab !== 'lens' && tab !== 'frame' && setZoom(!zoom, e));

async function setZoom(on, e) {
  const r = frame.getBoundingClientRect();
  const [x, y] = e ? [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height] : [0.5, 0.5];
  zoom = on;
  stage.classList.toggle('zoom', on);
  buttons();
  if (on) busy(t('working'));
  fit();
  await paint();
  busy();
  if (on) stage.scrollTo(x * frame.clientWidth - stage.clientWidth / 2, y * frame.clientHeight - stage.clientHeight / 2);
}

/* ---------- geometry ---------- */

// frame position (0..1) to photo position and back, with the matrix the renderer reports for what is on screen
const put3 = (m, x, y) => {
  const z = m[6] * x + m[7] * y + m[8];
  return [(m[0] * x + m[1] * y + m[2]) / z, (m[3] * x + m[4] * y + m[5]) / z];
};
function toSource(x, y) {
  return put3(cur.map, x, y).map((v) => clamp(v, 0, 1));
}
function toFrame(x, y) {
  const [a, b, c, d, e, f, g, i, k] = cur.map;
  // the adjugate is enough: a common factor cancels out
  return put3([e * k - f * i, c * i - b * k, b * f - c * e, f * g - d * k, a * k - c * g, c * d - a * f, d * i - e * g, b * g - a * i, a * e - b * d], x, y);
}
const focus = () => {
  const p = params(cur);
  return p.focusX >= 0 ? [p.focusX, p.focusY] : [cur.facts.focusX, cur.facts.focusY];
};
function drawFocus() {
  const on = tab === 'lens' && cur?.map && params(cur).blur > 0;
  $('focus').hidden = !on;
  if (!on) return;
  const [x, y] = toFrame(...focus());
  Object.assign($('focus').style, { left: `${x * 100}%`, top: `${y * 100}%` });
}

function drawCrop() {
  box.hidden = !quarter() || !cur?.auto;
  if (box.hidden) return;
  const p = params(cur);
  Object.assign(box.style, { left: `${p.cropX0 * 100}%`, top: `${p.cropY0 * 100}%`, width: `${(p.cropX1 - p.cropX0) * 100}%`, height: `${(p.cropY1 - p.cropY0) * 100}%` });
}
const shape = () => cur.facts.width / cur.facts.height;
async function setRatio(name, r) {
  ratio = name;
  if (r === null) return panel();
  if (r === 0) return edit(FULL, true), panel();
  const i = cur, best = await lane(() => cur === i && loaded === i && call('compose', { params: params(i), ratio: Math.max(r, 0) }));
  if (!best || cur !== i) return;
  const { gain, ...crop } = best;
  edit(crop, true);
  panel();
  if (r < 0 && crop.cropX1 - crop.cropX0 > 0.995) tell(t('fine'));
}
/** frames worth trying, beside the plain shapes */
async function offers() {
  const i = cur, key = JSON.stringify([i.over.turn, params(i).angle, params(i).upright]);
  if (i.offers?.key !== key) {
    const list = await lane(() => cur === i && loaded === i && call('frames', { params: params(i) })).catch(() => null);
    if (!list) return;
    i.offers = { key, list };
  }
  const e = $('offers');
  if (cur !== i || tab !== 'frame' || !e || !i.offers.list.length) return;
  e.hidden = false;
  e.replaceChildren(...i.offers.list.map(({ gain, mark, ...crop }, n) => {
    const b = h('button', { type: 'button', className: 'chip', textContent: t('suggest', { n: n + 1 }), onclick: () => ((ratio = 'free'), edit(crop, true), panel()) });
    b.ariaPressed = Object.keys(crop).every((k) => Math.abs(crop[k] - params(i)[k]) < 1e-4);
    return b;
  }));
}
box.addEventListener('pointerdown', (e) => {
  e.stopPropagation();
  const r = frame.getBoundingClientRect(), p = params(cur), h = e.target.dataset.h, a = [p.cropX0, p.cropY0, p.cropX1, p.cropY1];
  const lock = RATIOS.find(([n]) => n === ratio)?.[1], q = lock > 0 ? shape() / lock : ratio === 'whole' || ratio === 'best' ? 1 : 0;
  const [x0, y0] = [e.clientX, e.clientY];
  drag(e, (m) => {
    const dx = (m.clientX - x0) / r.width, dy = (m.clientY - y0) / r.height;
    let [l, u, R, b] = a;
    if (!h) {
      const [w, k] = [R - l, b - u];
      l = clamp(l + dx, 0, 1 - w);
      u = clamp(u + dy, 0, 1 - k);
      [R, b] = [l + w, u + k];
    } else {
      const west = h[1] === 'w', north = h[0] === 'n', [ax, ay] = [west ? R : l, north ? b : u];
      let w = clamp(west ? R - (l + dx) : R + dx - l, 0.08, west ? ax : 1 - ax), k = clamp(north ? b - (u + dy) : b + dy - u, 0.08, north ? ay : 1 - ay);
      if (q) {
        // q turns a width fraction into the matching height fraction
        w = Math.min(Math.max(w, k / q), west ? ax : 1 - ax, (north ? ay : 1 - ay) / q);
        k = w * q;
      }
      [l, R] = west ? [ax - w, ax] : [ax, ax + w];
      [u, b] = north ? [ay - k, ay] : [ay, ay + k];
    }
    edit({ cropX0: l, cropY0: u, cropX1: R, cropY1: b }, false, false);
    drawCrop();
  }, () => {
    gesture = false;
    if (slow) paint();
  });
});

const TURNS = { left: [8, 5, 6, 7, 4, 1, 2, 3], right: [6, 7, 8, 5, 2, 3, 4, 1], flip: [2, 1, 4, 3, 6, 5, 8, 7] };
async function turn(kind) {
  const i = cur, now = i.over.turn ?? i.facts.turned;
  const keep = Object.fromEntries(Object.entries(i.over).filter(([k]) => !PLACE.includes(k)));
  remember();
  i.over = { ...keep, turn: TURNS[kind][now - 1] };
  loaded = null;
  show(i, false);
}

/* ---------- editing ---------- */

let gesture = false, dirty = false; // dirty: edits that were not saved yet
addEventListener('beforeunload', (e) => dirty && e.preventDefault());
function remember() {
  dirty = true;
  cur.past.push(cur.over);
  if (cur.past.length > 60) cur.past.shift();
  cur.next = [];
}
function edit(patch, once = false, draw = true) {
  if (!gesture) remember();
  gesture = !once;
  cur.over = { ...cur.over, ...patch };
  buttons();
  if (draw) paint();
}
function travel(from, to) {
  if (!cur?.[from].length) return;
  const was = cur.over.turn;
  cur[to].push(cur.over);
  cur.over = cur[from].pop();
  gesture = false;
  buttons();
  if (cur.over.turn !== was) return (loaded = null), show(cur, false);
  panel();
  paint();
}
function buttons() {
  $('undo').disabled = !cur?.past.length;
  $('redo').disabled = !cur?.next.length;
  $('compare').ariaPressed = compare;
  $('zoom').ariaPressed = zoom;
  $('compare').disabled = $('zoom').disabled = quarter();
}

const h = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids);
  return e;
};

function slider([key, lo, hi]) {
  const show = (v) => (DEGREES.includes(key) ? `${v.toFixed(1)}°` : Math.round(v * 100));
  const auto = cur.auto[key] ?? NEUTRAL[key], out = h('output', { textContent: show(params(cur)[key]) });
  const input = h('input', { type: 'range', id: `s-${key}`, min: lo, max: hi, step: DEGREES.includes(key) ? 0.1 : 0.01, value: params(cur)[key] });
  const mark = () => input.style.setProperty('--v', (input.value - lo) / (hi - lo));
  input.style.setProperty('--auto', (auto - lo) / (hi - lo));
  input.style.setProperty('--z', -lo / (hi - lo));
  input.addEventListener('input', () => {
    let v = +input.value;
    if (Math.abs(v - auto) < (hi - lo) * 0.012) input.value = v = auto; // settles on the automatic value
    out.textContent = show(v);
    mark();
    edit({ [key]: v });
    if (key === 'blur') drawFocus();
  });
  input.addEventListener('change', () => {
    gesture = false;
    if (slow) paint();
  });
  const back = () => (edit({ [key]: auto }, true), panel());
  input.addEventListener('dblclick', back);
  mark();
  return h('div', { className: 'row' }, h('label', { htmlFor: input.id, textContent: t(key) }), out, input);
}

function panel() {
  $('tabs').replaceChildren(...Object.keys(TOOLS).map((k) => {
    const b = h('button', { type: 'button', role: 'tab', textContent: t(k), id: `t-${k}` });
    b.ariaSelected = k === tab;
    b.onclick = () => pick(k);
    return b;
  }));
  if (!cur?.auto || cur.error) return $('panel').replaceChildren();
  const chip = (text, on, run) => {
    const b = h('button', { type: 'button', className: 'chip', textContent: text, onclick: run });
    b.ariaPressed = on;
    return b;
  };
  const plain = (text, run) => h('button', { type: 'button', className: 'text', textContent: text, onclick: run });
  const top = [];
  if (tab === 'look') {
    const p = params(cur);
    top.push(h('div', { className: 'looks', id: 'looks' }, ...FILTERS.map((n) => {
      const b = h('button', { type: 'button' }, h('canvas', { width: 1, height: 1 }), h('span', { textContent: t(n === LIKE ? 'like' : LOOKS[n]) }));
      b.ariaPressed = p.look === n;
      if (n === LIKE && !p.like) b.className = 'plus';
      b.onclick = () => {
        // the first press, and a press on the chosen one, asks which photo to follow
        if (n === LIKE && (!cur.over.like || cur.over.look === LIKE)) return $('ref').click();
        edit({ look: n }, true);
        [...$('looks').children].forEach((c, k) => (c.ariaPressed = FILTERS[k] === n));
      };
      return b;
    })));
  }
  if (tab === 'lens') {
    if (!lensReady && !EMBED) {
      const get = h('button', { type: 'button', className: 'main', textContent: lensBusy ? t('lensOn') : t('lensGet'), disabled: lensBusy, onclick: () => lens() });
      top.push(h('div', { className: 'pack' }, h('p', { textContent: t('lensWhy') }), get, h('progress', { max: 1, value: 0, hidden: !lensBusy, id: 'lensBar' })));
    }
    top.push(h('p', { className: 'note', textContent: t('tap') }));
  }
  if (tab === 'frame') {
    top.push(h('div', { className: 'chips', id: 'offers', hidden: true }));
    offers();
    top.push(h('div', { className: 'chips' }, ...RATIOS.map(([n, r]) => chip(/\d/.test(n) ? n : t(n), ratio === n, () => setRatio(n, r)))));
    top.push(h('div', { className: 'chips' }, ...['left', 'right', 'flip'].map((k) => chip(t(k), false, () => turn(k)))));
  }
  const end = [plain(t('reset'), () => {
    const { turn } = cur.over;
    edit({}, true);
    cur.over = turn ? { turn } : {};
    ratio = null;
    panel();
    paint();
  })];
  if (items.length > 1) end.push(plain(t('all'), () => {
    const style = Object.fromEntries(Object.entries(cur.over).filter(([k]) => !PLACE.includes(k)));
    for (const i of items) {
      if (i === cur) continue;
      const own = Object.fromEntries(Object.entries(i.over).filter(([k]) => PLACE.includes(k)));
      i.past.push(i.over);
      i.next = [];
      i.over = { ...own, ...style };
    }
    tell(t('applied'));
  }));
  $('panel').replaceChildren(...top, ...TOOLS[tab].map(slider), h('div', { className: 'end' }, ...end));
}

function pick(k) {
  const was = quarter();
  tab = k;
  if (quarter() && zoom) zoom = false, stage.classList.remove('zoom');
  if (quarter() && compare) setCompare(false);
  root.dataset.tab = k;
  panel();
  buttons();
  $(`t-${k}`).focus({ preventScroll: true });
  if (was !== quarter()) paint();
  else fit();
  if (k === 'look') looks();
  if (k === 'lens' && !lensReady && lensHeld) lens();
}

// small versions of every look on the open photo
let lookTurn = 0;
async function looks() {
  const turn = ++lookTurn, i = cur;
  if (tab !== 'look' || !$('looks')) return;
  for (const [at, n] of FILTERS.entries()) {
    if (n === LIKE && !i.over.like) continue;
    if (queued || turn !== lookTurn || cur !== i || loaded !== i || !$('looks')) return;
    const r = await lane(() => loaded === i && call('render', { params: { ...params(i), look: n, blur: 0, grain: 0 }, edge: 260, format: 'rgba' })).catch(() => null);
    const c = $('looks')?.children[at]?.firstChild;
    if (r && c) put(c, r);
  }
}

// the manner of another photo; the photo itself is only measured, on this device
$('ref').onchange = async (e) => {
  const file = e.target.files[0], i = cur;
  e.target.value = '';
  if (!file || !i?.auto) return;
  try {
    const like = await lane(() => call('measure', { file }));
    if (cur !== i) return;
    edit({ look: LIKE, like }, true);
    panel();
    looks();
  } catch (x) {
    tell(t(x.message));
  }
};

let lensHeld = false; // the pack was downloaded earlier in this visit
async function lens() {
  if (lensBusy || lensReady) return;
  lensBusy = true;
  panel();
  const i = cur;
  try {
    let depth;
    if (!lensHeld) depth = await fetchFile('depth.gsu', (v) => $('lensBar') && ($('lensBar').value = v));
    lensReady = await lane(() => loaded === i && call('lens', { depth }, depth ? [depth] : []));
    lensHeld = true;
    if (!params(cur).blur) edit({ blur: 0.45 }, true);
    paint();
  } catch (e) {
    tell(t(e.message));
  }
  lensBusy = false;
  if (tab === 'lens') panel(), drawFocus();
}

/* ---------- film strip ---------- */

function film() {
  const f = $('film');
  f.hidden = items.length < 2;
  root.classList.toggle('many', items.length > 1);
  f.replaceChildren(...items.map((i) => {
    const b = h('button', { type: 'button', onclick: () => i !== cur && show(i) }, h('img', { alt: '', src: i.thumb ?? '' }));
    b.ariaCurrent = i === cur;
    const x = h('button', { type: 'button', className: 'out', textContent: '×', title: t('remove'), onclick: () => drop(i) });
    x.ariaLabel = t('remove');
    return h('div', {}, b, x);
  }), h('button', { type: 'button', className: 'more', textContent: '+', title: t('add'), onclick: () => $('file').click() }));
  f.querySelector('[aria-current=true]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

/* ---------- saving ---------- */

const pickOf = { scope: 'one', format: 'jpeg', size: 0 };
let result = null, job = 0;

function options(id, list) {
  const f = $(id), legend = f.querySelector('legend');
  f.replaceChildren(legend, ...list.map(([v, text]) => h('label', {}, h('input', { type: 'radio', name: id, id: `o-${id}-${v}`, value: v, checked: pickOf[id] === v, onchange: () => ((pickOf[id] = v), produce()) }), h('span', { textContent: text }))));
}
const LABEL = { jpeg: ['jpg', 'image/jpeg'], png: ['png', 'image/png'], png16: ['png', 'image/png'] };
const fileName = (n) => `photo-gosu-${n}.${LABEL[pickOf.format][0]}`; // the original name can say a lot, so it is not reused
const code = () => crypto.getRandomValues(new Uint32Array(1))[0].toString(36).slice(0, 5).padStart(5, '0');
const mb = (n) => (n / 1e6 < 10 ? (n / 1e6).toFixed(1) : Math.round(n / 1e6));

async function produce() {
  const me = ++job, { scope, format, size } = pickOf;
  const list = scope === 'one' ? [cur] : items;
  result = null;
  $('down').disabled = $('share').disabled = true;
  $('making').hidden = false;
  $('making').removeAttribute('value');
  $('made').textContent = t('making');
  const files = [], id = code(), back = cur;
  let failed = 0, last;
  try {
    for (const [n, i] of list.entries()) {
      if (list.length > 1) $('made').textContent = t('makingN', { i: n + 1, n: list.length }), ($('making').value = n / list.length);
      try {
        const r = await lane(async () => {
          if (me !== job) return;
          await open(i);
          const p = params(i);
          if (p.blur > 0 && lensHeld && !lensReady) lensReady = await call('lens', {});
          return call('render', { params: p, edge: size, format, quality: 95 });
        });
        if (me !== job) return;
        last = r;
        files.push(new File([r.data], fileName(list.length > 1 ? `${id}-${String(n + 1).padStart(2, '0')}` : id), { type: LABEL[format][1] }));
      } catch (e) {
        if (list.length < 2 || me !== job) throw e;
        failed++;
      }
    }
    if (!files.length) throw new Error('unknown');
    const total = files.reduce((a, f) => a + f.size, 0);
    result = { files, id };
    $('made').textContent = files.length > 1 || failed ? t('readyN', { n: files.length, m: mb(total) }) + (failed ? t('failedN', { n: failed }) : '') : t('ready', { w: last.width, h: last.height, m: mb(total) });
    $('down').disabled = false;
    $('share').disabled = $('share').hidden = !navigator.canShare?.({ files });
  } catch (e) {
    if (me === job) $('made').textContent = t(e.message);
  } finally {
    if (me === job) $('making').hidden = true;
    if (list.length > 1 && cur === back) lane(() => cur === back && open(back)).then(() => ((base = ''), paint()), () => {});
  }
}

$('keep').onclick = () => {
  if (!cur?.auto) return;
  $('scope').hidden = items.length < 2;
  if (items.length < 2) pickOf.scope = 'one';
  options('scope', [['one', t('one')], ['every', t('every', { n: items.length })]]);
  options('format', [['jpeg', t('jpeg')], ['png', t('png')], ['png16', t('png16')]]);
  options('size', [[0, t('full')], [2048, t('px', { n: 2048 })], [1080, t('px', { n: 1080 })]]);
  $('save').showModal();
  produce();
};
$('save').addEventListener('close', () => {
  job++;
  result = null;
});
$('down').onclick = async () => {
  const { files, id } = result;
  let blob = files[0], name = files[0].name;
  if (files.length > 1) {
    const z = new Zip();
    for (const f of files) z.add(f.name, new Uint8Array(await f.arrayBuffer()));
    [blob, name] = [z.blob(), `photo-gosu-${id}.zip`];
  }
  if (globalThis.GOSU_SAVE) { // an app that shows this page in its own window can take the file itself
    if (!(await globalThis.GOSU_SAVE(blob, name))) return;
  } else {
    const a = h('a', { href: URL.createObjectURL(blob), download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  }
  dirty = false;
  $('made').textContent = t('saved');
};
$('share').onclick = () => navigator.share({ files: result.files }).then(() => $('save').close(), () => {});

/* ---------- start page ---------- */

function demo(el, name) {
  const pair = [['b', 'original'], ['a', 'result']].map(([k, l]) => h('img', { src: EMBED?.[`${name}-${k}`] ?? `demo/${name}-${k}.jpg`, alt: t(l), decoding: 'async', loading: name === 'hero' ? 'eager' : 'lazy', draggable: false, onerror: () => (el.hidden = true) }));
  const s = h('input', { type: 'range', min: 0, max: 100, value: 50, step: 0.5, id: `d-${name}` });
  s.ariaLabel = t('compare');
  const go = () => (el.style.setProperty('--cut', `${s.value}%`), el.style.setProperty('--n', s.value / 100));
  s.oninput = go;
  el.replaceChildren(...pair, s);
  go();
}
const SHOW = ['a', 'b', 'c', 'd', 'e', 'f'];
$('prints').append(...SHOW.map((n) => h('figure', { className: 'print split', id: `p-${n}` })));
function demos() {
  demo(document.querySelector('.hero .print'), 'hero');
  SHOW.forEach((n) => demo($(`p-${n}`), n));
}

/* ---------- wiring ---------- */

document.querySelector('.pick').onclick = () => $('file').click();
document.querySelector('.sample').onclick = async () => {
  const b = EMBED ? await fetchData(EMBED['hero-b'].split(',')[1]) : await (await fetch('demo/hero-b.jpg')).blob();
  add([new File([b], 'sample.jpg', { type: 'image/jpeg' })]);
};
$('file').onchange = (e) => {
  add(e.target.files);
  e.target.value = '';
};
$('leave').onclick = () => history.back();
if (history.state === 'desk') history.replaceState(null, '');
addEventListener('popstate', () => $('desk').hidden || leave());
$('undo').onclick = () => travel('past', 'next');
$('redo').onclick = () => travel('next', 'past');
$('compare').onclick = () => setCompare(!compare);
$('zoom').onclick = () => setZoom(!zoom);

let depth = 0;
const carries = (e) => e.dataTransfer?.types.includes('Files');
addEventListener('dragenter', (e) => carries(e) && (depth++, ($('drop').hidden = false)));
addEventListener('dragleave', (e) => carries(e) && --depth <= 0 && ((depth = 0), ($('drop').hidden = true)));
addEventListener('dragover', (e) => e.preventDefault());
addEventListener('drop', (e) => {
  e.preventDefault();
  depth = 0;
  $('drop').hidden = true;
  if (!$('save').open) add(e.dataTransfer.files);
});
addEventListener('paste', (e) => e.clipboardData.files.length && !$('save').open && add(e.clipboardData.files));
addEventListener('keydown', (e) => {
  if (!cur || $('save').open) return;
  const cmd = e.ctrlKey || e.metaKey, typing = e.target.matches('input');
  if (cmd && e.key.toLowerCase() === 'z') e.preventDefault(), e.shiftKey ? travel('next', 'past') : travel('past', 'next');
  else if (cmd && e.key.toLowerCase() === 's') e.preventDefault(), $('keep').click();
  else if (e.key === ' ' && !e.target.matches('button, input')) e.preventDefault(), hold(true);
  else if (!typing && !cmd && ['ArrowLeft', 'ArrowRight'].includes(e.key) && items.length > 1) {
    const n = items[items.indexOf(cur) + (e.key === 'ArrowLeft' ? -1 : 1)];
    if (n) show(n);
  }
});
addEventListener('keyup', (e) => e.key === ' ' && hold(false));
new ResizeObserver(() => cur?.auto && fit()).observe(stage);

for (const b of document.querySelectorAll('.lang')) b.onclick = () => {
  speak(language() === 'ko' ? 'en' : 'ko');
  words();
};
function words() {
  for (const b of document.querySelectorAll('.lang')) (b.textContent = language() === 'ko' ? 'English' : '한국어'), (b.lang = language() === 'ko' ? 'en' : 'ko');
  demos();
}
speak();
words();
if (EMBED) document.querySelector('.offline').remove();
engine().catch(() => {}); // warm up; a failure is reported when a photo is added

if ('serviceWorker' in navigator && !EMBED && isSecureContext) navigator.serviceWorker.register('sw.js').catch(() => {});
window.launchQueue?.setConsumer(async ({ files }) => files?.length && add(await Promise.all(files.map((f) => f.getFile()))));
addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  const b = document.querySelector('.install');
  b.hidden = false;
  b.onclick = () => e.prompt();
});
