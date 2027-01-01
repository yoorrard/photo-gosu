import { NEUTRAL } from './core/engine.js';
import { Zip } from './zip.js';
import { front } from './front.js';

const $ = (id) => document.getElementById(id);
const here = (path) => new URL(path, import.meta.url).href; // the app's own files may sit in a versioned folder
const root = document.body;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const h = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...kids);
  return e;
};
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
const FAIL = {
  unsupported: '지원하지 않는 형식입니다. JPG로 변환해 주세요.', corrupt: '손상된 파일입니다.', color: '색 정보가 손상된 파일입니다. JPG로 다시 저장해 주세요.',
  'too-large': '사진이 너무 큽니다. 1억 1천만 화소까지 지원합니다.', memory: '메모리가 부족합니다. 크기를 줄여 주세요.', network: '인터넷 연결을 확인하고 새로고침해 주세요.',
  old: '최신 크롬, 사파리, 엣지, 파이어폭스에서 열어 주세요.',
};
const why = (e) => FAIL[e.message] ?? '오류가 발생했습니다. 다시 시도해 주세요.';

const NS = 'http://www.w3.org/2000/svg';

/* ---------- engine ---------- */

const PACK = 'bin'; // 'txt' where a host serves text only: the same bytes in base64
const FILES = { wasm: 'gosu.wasm', tone: `tone.${PACK}`, basis: `basis.${PACK}`, subject: `subject.${PACK}`, frame: `frame.${PACK}`, level: `level.${PACK}`, turn: `turn.${PACK}`, aim: `aim.${PACK}`, glare: `glare.${PACK}` };
let worker, seq = 0, ready = null;
const wait = new Map();
const call = (op, arg, move = []) => new Promise((ok, no) => {
  wait.set(++seq, { ok, no });
  worker.postMessage({ id: seq, op, arg }, move);
});

function unpack(text) {
  const t = new Uint8Array(text), out = new Uint8Array((t.length / 4) * 3 - (t.at(-1) === 61) - (t.at(-2) === 61)), read = new TextDecoder(), N = 1 << 16;
  for (let i = 0, k = 0; i < t.length; i += N) {
    const s = atob(read.decode(t.subarray(i, i + N)));
    for (let n = 0; n < s.length; n++) out[k++] = s.charCodeAt(n);
  }
  return out.buffer;
}
const nap = (ms) => new Promise((ok) => setTimeout(ok, ms));
/** a file of the app; a line that drops for a moment is given two more chances */
async function own(path) {
  for (let n = 0; ; n++) {
    const r = await fetch(here(path)).catch(() => null);
    if (r?.ok) return r;
    if (n === 2) throw new Error('network');
    await nap(400 * 3 ** n);
  }
}
async function get(name, step) {
  const r = await own(`core/${name}`);
  const plain = name.endsWith('txt') ? unpack : (b) => b;
  if (!step) return plain(await r.arrayBuffer());
  const parts = [];
  for (let b = r.body.getReader(), n = 0; ;) {
    const { done, value } = await b.read();
    if (done) return plain(await new Blob(parts).arrayBuffer());
    parts.push(value);
    step((n += value.length));
  }
}
// (module (func (result v128) i32.const 0 i8x16.splat))
const SIMD = Uint8Array.of(0, 97, 115, 109, 1, 0, 0, 0, 1, 5, 1, 96, 0, 1, 123, 3, 2, 1, 0, 10, 8, 1, 6, 0, 65, 0, 253, 15, 11);
/** The worker says hello once its code runs. Safari now and then fails to load it while offline, and without a word: ask again then. */
async function hire(mine) {
  for (let n = 0; ; n++) {
    const w = (worker = new Worker(here('worker.js'), { type: 'module' }));
    const up = await new Promise((ok) => {
      w.onmessage = () => ok(true);
      w.onerror = () => ok(false);
      setTimeout(ok, 4000 * (n + 1), false);
    });
    if (mine !== round) return w.terminate(), Promise.reject(new Error('empty'));
    if (up) return w;
    w.terminate();
    if (n === 3) throw new Error('network');
    await nap(300 * (n + 1));
  }
}
let round = 0; // goes up when the photos are left, so that a start still under way ends there
async function boot() {
  if (!globalThis.WebAssembly?.validate(SIMD) || !globalThis.OffscreenCanvas) throw new Error('old');
  const k = Object.keys(FILES), mine = round, [w, ...b] = await Promise.all([hire(mine), ...k.map((n) => get(FILES[n]))]);
  if (mine !== round) return w.terminate(), Promise.reject(new Error('empty'));
  w.onmessage = ({ data: { id, r, error } }) => {
    const q = wait.get(id);
    wait.delete(id);
    error ? q?.no(new Error(error)) : q?.ok(r);
  };
  w.onerror = () => {
    for (const q of wait.values()) q.no(new Error('unknown'));
    wait.clear();
  };
  worker = w;
  await call('init', Object.fromEntries(k.map((n, i) => [n, b[i]])), b);
}
const engine = () => {
  const p = (ready ??= boot());
  p.catch(() => ready === p && (ready = null));
  return p;
};

// one job at a time, in order
let tail = Promise.resolve();
const lane = (fn) => {
  const p = tail.then(fn);
  tail = p.catch(() => {});
  return p;
};

/* ---------- what can be chosen ---------- */

const LIKE = 32; // the look taken from another photo
const LOOKS = [[0, '자동'], [LIKE, '참고 사진'], [2, '맑음'], [10, '쿨톤'], [9, '차분'], [13, '파스텔'], [3, '필름'], [12, '빈티지'], [4, '영화'], [5, '노을'], [11, '새벽'], [14, '숲'], [15, '네온'], [6, '선명'], [1, '자연'], [7, '흑백'], [8, '진한 흑백'], [16, '세피아']];
const SHAPES = [['whole', '원본', null], ['1:1', '1:1', 1], ['4:5', '4:5', 0.8], ['3:4', '3:4', 0.75], ['9:16', '9:16', 9 / 16], ['3:2', '3:2', 1.5], ['16:9', '16:9', 16 / 9]];
const TURNS = { left: [8, 5, 6, 7, 4, 1, 2, 3], right: [6, 7, 8, 5, 2, 3, 4, 1], flip: [2, 1, 4, 3, 6, 5, 8, 7] };
const FULL = { cropX0: 0, cropY0: 0, cropX1: 1, cropY1: 1 };
const PLACE = ['angle', 'upright', 'focusX', 'focusY', 'turn', 'shape', ...Object.keys(FULL)];
// key, lowest, highest, reach to either side of the suggestion (0: runs from lowest to highest), words at both ends
const step = (key, lo, hi, reach, less, more) => ({ key, lo, hi, reach, less, more });
const TABS = [
  ['필터', [['필터', 'looks'], ['강도', step('mix', 0, 1.5, 1, '원본', '강하게')], ['내 필터', 'mine']], 'M9 9m-5.5 0a5.5 5.5 0 1 0 11 0a5.5 5.5 0 1 0-11 0M15 15m-5.5 0a5.5 5.5 0 1 0 11 0a5.5 5.5 0 1 0-11 0'],
  ['밝기', [['밝기', step('exposure', -2.5, 2.5, 1.1, '어둡게', '밝게')], ['대비', step('contrast', -1, 1, 0.6, '약하게', '강하게')], ['그림자', step('shadows', -1, 1, 0.8, '어둡게', '밝게')], ['하이라이트', step('highlights', -1, 1, 0.8, '어둡게', '밝게')], ['빛 번짐', step('glow', -1, 1, 2, '줄이기', '더하기')], ['반사 줄이기', step('sheen', 0, 1, 0, '없음', '강하게')]], 'M12 12m-3.8 0a3.8 3.8 0 1 0 7.6 0a3.8 3.8 0 1 0-7.6 0M12 2.8v2M12 19.2v2M2.8 12h2M19.2 12h2M5.5 5.5l1.4 1.4M17.1 17.1l1.4 1.4M18.5 5.5l-1.4 1.4M6.9 17.1l-1.4 1.4'],
  ['색상', [['채도', step('saturation', -1, 1, 0.6, '연하게', '진하게')], ['색온도', step('warmth', -1, 1, 0.5, '차갑게', '따뜻하게')], ['색조', step('tint', -1, 1, 0.5, '초록', '분홍')]], 'M12 3.2c3.6 4.2 6.2 7.3 6.2 10.600a6.2 6.2 0 0 1-12.4 0C5.8 10.5 8.4 7.4 12 3.200z'],
  ['선명도', [['선명도', step('sharpen', 0, 1.8, 2, '부드럽게', '선명하게')], ['질감', step('clarity', 0, 1.4, 2, '약하게', '강하게')], ['노이즈 제거', step('denoise', 0, 1.5, 2, '약하게', '강하게')], ['필름 입자', step('grain', 0, 1, 0, '없음', '강하게')]], 'M12 4 21 19.500H3zM12 4v15.5'],
  ['배경', [['배경 흐림', step('blur', 0, 1, 0, '없음', '강하게')], ['피사체 밝기', step('subject', 0, 1.5, 2, '약하게', '밝게')], ['비네팅', step('vignette', -1, 1, 0.6, '밝게', '어둡게')]], 'M12 9.500m-3.5 0a3.5 3.5 0 1 0 7 0a3.5 3.5 0 1 0-7 0M5 20c.6-3.8 3.3-5.8 7-5.800s6.4 2 7 5.8'],
  ['구도', [['추천', 'frames'], ['비율', 'shapes'], ['수평', step('angle', -15, 15, 8, '왼쪽', '오른쪽')], ['원근', step('upright', -20, 20, 14, '아래', '위')], ['회전', 'turns']], 'M6.5 2.500v15h15M2.5 6.500h15v15'],
];
const at = TABS.map(() => 0); // chosen line of every tab
let tab = 0;
const now = () => TABS[tab][1][at[tab]][1];
const isShape = () => now() === 'shapes';
const isLoupe = () => TABS[tab][0] === '선명도';

/** three points of a scale: left end, middle, right end */
function scale(c) {
  const m = c.key === 'mix' ? 1 : (cur.auto[c.key] ?? 0);
  return c.reach ? [Math.max(c.lo, m - c.reach), m, Math.min(c.hi, m + c.reach)] : [c.lo, (c.lo + c.hi) / 2, c.hi];
}
const valueAt = (c, t) => {
  const [a, m, b] = scale(c);
  return t < 0.5 ? a + (m - a) * t * 2 : m + (b - m) * (t - 0.5) * 2;
};
const placeOf = (c, v) => {
  const [a, m, b] = scale(c);
  return clamp(v < m ? ((v - a) / (m - a || 1)) / 2 : 0.5 + (v - m) / (b - m || 1) / 2, 0, 1);
};

/* ---------- photos ---------- */

const items = [];
let cur = null, loaded = null, lensHeld = false, lensReady = false, lensBusy = false;

// 'mix' runs from the photo as it was (0) through the suggestion (1) to a stronger look (1.5)
function params(i, extra) {
  const p = { ...NEUTRAL, ...i.auto, ...i.over, ...extra }, m = p.mix ?? 1;
  delete p.mix;
  if (m !== 1) for (const k of Object.keys(NEUTRAL)) if (!PLACE.includes(k) && !['look', 'blur', 'grain', 'glow', 'sheen'].includes(k)) p[k] *= k === 'lookAmount' ? m : Math.min(m, 1 + (m - 1) * 0.4);
  p.lookAmount = Math.min(1.5, p.lookAmount);
  return p;
}
const RANGE = Object.fromEntries(TABS.flatMap(([, l]) => l.map(([, c]) => c)).filter((c) => c.key && c.key !== 'mix').map((c) => [c.key, [c.lo, c.hi]]));
const part = (o, place) => Object.fromEntries(Object.entries(o).filter(([k]) => PLACE.includes(k) === place));
/** what was changed, counted from what the photo was given by itself, so that it suits other photos too */
const styleOf = (i) => Object.fromEntries(Object.entries(part(i.over, false)).map(([k, v]) => [k, k in RANGE ? v - i.auto[k] : v]));
const wear = (i, style) => ({ ...part(i.over, true), ...Object.fromEntries(Object.entries(style).map(([k, v]) => [k, k in RANGE ? clamp(v + i.auto[k], ...RANGE[k]) : v])) });
const shown = (i) => (isShape() ? { ...params(i), ...FULL } : params(i));

function add(files) {
  const list = [...files].filter((f) => f.type.startsWith('image/') || /\.(jpe?g|png|webp|avif|hei[cf])$/i.test(f.name));
  if (!list.length) return;
  const many = items.length > 0;
  const fresh = list.map((file) => ({ file, over: {}, past: [], next: [], auto: null, out: false }));
  items.push(...fresh);
  if (items.length > 1 || many) go('sheet');
  else (cur = fresh[0]), go('desk');
}

async function open(i) {
  if (loaded === i) return;
  loaded = null;
  lensReady = false;
  const r = await call('open', { file: i.file, turn: i.over.turn ?? 0 });
  Object.assign(i, { auto: r.auto, facts: r.facts, shapes: {} });
  if (i.style) (i.over = wear(i, i.style)), (i.style = null);
  loaded = i;
  if (frameAll && items.length > 1) await compose(i); // a single photo says so and can be taken back
  if (r.reduced) tell('메모리에 맞춰 크기를 줄여 열었습니다.');
}

/** best frame, in another shape where that is clearly better, taken only where the gain is clear; the photo itself is never changed */
let frameAll = true;
async function compose(i) {
  if (i.framed || 'shape' in i.over) return false;
  i.framed = true;
  const c = await call('framing', { params: params(i) });
  if (!c) return false;
  i.ratio = c.ratio;
  i.past.push(i.over);
  i.over = { ...i.over, ...cropOf(c), shape: 'auto' };
  return true;
}
const cropOf = ({ cropX0, cropY0, cropX1, cropY1 }) => ({ cropX0, cropY0, cropX1, cropY1 });

/* ---------- moving between screens ---------- */

let view = 'start';
function go(v, push = true) {
  view = root.dataset.view = v;
  $('start').hidden = v !== 'start';
  $('sheet').hidden = v !== 'sheet';
  $('desk').hidden = v !== 'desk';
  $('back').lastChild.textContent = v === 'desk' && items.length > 1 ? '전체' : '처음';
  $('count').textContent = v === 'desk' && items.length > 1 ? `${items.indexOf(cur) + 1} / ${items.length}` : '';
  $('save').textContent = '저장';
  if (push) try { history.pushState(v, ''); } catch {}
  if (v === 'start') leave();
  if (v === 'sheet') sheet();
  if (v === 'desk') show();
}
addEventListener('popstate', ({ state }) => {
  if ($('keep').open) $('keep').close();
  const v = state === 'desk' && !cur ? 'start' : state && items.length ? state : 'start';
  if (v !== view) go(v, false);
});
let sure = 0, rolling = 0;
$('home').onclick = () => {
  if (view === 'desk' && items.length > 1) return go('sheet');
  if (view !== 'start' && dirty && Date.now() - sure > 3000) {
    sure = Date.now();
    return view === 'desk' ? tell('한 번 더 누르면 편집한 내용이 지워집니다.') : ($('count').textContent = '한 번 더 누르면 처음으로');
  }
  go('start');
};
function leave() {
  // ending the worker releases every byte of the photos it held
  round++;
  worker?.terminate();
  for (const w of wait.values()) w.no(new Error('empty'));
  wait.clear();
  ready = loaded = cur = null;
  dirty = false;
  tab = 0;
  at.fill(0);
  lensHeld = lensReady = lensBusy = false;
  items.length = 0;
  for (const c of [$('old'), $('now')]) c.width = c.height = 0;
  $('strip').replaceChildren();
  $('rolls').replaceChildren();
  engine().catch(() => {});
}

/* ---------- several photos ---------- */

function put(c, r) {
  c.width = r.width;
  c.height = r.height;
  c.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(r.data.buffer), r.width, r.height), 0, 0);
}
function count() {
  const n = items.filter((i) => !i.out).length;
  $('save').textContent = n ? `${n}장 저장` : '저장';
  $('save').disabled = !n;
}
$('frameall').firstElementChild.onchange = (e) => {
  wide(e.target.checked);
  for (const i of items) {
    if (frameAll) i.framed = false;
    else if (i.over.shape === 'auto') i.over = Object.fromEntries(Object.entries(i.over).filter(([k]) => k !== 'shape' && !(k in FULL)));
    if (loaded === i) loaded = null;
    if (!i.failed) i.done = false;
  }
  sheet();
};
async function sheet() {
  const me = ++rolling;
  $('rolls').replaceChildren(...items.map((i, n) => {
    i.small ??= h('canvas', { width: 3, height: 2 });
    const tick = h('input', { type: 'checkbox', checked: !i.out, ariaLabel: `${n + 1}번 사진 저장`, onchange: () => ((i.out = !tick.checked), f.classList.toggle('gone', i.out), count()) });
    const f = h('figure', { className: i.out ? 'gone' : '' }, h('button', { className: 'open', type: 'button', ariaLabel: `${n + 1}번 사진 편집`, onclick: () => ((cur = i), go('desk')) }, i.small), h('label', {}, tick, h('span')));
    return f;
  }));
  count();
  // the untouched photos first, their developed versions as they get ready
  for (const i of items) {
    if (view !== 'sheet') return;
    if (i.done || i.small.width > 3) continue;
    const b = await createImageBitmap(i.file, { resizeWidth: 360, resizeQuality: 'medium' }).catch(() => null);
    if (b && !i.done) Object.assign(i.small, { width: b.width, height: b.height }).getContext('2d').drawImage(b, 0, 0);
    b?.close();
  }
  for (const [n, i] of items.entries()) {
    if (view !== 'sheet' || me !== rolling) return;
    if (i.done) continue;
    try {
      await engine();
      const r = await lane(async () => {
        if (view !== 'sheet' || !items.includes(i)) return;
        await open(i);
        return call('render', { params: params(i), edge: 360, format: 'rgba' });
      });
      if (r) put(i.small, r), (i.done = true);
    } catch (e) {
      i.done = i.out = i.failed = true;
      const f = $('rolls').children[n];
      if (f) f.className = 'gone', f.querySelector('label').replaceWith(h('p', { textContent: why(e) }));
      count();
    }
  }
}

/* ---------- one photo ---------- */

const stage = $('stage'), print = $('print');
let shot = { w: 3, h: 2 }, base = '', compare = false, gesture = false;
const zoom = { k: 1, x: 0, y: 0 };

async function show(again = false) {
  const i = cur;
  Object.assign(zoom, { k: 1, x: 0, y: 0 });
  setCompare(false);
  base = '';
  $('loupe').hidden = true;
  $('marks').replaceChildren();
  $('strip').replaceChildren();
  $('ends').replaceChildren();
  tabs();
  buttons();
  if (!again) {
    $('now').className = 'wet';
    // the photo itself is on the table at once
    const b = await createImageBitmap(i.file, { resizeWidth: 1200, resizeQuality: 'medium' }).catch(() => null);
    if (cur !== i || view !== 'desk') return;
    if (b) Object.assign($('old'), { width: b.width, height: b.height }).getContext('2d').drawImage(b, 0, 0), size(b.width, b.height);
  }
  tell('보정 중', 0);
  try {
    await engine();
    await lane(() => cur === i && open(i));
    if (cur !== i || view !== 'desk') return;
    await paint();
    if (cur !== i || view !== 'desk') return;
    tell('');
    $('now').className = again || calm ? '' : 'up';
    buttons();
    strip();
    const stood = !again && !i.over.turn && i.facts.turned > 1;
    const framed = items.length === 1 && !again && frameAll && (await lane(() => cur === i && loaded === i && !Object.keys(i.over).length && compose(i)));
    if ((framed || stood) && cur === i && view === 'desk') {
      if (framed) {
        buttons();
        await paint();
        strip(true);
      }
      tell(stood ? (framed ? '사진을 바로 세우고 구도를 맞췄습니다.' : '사진을 바로 세웠습니다.') : i.ratio ? '구도와 비율을 맞췄습니다.' : '구도를 맞췄습니다.', 8000);
      $('say').append(h('button', { type: 'button', textContent: '되돌리기', onclick: () => {
        if (stood) {
          i.past.push(i.over);
          i.over = { turn: 1 };
          loaded = null;
          tell('');
          return show(true);
        }
        // taken back twice: this person frames by hand
        had('wide') ? wide(false) : keepIn('wide');
        travel('past', 'next');
        tell('');
      } }));
    }
  } catch (e) {
    if (cur === i && view === 'desk') tell(why(e), 0);
  }
}
const had = (k) => { try { return localStorage.getItem(k); } catch {} };
const keepIn = (k, v = 1) => { try { localStorage.setItem(k, v); } catch {} };
const wide = (on) => (keepIn('wide', on ? '' : 2), ($('frameall').firstElementChild.checked = frameAll = on));
$('frameall').firstElementChild.checked = frameAll = had('wide') !== '2';

let sayTimer;
function tell(text, ms = 4000) {
  $('say').textContent = text;
  clearTimeout(sayTimer);
  if (text && ms) sayTimer = setTimeout(() => ($('say').textContent = ''), ms);
}

function size(w = shot.w, ht = shot.h) {
  shot = { w, h: ht };
  const W = stage.clientWidth - 36, H = stage.clientHeight - 36, k = Math.min(W / w, H / ht);
  print.style.width = `${Math.round(w * k)}px`;
  print.style.height = `${Math.round(ht * k)}px`;
  place();
  marks();
}
const place = () => {
  print.style.transform = `translate(-50%,-50%) translate(${zoom.x}px,${zoom.y}px) scale(${zoom.k})`;
};
new ResizeObserver(() => view === 'desk' && (size(), stripMark())).observe(stage);

const want = () => {
  const d = Math.max(print.clientWidth, print.clientHeight) * Math.min(devicePixelRatio, 2.5) * zoom.k;
  if (gesture) return 800;
  return zoom.k > 1.05 ? Math.min(4096, Math.ceil(d / 512) * 512) : clamp(Math.ceil(d / 200) * 200, 600, 1800);
};
let queued = null;
function paint() {
  return (queued ??= lane(async () => {
    queued = null;
    const i = cur;
    if (!i || loaded !== i || view !== 'desk') return;
    const p = shown(i), edge = want();
    if (p.blur > 0 && !lensReady) {
      if (lensHeld) lensReady = await call('lens', {});
      else if (!i.facts.subjectTrust) p.blur = 0;
    }
    const r = await call('render', { params: p, edge, format: 'rgba' });
    if (cur !== i) return;
    i.map = r.map;
    put($('now'), r);
    size(r.width, r.height);
    const key = [p.angle, p.upright, p.cropX0, p.cropY0, p.cropX1, p.cropY1, i.over.turn, items.indexOf(i)].join();
    if (!gesture && (key + edge !== base) || key !== base.slice(0, key.length)) {
      put($('old'), await call('render', { params: p, edge, format: 'original' }));
      base = key + edge;
    }
    if (!gesture) thumb(i);
    peek();
  }));
}
function thumb(i) {
  if (items.length < 2 || !i.small) return;
  if (isShape()) return void (i.done = false); // the whole photo is on the table while it is being cropped
  const c = $('now'), k = 360 / Math.max(c.width, c.height);
  Object.assign(i.small, { width: Math.round(c.width * k), height: Math.round(c.height * k) }).getContext('2d').drawImage(c, 0, 0, i.small.width, i.small.height);
}

/* ---------- changing things ---------- */

let dirty = false; // edits that were not saved yet
addEventListener('beforeunload', (e) => dirty && items.length && e.preventDefault());

function edit(patch, once = true) {
  dirty = true;
  if (!gesture) {
    cur.past.push(cur.over);
    if (cur.past.length > 80) cur.past.shift();
    cur.next = [];
  }
  gesture = !once;
  cur.over = { ...cur.over, ...patch };
  buttons();
  return paint();
}
function settle() {
  if (!gesture) return;
  gesture = false;
  paint();
  strip(true);
  offer();
}
function travel(from, to) {
  if (!cur?.[from].length) return;
  const was = cur.over.turn;
  cur[to].push(cur.over);
  cur.over = cur[from].pop();
  gesture = false;
  buttons();
  if (cur.over.turn !== was) return (loaded = null), show(true);
  paint();
  strip(true);
}
$('undo').onclick = () => travel('past', 'next');
$('redo').onclick = () => travel('next', 'past');
function buttons() {
  $('undo').disabled = !cur?.past.length;
  $('redo').disabled = !cur?.next.length;
  $('orig').disabled = view === 'desk' && !cur?.auto;
  if (view === 'desk') $('save').disabled = !cur?.auto;
}
function setCompare(on) {
  compare = on;
  print.classList.toggle('orig', on);
  $('orig').ariaPressed = on;
}
let pressed = 0;
$('orig').onpointerdown = () => ((pressed = Date.now()), compare || setCompare(true));
$('orig').onpointerup = $('orig').onpointercancel = () => {
  if (Date.now() - pressed > 350) setCompare(false), (pressed = -1);
};
$('orig').onclick = (e) => {
  // a short press keeps the original on until the next one, a long press lets go of it
  if (!e.detail) setCompare(!compare);
  else if (pressed > 0 && $('orig').dataset.on === '1') setCompare(false);
  $('orig').dataset.on = compare ? '1' : '0';
};

/* ---------- tools ---------- */

const icon = (d) => {
  const s = document.createElementNS(NS, 'svg'), p = document.createElementNS(NS, 'path');
  s.setAttribute('viewBox', '0 0 24 24');
  p.setAttribute('d', d);
  s.append(p);
  return s;
};
function press(box, n) {
  [...box.children].forEach((b, k) => b.className !== 'last' && (b.ariaPressed = k === n));
}
function pickTool(t, n) {
  if (tab === t && at[t] === n) return;
  const was = isShape();
  if (tab !== t) setCompare(false);
  tab = t;
  at[t] = n;
  tabs();
  if (was !== isShape()) paint();
  strip();
}
function tabs() {
  if (!$('tabs').children.length) $('tabs').append(...TABS.map(([name, , d], t) => h('button', { type: 'button', onclick: () => pickTool(t, at[t]) }, icon(d), name)));
  press($('tabs'), tab);
  const list = TABS[tab][1], box = $('subs');
  if (box.dataset.tab !== String(tab)) {
    box.dataset.tab = tab;
    box.replaceChildren(...list.map(([name], n) => h('button', { type: 'button', textContent: name, onclick: () => pickTool(tab, n) })), h('button', { type: 'button', className: 'last', textContent: '초기화', onclick: reset }));
  }
  press(box, at[tab]);
}
function reset() {
  if (!cur?.auto) return;
  const { turn } = cur.over;
  edit({});
  cur.over = turn ? { turn } : {};
  paint();
  strip(true);
  tell('초기화했습니다.');
}
function spread() {
  const style = styleOf(cur);
  for (const i of items) if (i !== cur) {
    i.past.push(i.over);
    i.next = [];
    if (i.auto) i.over = wear(i, style);
    else i.style = style;
    i.done = false;
  }
  tell('모든 사진에 적용했습니다.');
}
function offer() {
  if (items.length < 2 || !Object.keys(cur.over).some((k) => !PLACE.includes(k))) return;
  tell('', 0);
  $('say').append(h('button', { type: 'button', textContent: '모든 사진에 적용', onclick: spread }));
}

let run = 0;
const small = () => Math.min(400, Math.round(parseFloat(getComputedStyle($('strip')).getPropertyValue('--px') || 128) * 1.5 * Math.min(devicePixelRatio, 2)));
/** fills the strip with previews of this very photo; `keep` redraws them in place */
async function strip(keep = false) {
  const me = ++run, i = cur, c = now(), box = $('strip'), still = () => me === run && cur === i && loaded === i && view === 'desk';
  $('loupe').hidden = !isLoupe() || !loaded;
  marks();
  peek();
  if (!i?.auto) return;
  if (c.key === 'blur' && !lensHeld) return ask();
  if (c === 'mine') return saved(still);
  const old = keep ? [...box.children] : [];
  const cell = (n, name, extra, role) => {
    const had = old[n];
    if (had?.tagName !== 'BUTTON') had?.remove();
    const cv = had?.querySelector('canvas') ?? h('canvas', { width: Math.round(120 * (shot.w / shot.h)), height: 120 });
    return { name, extra, cv, el: had ?? h('button', { type: 'button', ariaLabel: role ?? name }, cv, h('small', { textContent: name })) };
  };
  let list;
  if (c === 'looks') list = order(i).map(([k, name, tip], n) => ({ ...cell(n, name, { look: k }), k, tip }));
  else if (c === 'frames') list = [['whole', '원본'], ...['f0', 'f1', 'f2'].map((k, n) => [k, `추천 ${n + 1}`])].map(([k, name], n) => ({ ...cell(n, name, null), k }));
  else if (c === 'turns') list = [['left', '왼쪽 회전'], ['right', '오른쪽 회전'], ['flip', '좌우 반전']].map(([k, name], n) => ({ ...cell(n, name, {}), k }));
  else if (c === 'shapes') list = SHAPES.map(([k, name, r], n) => ({ ...cell(n, name, null), k, r }));
  else list = [0, 1, 2, 3, 4].map((n) => cell(n, '', { [c.key]: valueAt(c, n / 4) }, [c.less, `${c.less} 조금`, c.reach ? '자동' : '중간', `${c.more} 조금`, c.more][n]));
  const steps = !!c.key;
  box.className = steps ? 'steps' : c === 'looks' ? 'looks' : 'free';
  for (const [n, l] of list.entries()) {
    l.el.classList.toggle('tip', !!l.tip);
    l.el.classList.toggle('plus', l.k === LIKE && !i.over.like);
    l.el.onclick = () => (steps ? (edit({ [c.key]: valueAt(c, n / 4) }), stripMark(), strip(true), offer()) : choose(c, l, n));
  }
  if (!keep || box.children.length < list.length) {
    box.replaceChildren(...list.map((l) => l.el));
    box.scrollLeft = 0;
    const r = steps && h('input', { type: 'range', id: 'level', min: 0, max: 1, step: 0.02, ariaLabel: TABS[tab][1][at[tab]][0], onpointerdown: () => (r.drag = true), onpointerup: () => (r.drag = false), oninput: () => {
      if (r.drag && Math.abs(r.value - 0.5) < 0.025) r.value = 0.5; // rests on the middle under a finger, not under the arrow keys
      edit({ [c.key]: valueAt(c, +r.value) }, false);
      stripMark();
    }, onchange: settle });
    $('ends').className = c.reach ? 'mid' : '';
    $('ends').replaceChildren(...(steps ? [h('span', { textContent: c.less }), r, h('span', { textContent: c.more })] : []));
  }
  stripMark(!keep);
  if (c === 'frames' && !(await frames(i, still, list, box))) return;
  for (const l of list) {
    try {
      if (l.k === LIKE && !i.over.like) continue;
      if (c === 'turns') { spin(l); continue; }
      const r = await lane(async () => {
        if (!still()) return;
        let extra = l.extra;
        if (c === 'shapes' || c === 'frames') extra = l.crop = await shapeOf(i, l);
        if (c.key === 'blur' && !lensReady) lensReady = await call('lens', {});
        const p = params(i, extra);
        return call('render', { params: isLoupe() ? { ...p, ...patch(p, 260) } : p, edge: isLoupe() ? 260 : small(), format: 'rgba' });
      });
      if (!r) return;
      put(l.cv, r);
      if (l === list[0]) stripMark();
    } catch { return; }
  }
  stripMark();
}
/** filters in the order shown: the ones that suit this photo come first */
function order(i) {
  i.tips ??= suits($('now'));
  const [first, like, ...rest] = LOOKS, tip = i.tips.map((k) => rest.find((l) => l[0] === k));
  return [first, like, ...tip.map((l) => [...l, true]), ...rest.filter((l) => !tip.includes(l))];
}
/** what the photo is made of decides which filters suit it: night, water and sky, leaves, warm light, little colour */
function suits(from) {
  const n = 48, x = new OffscreenCanvas(n, n).getContext('2d', { willReadFrequently: true });
  try { x.drawImage(from, 0, 0, n, n); } catch { return []; }
  const d = x.getImageData(0, 0, n, n).data, s = { l: 0, c: 0, blue: 0, green: 0, warm: 0 }, lin = (v) => (v / 255) ** 2.2;
  for (let k = 0; k < d.length; k += 4) {
    const [r, g, b] = [lin(d[k]), lin(d[k + 1]), lin(d[k + 2])];
    const L = Math.cbrt(0.412 * r + 0.536 * g + 0.051 * b), M = Math.cbrt(0.212 * r + 0.681 * g + 0.107 * b), T = Math.cbrt(0.088 * r + 0.282 * g + 0.63 * b);
    const u = 1.978 * L - 2.429 * M + 0.451 * T, v = 0.026 * L + 0.783 * M - 0.809 * T, c = Math.hypot(u, v), q = (Math.atan2(v, u) * 180) / Math.PI;
    s.l += 0.21 * L + 0.794 * M - 0.004 * T;
    s.c += c;
    if (c > 0.035) q > 98 && q < 168 ? s.green++ : q > -140 && q < -75 ? s.blue++ : q > 10 && q <= 98 && s.warm++;
  }
  for (const k in s) s[k] /= n * n;
  const up = (v, a, b) => clamp((v - a) / (b - a), 0, 1), night = 1 - up(s.l, 0.28, 0.42), day = 1 - night, bright = up(s.l, 0.55, 0.72);
  const w = {
    15: 1.3 * night * up(s.c, 0.03, 0.07), 4: 0.9 * night + 0.25, 8: 0.7 * night * (1 - up(s.c, 0.03, 0.08)), 11: 0.55 * night + 0.5 * day * up(s.blue, 0.2, 0.5) * (1 - bright),
    14: 1.1 * day * up(s.green, 0.2, 0.5) * (1 - bright), 2: day * (0.5 * up(s.green, 0.2, 0.5) + 0.55 * bright), 10: 1.0 * day * up(s.blue, 0.15, 0.45), 6: 0.6 * day * up(s.blue, 0.1, 0.4),
    5: day * up(s.warm, 0.25, 0.6) * (0.9 - 0.4 * bright), 12: 0.6 * day * up(s.warm, 0.3, 0.7), 3: 0.55 * day, 13: 0.9 * day * bright * up(s.c, 0.02, 0.05),
    7: day * (1 - up(s.c, 0.02, 0.045)), 9: 0.45 * day * (1 - up(s.c, 0.05, 0.1)),
  };
  return Object.keys(w).map(Number).sort((a, b) => w[b] - w[a]).slice(0, 3);
}
$('ref').onchange = async (e) => {
  const file = e.target.files[0], i = cur;
  e.target.value = '';
  if (!file || !i?.auto) return;
  tell('분위기를 읽는 중', 0);
  try {
    const like = await lane(() => call('measure', { file }));
    if (cur !== i || view !== 'desk') return;
    tell('');
    edit({ look: LIKE, like });
    strip(true);
    offer();
  } catch (x) {
    tell(why(x));
  }
};

// filters the person has made: kept on this device only
const mine = () => { try { return JSON.parse(localStorage.getItem('mine')) ?? []; } catch { return []; } };
const store = (l) => { try { localStorage.setItem('mine', JSON.stringify(l)); } catch { tell('저장하지 못했습니다.'); } };
async function saved(still) {
  const box = $('strip'), list = mine(), i = cur, any = Object.keys(part(i.over, false)).length;
  box.className = list.length ? 'free looks' : 'free';
  $('ends').replaceChildren();
  const cells = list.map((style, n) => {
    const cv = h('canvas', { width: Math.round(120 * (shot.w / shot.h)), height: 120 });
    return { style, cv, el: h('button', { type: 'button', onclick: () => {
      edit({});
      cur.over = wear(cur, style);
      paint();
      offer();
      if (!$('say').firstElementChild) tell('', 0);
      $('say').append(h('button', { type: 'button', textContent: '필터 삭제', onclick: () => (store(mine().filter((_, k) => k !== n)), tell('삭제했습니다.'), strip()) }));
    } }, cv, h('small', { textContent: `내 필터 ${n + 1}` })) };
  });
  const add = h('button', { type: 'button', disabled: !any, onclick: () => (store([...list, styleOf(cur)].slice(-12)), strip(), tell('저장했습니다.')) }, any ? '현재 설정 저장' : '저장할 변경 사항 없음');
  box.replaceChildren(...cells.map((c) => c.el), h('div', { id: 'ask' }, ...(list.length ? [] : [h('p', { textContent: '자주 쓰는 설정을 필터로 저장합니다.' })]), add));
  box.scrollLeft = 0;
  for (const c of cells) {
    const r = await lane(() => still() && call('render', { params: params({ ...i, over: wear(i, c.style) }), edge: small(), format: 'rgba' })).catch(() => null);
    if (!r) return;
    put(c.cv, r);
  }
}
function spin({ cv, k }) {
  const s = $('now'), side = k !== 'flip', e = 240 / Math.max(s.width, s.height), [w, ht] = [s.width * e, s.height * e];
  Object.assign(cv, side ? { width: ht, height: w } : { width: w, height: ht });
  const x = cv.getContext('2d');
  x.translate(cv.width / 2, cv.height / 2);
  if (side) x.rotate(k === 'left' ? -Math.PI / 2 : Math.PI / 2);
  else x.scale(-1, 1);
  x.drawImage(s, -w / 2, -ht / 2, w, ht);
}
/** finds the frames worth showing; false when there is nothing left to draw */
async function frames(i, still, list, box) {
  const p = params(i), key = ['f', p.angle, p.upright].join();
  try { i.shapes[key] ??= await lane(() => still() && call('frames', { params: { ...p, ...FULL } })); } catch { return false; }
  const f = i.shapes[key];
  if (!still() || !f) return delete i.shapes[key], false;
  i.frames = f.map(cropOf);
  for (const l of list.splice(1 + f.length)) l.el.remove();
  if (!f.length) box.append(h('p', { className: 'note', textContent: '지금 구도가 가장 좋습니다.' }));
  return true;
}
async function shapeOf(i, { k, r }) {
  if (r === null || k === 'whole') return FULL;
  if (/^f\d$/.test(k)) return i.frames?.[k[1]] ?? FULL;
  const p = params(i), key = [k, p.angle, p.upright].join();
  return cropOf((i.shapes[key] ??= await call('compose', { params: p, ratio: r })) ?? FULL);
}
async function choose(c, l, n) {
  if (l.k === LIKE && (!cur.over.like || cur.over.look === LIKE)) return $('ref').click();
  if (c === 'looks') edit({ look: l.k }), offer();
  else if (c === 'turns') {
    edit({ ...Object.fromEntries(PLACE.map((k) => [k, undefined])), turn: TURNS[l.k][(cur.over.turn ?? cur.facts.turned) - 1] });
    for (const k of PLACE) if (cur.over[k] === undefined) delete cur.over[k];
    loaded = null;
    return show(true);
  } else {
    const i = cur, crop = l.crop ?? (await lane(() => shapeOf(i, l)));
    if (cur !== i) return;
    edit({ ...crop, shape: l.k });
  }
  stripMark(true, n);
}

/** outlines the chosen preview and sets the slider */
function stripMark(move = false) {
  const box = $('strip'), c = now();
  if (!cur?.auto || c === 'turns' || c === 'mine' || !box.children.length) return;
  const cells = [...box.children].filter((e) => e.querySelector('canvas'));
  let n;
  if (c === 'looks') n = order(cur).findIndex(([k]) => k === params(cur).look);
  else if (c === 'frames') n = cur.over.shape === 'auto' ? (cur.frames ?? []).findIndex((f) => Math.abs(f.cropX0 - cur.over.cropX0) + Math.abs(f.cropY1 - cur.over.cropY1) < 0.02) + 1 || -1 : ['whole', 'f0', 'f1', 'f2'].indexOf(cur.over.shape ?? 'whole');
  else if (c === 'shapes') n = SHAPES.findIndex(([k, , r]) => (cur.over.shape === 'auto' ? cur.ratio && Math.abs(r - cur.ratio) < 0.01 : k === (cur.over.shape ?? 'whole')));
  else {
    const t = placeOf(c, c.key === 'mix' ? (cur.over.mix ?? 1) : params(cur, { mix: 1 })[c.key]), r = $('level');
    n = Math.round(t * 4);
    if (r) {
      if (document.activeElement !== r || !gesture) r.value = t;
      r.style.setProperty('--t', r.value);
    }
    if (cells[4]) $('ends').style.width = `${cells[4].offsetLeft + cells[4].offsetWidth - cells[0].offsetLeft}px`;
  }
  cells.forEach((e, k) => (e.ariaPressed = k === n));
  if (move && !c.key) cells[n]?.scrollIntoView({ block: 'nearest', inline: 'center', behavior: calm ? 'auto' : 'smooth' });
}
$('strip').addEventListener('wheel', (e) => {
  if (!e.deltaX) $('strip').scrollLeft += e.deltaY;
}, { passive: true });

function ask() {
  const bar = h('p', { textContent: '배경 흐림 기능을 추가합니다. (24MB, 처음 한 번)' });
  const b = h('button', { type: 'button', textContent: lensBusy ? '받는 중' : '다운로드', disabled: lensBusy });
  b.onclick = async () => {
    lensBusy = true;
    b.disabled = true;
    try {
      const depth = await get(`depth-d65460c3.${PACK}`, (n) => (b.textContent = `${Math.min(99, Math.round(n / (PACK === 'txt' ? 328000 : 246000)))}%`));
      b.textContent = '준비 중';
      const i = cur;
      lensReady = await lane(() => call('lens', { depth }, [depth]));
      lensHeld = true;
      keepIn('lens');
      lensBusy = false;
      if (cur === i && now().key === 'blur') strip(), tell('초점을 맞출 곳을 누르세요.');
    } catch (e) {
      lensBusy = false;
      b.disabled = false;
      b.textContent = '다시 시도';
      bar.textContent = why(e);
    }
  };
  $('strip').className = 'free';
  $('strip').replaceChildren(h('div', { id: 'ask' }, bar, b));
  $('ends').replaceChildren();
  if (had('lens') && !lensBusy) b.click(); // downloaded on an earlier visit
}

/* ---------- on the photo ---------- */

const put3 = (m, x, y) => {
  const z = m[6] * x + m[7] * y + m[8];
  return [(m[0] * x + m[1] * y + m[2]) / z, (m[3] * x + m[4] * y + m[5]) / z];
};
const back3 = ([a, b, c, d, e, f, g, i, k], x, y) => put3([e * k - f * i, c * i - b * k, b * f - c * e, f * g - d * k, a * k - c * g, c * d - a * f, d * i - e * g, b * g - a * i, a * e - b * d], x, y);
const unit = (e) => {
  const r = print.getBoundingClientRect();
  return [clamp((e.clientX - r.left) / r.width, 0, 1), clamp((e.clientY - r.top) / r.height, 0, 1)];
};

function marks() {
  const m = $('marks'), W = print.clientWidth, H = print.clientHeight;
  m.setAttribute('viewBox', `0 0 ${W || 1} ${H || 1}`);
  m.replaceChildren();
  if (!cur?.auto || view !== 'desk') return;
  const p = params(cur), path = (d, cls) => {
    const e = document.createElementNS(NS, 'path');
    e.setAttribute('d', d);
    if (cls) e.setAttribute('class', cls);
    m.append(e);
  };
  if (isShape()) {
    const [a, b, c, d] = [p.cropX0 * W, p.cropY0 * H, p.cropX1 * W, p.cropY1 * H], [w, ht] = [c - a, d - b], L = Math.min(22, w / 3, ht / 3);
    path(`M-6 -6H${W + 6}V${H + 6}H-6ZM${a} ${b}V${d}H${c}V${b}Z`, 'veil');
    m.lastChild.setAttribute('fill-rule', 'evenodd');
    path([1, 2].map((k) => `M${a + (w * k) / 3} ${b}v${ht}M${a} ${b + (ht * k) / 3}h${w}`).join(''), 'grid');
    path(`M${a} ${b}h${w}v${ht}h${-w}Z`, 'edge');
    path([[a, b, 1, 1], [c, b, -1, 1], [c, d, -1, -1], [a, d, 1, -1]].map(([x, y, u, v]) => `M${x + u * L} ${y}H${x}V${y + v * L}`).join(''), 'grips');
  }
  if (now().key === 'blur' && lensHeld && cur.map) {
    const f = p.focusX >= 0 ? [p.focusX, p.focusY] : [cur.facts.focusX, cur.facts.focusY], [x, y] = back3(cur.map, ...f);
    if (x > 0 && y > 0 && x < 1 && y < 1) path(`M${x * W - 24} ${y * H}a24 24 0 1 0 48 0a24 24 0 1 0-48 0`, 'ring');
  }
}

// loupe: the photo at its real size
const glass = { x: 0.5, y: 0.5, set: null };
/** crop of n x n photo pixels round the loupe */
function patch(p, n) {
  const m = cur.map, [W, H] = [cur.facts.width, cur.facts.height];
  const len = (a, b) => Math.hypot((a[0] - b[0]) * W, (a[1] - b[1]) * H);
  const fw = len(put3(m, 0, 0.5), put3(m, 1, 0.5)), fh = len(put3(m, 0.5, 0), put3(m, 0.5, 1)), k = Math.min(n, fw, fh);
  const [u, v] = [k / fw, k / fh], x = clamp(glass.x - u / 2, 0, 1 - u), y = clamp(glass.y - v / 2, 0, 1 - v);
  const [cw, ch] = [p.cropX1 - p.cropX0, p.cropY1 - p.cropY0];
  return { cropX0: p.cropX0 + x * cw, cropY0: p.cropY0 + y * ch, cropX1: p.cropX0 + (x + u) * cw, cropY1: p.cropY0 + (y + v) * ch };
}
let peeking = false, peekAgain = false;
async function peek() {
  const l = $('loupe');
  if (l.hidden || !cur?.map || loaded !== cur || zoom.k > 1.05) return;
  if (glass.set !== cur) Object.assign(glass, { set: cur, x: 0.5, y: 0.5 }, (([x, y]) => (x > 0.1 && x < 0.9 && y > 0.1 && y < 0.9 ? { x, y } : {}))(back3(cur.map, cur.facts.focusX, cur.facts.focusY)));
  Object.assign(l.style, { left: `${glass.x * 100}%`, top: `${glass.y * 100}%` });
  if (peeking) return void (peekAgain = true);
  peeking = true;
  do {
    peekAgain = false;
    const i = cur, n = Math.round(l.clientWidth * Math.min(devicePixelRatio, 2));
    const r = await lane(() => {
      if (cur !== i || loaded !== i || l.hidden) return;
      const p = params(i);
      return call('render', { params: { ...p, ...patch(p, n) }, edge: n, format: compare ? 'original' : 'rgba' });
    }).catch(() => null);
    if (r && cur === i) put(l.firstElementChild, r);
  } while (peekAgain);
  peeking = false;
}

const fingers = new Map();
let act = null, lastTap = { t: 0 };
stage.onpointerdown = (e) => {
  if (!cur?.auto || loaded !== cur || e.button || e.target.closest('button')) return;
  stage.setPointerCapture(e.pointerId);
  fingers.set(e.pointerId, e);
  if (fingers.size === 2) return pinch();
  if (fingers.size > 2) return;
  const p = params(cur), [x, y] = unit(e);
  act = { e, x, y, p, moved: false, kind: zoom.k > 1.05 ? 'pan' : isShape() ? 'crop' : isLoupe() ? 'loupe' : 'hold', from: { ...zoom } };
  if (act.kind === 'hold') act.timer = setTimeout(() => act?.kind === 'hold' && !act.moved && ((act.held = true), setCompare(true)), 260);
  if (act.kind === 'crop') act.grip = grip(e, p);
  if (act.kind === 'loupe') (glass.x = x), (glass.y = y), peek();
};
stage.onpointermove = (e) => {
  if (!fingers.has(e.pointerId)) return;
  fingers.set(e.pointerId, e);
  if (act?.kind === 'pinch') return pinchMove();
  if (!act) return;
  const dx = e.clientX - act.e.clientX, dy = e.clientY - act.e.clientY;
  if (!act.moved && Math.hypot(dx, dy) < 7) return;
  act.moved = true;
  if (act.kind === 'loupe') {
    [glass.x, glass.y] = unit(e);
    peek();
  } else if (act.kind === 'pan') {
    Object.assign(zoom, { x: act.from.x + dx, y: act.from.y + dy });
    hold();
  } else if (act.kind === 'crop') crop(e);
};
stage.onpointerup = stage.onpointercancel = (e) => {
  if (!fingers.delete(e.pointerId)) return;
  const a = act;
  if (fingers.size) return;
  act = null;
  clearTimeout(a?.timer);
  if (a?.held) return setCompare(false);
  if (!a) return;
  if (a.kind === 'pinch') return zoom.k < 1.08 ? setZoom(1) : (paint(), undefined);
  if (a.kind === 'loupe') return strip(true);
  if (a.moved) return a.kind === 'crop' ? settle() : undefined;
  // a tap
  if (e.type === 'pointercancel') return;
  const again = Date.now() - lastTap.t < 320 && Math.hypot(e.clientX - lastTap.x, e.clientY - lastTap.y) < 30;
  lastTap = { t: again ? 0 : Date.now(), x: e.clientX, y: e.clientY };
  if (again && !isShape()) return setZoom(zoom.k > 1.05 ? 1 : 2.5, e);
  if (now().key === 'blur' && lensHeld) {
    const [fx, fy] = put3(cur.map, ...unit(e)).map((v) => clamp(v, 0, 1));
    edit({ focusX: fx, focusY: fy, ...(params(cur).blur ? {} : { blur: 0.5 }) });
    strip(true);
  }
};
stage.onwheel = (e) => {
  if (!cur?.auto || isShape()) return;
  e.preventDefault();
  setZoom(clamp(zoom.k * Math.exp(-e.deltaY / 400), 1, 6), e);
};

function hold() {
  const mx = Math.max(0, (print.clientWidth * zoom.k - stage.clientWidth) / 2 + 24), my = Math.max(0, (print.clientHeight * zoom.k - stage.clientHeight) / 2 + 24);
  zoom.x = clamp(zoom.x, -mx, mx);
  zoom.y = clamp(zoom.y, -my, my);
  place();
}
let zoomTimer;
function setZoom(k, e) {
  const r = stage.getBoundingClientRect(), [x, y] = e ? [e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2] : [0, 0], q = k / zoom.k;
  Object.assign(zoom, k <= 1.02 ? { k: 1, x: 0, y: 0 } : { k, x: x - (x - zoom.x) * q, y: y - (y - zoom.y) * q });
  hold();
  $('loupe').hidden = zoom.k > 1.05 || !isLoupe();
  clearTimeout(zoomTimer);
  zoomTimer = setTimeout(paint, 180);
}
function pinch() {
  if (gesture) settle();
  clearTimeout(act?.timer);
  setCompare(false);
  if (isShape()) return (act = null);
  const [a, b] = [...fingers.values()];
  act = { kind: 'pinch', d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY), mx: (a.clientX + b.clientX) / 2, my: (a.clientY + b.clientY) / 2, from: { ...zoom } };
  $('loupe').hidden = true;
}
function pinchMove() {
  const [a, b] = [...fingers.values()];
  if (!b) return;
  const r = stage.getBoundingClientRect(), k = clamp((act.from.k * Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)) / act.d, 0.8, 6), q = k / act.from.k;
  const [x, y] = [act.mx - r.left - r.width / 2, act.my - r.top - r.height / 2], [nx, ny] = [(a.clientX + b.clientX) / 2 - act.mx, (a.clientY + b.clientY) / 2 - act.my];
  Object.assign(zoom, { k, x: x - (x - act.from.x) * q + nx, y: y - (y - act.from.y) * q + ny });
  hold();
}

function grip(e, p) {
  const r = print.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top, t = 30;
  const side = (v, a, b) => (Math.abs(v - a) < t && Math.abs(v - a) <= Math.abs(v - b) ? -1 : Math.abs(v - b) < t ? 1 : 0);
  return [side(x, p.cropX0 * r.width, p.cropX1 * r.width), side(y, p.cropY0 * r.height, p.cropY1 * r.height)];
}
function crop(e) {
  const { p, grip: [sx, sy], x, y } = act, [u, v] = unit(e), [dx, dy] = [u - x, v - y];
  let { cropX0: a, cropY0: b, cropX1: c, cropY1: d } = p, w = c - a, ht = d - b;
  if (!sx && !sy) {
    a = clamp(a + dx, 0, 1 - w);
    b = clamp(b + dy, 0, 1 - ht);
    return edit({ cropX0: a, cropY0: b, cropX1: a + w, cropY1: b + ht }, false);
  }
  const lock = SHAPES.find(([k]) => k === (cur.over.shape ?? 'free'))?.[2], q = lock > 0 ? lock / (shot.w / shot.h) : 0;
  let W = Math.max(0.1, w + sx * dx), H = Math.max(0.1, ht + sy * dy);
  if (q) sx ? (H = W / q) : (W = H * q);
  const [cx, cy] = [(a + c) / 2, (b + d) / 2];
  const maxW = sx > 0 ? 1 - a : sx < 0 ? c : 2 * Math.min(cx, 1 - cx), maxH = sy > 0 ? 1 - b : sy < 0 ? d : 2 * Math.min(cy, 1 - cy);
  if (q) {
    const k = Math.min(1, maxW / W, maxH / H);
    (W *= k), (H *= k);
  } else (W = Math.min(W, maxW)), (H = Math.min(H, maxH));
  if (sx > 0) c = a + W; else if (sx < 0) a = c - W; else if (q) (a = cx - W / 2), (c = cx + W / 2);
  if (sy > 0) d = b + H; else if (sy < 0) b = d - H; else if (q) (b = cy - H / 2), (d = cy + H / 2);
  edit({ cropX0: a, cropY0: b, cropX1: c, cropY1: d, shape: q ? cur.over.shape : 'free' }, false);
  marks();
}

/* ---------- saving ---------- */

// on an iPhone a download ends up in Files; the share sheet is the way into Photos
const IOS = /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const pickOf = { scope: 'one', size: 0, kind: 'jpeg' };
const KIND = { jpeg: ['jpg', 'image/jpeg'], png: ['png', 'image/png'] };
let result = null, job = 0;
const code = () => crypto.getRandomValues(new Uint32Array(1))[0].toString(36).slice(0, 5).padStart(5, '0');

function options(key, list) {
  const f = $(`k-${key}`);
  f.replaceChildren(f.querySelector('legend'), ...list.map(([v, text]) => {
    return h('label', {}, h('input', { type: 'radio', name: key, id: `k-${key}-${v}`, value: v, checked: pickOf[key] === v, onchange: () => ((pickOf[key] = v), produce()) }), h('span', { textContent: text }));
  }));
}
async function produce() {
  const me = ++job, { scope, size: edge, kind } = pickOf, list = scope === 'one' ? [cur] : items.filter((i) => !i.out), id = code(), files = [];
  result = null;
  $('down').disabled = $('share').disabled = true;
  $('made').textContent = '준비 중';
  let last, bad = 0;
  try {
    for (const [n, i] of list.entries()) {
      if (list.length > 1) $('made').textContent = `${n + 1} / ${list.length} 준비 중`;
      try {
        const r = await lane(async () => {
          if (me !== job) return;
          await open(i);
          const p = params(i);
          if (p.blur > 0 && lensHeld && !lensReady) lensReady = await call('lens', {});
          return call('render', { params: p, edge, format: kind, quality: 95 });
        });
        if (me !== job) return;
        last = r;
        files.push(new File([r.data], `photo-gosu-${id}${list.length > 1 ? `-${String(n + 1).padStart(2, '0')}` : ''}.${KIND[kind][0]}`, { type: KIND[kind][1] }));
      } catch (e) {
        if (list.length < 2 || me !== job) throw e;
        bad++;
      }
    }
    if (!files.length) throw new Error('unknown');
    const mb = files.reduce((a, f) => a + f.size, 0) / 1e6, big = `${mb < 10 ? mb.toFixed(1) : Math.round(mb)}MB`;
    result = { files, id };
    $('made').textContent = `${files.length > 1 ? `${files.length}장` : `${last.width} × ${last.height}`}, ${big}. 위치, 촬영 정보는 삭제됩니다.${bad ? ` 열 수 없는 ${bad}장은 제외했습니다.` : ''}`;
    $('down').disabled = false;
    const can = navigator.canShare?.({ files });
    if (IOS && can) $('made').append(h('br'), "'이미지 저장'을 누르면 사진 앱에 저장됩니다.");
    $('share').disabled = $('share').hidden = !can || IOS;
  } catch (e) {
    if (me === job) $('made').textContent = why(e);
  } finally {
    if (view === 'desk' && loaded !== cur && (me === job || !$('keep').open)) lane(() => view === 'desk' && open(cur)).then(paint, () => {});
  }
}
$('save').onclick = () => {
  if (view === 'desk' && !cur?.auto) return;
  const n = items.filter((i) => !i.out).length;
  if (view === 'sheet' && !n) return;
  pickOf.scope = view === 'sheet' ? 'every' : 'one';
  $('k-scope').hidden = view === 'sheet' || items.length < 2;
  options('scope', [['one', '이 사진'], ['every', `전체 ${n}장`]]);
  options('size', [[0, '원본'], [2048, 'SNS용'], [1280, '메신저용']]);
  options('kind', [['jpeg', 'JPG'], ['png', 'PNG']]);
  $('keep').showModal();
  produce();
};
$('keep').addEventListener('close', () => (job++, (result = null)));
$('shut').onclick = () => $('keep').close();
$('keep').onclick = (e) => {
  if (e.target === $('keep')) $('keep').close();
};
$('down').onclick = async () => {
  const { files, id } = result;
  if (IOS && !globalThis.claude && navigator.canShare?.({ files })) {
    try { return await navigator.share({ files }), void ((dirty = false), $('keep').close()); } catch (e) { if (e.name === 'AbortError') return; }
  }
  let blob = files[0], name = files[0].name;
  if (files.length > 1) {
    const z = new Zip();
    for (const f of files) z.add(f.name, new Uint8Array(await f.arrayBuffer()));
    [blob, name] = [z.blob(), `photo-gosu-${id}.zip`];
  }
  if (globalThis.claude) { // shown inside another app: that app takes the file
    const d = await globalThis.claude.use?.('downloads').catch(() => null);
    if (!d) return void ($('made').textContent = '여기서는 저장할 수 없습니다.');
    try { await d.save({ filename: name, data: blob }); } catch { return void ($('made').textContent = '저장을 취소했습니다.'); }
  } else {
    const a = h('a', { href: URL.createObjectURL(blob), download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  }
  dirty = false;
  $('made').textContent = '저장했습니다.';
};
$('share').onclick = () => navigator.share({ files: result.files }).then(() => ((dirty = false), $('keep').close()), () => {});

/* ---------- start ---------- */

$('pick').onclick = () => $('file').click();
$('more').onclick = () => $('file').click();
$('terms').onclick = async () => {
  $('law').firstChild.textContent = await own('licenses.txt').then((r) => r.text(), why);
  $('law').showModal();
};
$('law').lastChild.onclick = () => $('law').close();
$('file').onchange = () => (add($('file').files), ($('file').value = ''));
$('try').onclick = () => own('demo/try.jpg').then((r) => r.blob()).then((b) => add([new File([b], 'try.jpg', { type: 'image/jpeg' })]), (e) => ($('hello').querySelector('.small').textContent = why(e)));
addEventListener('paste', (e) => e.clipboardData.files.length && add(e.clipboardData.files));
let over = 0;
addEventListener('dragenter', () => ($('drop').hidden = !++over));
addEventListener('dragleave', () => ($('drop').hidden = !(over = Math.max(0, over - 1))));
addEventListener('dragover', (e) => e.preventDefault());
addEventListener('drop', (e) => (e.preventDefault(), (over = 0), ($('drop').hidden = true), add(e.dataTransfer.files)));
addEventListener('keydown', (e) => {
  if (view !== 'desk' || $('keep').open) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') e.preventDefault(), $(e.shiftKey ? 'redo' : 'undo').click();
  if (e.key === '\\' || e.key.toLowerCase() === 'o') setCompare(!compare);
});

front($('table'), here, () => view === 'start', calm);
try { history.replaceState('start', ''); } catch {}
engine().catch((e) => e.message === 'old' && ($('hello').querySelector('.small').textContent = why(e)));
globalThis.launchQueue?.setConsumer(async ({ files }) => files?.length && add(await Promise.all(files.map((f) => f.getFile()))));
if ('serviceWorker' in navigator && isSecureContext && !globalThis.claude) navigator.serviceWorker.register('sw.js').catch(() => {});
