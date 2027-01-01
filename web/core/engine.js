// Photo Gosu engine binding. Works unchanged in browsers, workers, Node, Deno and Bun.
// The WebAssembly module has no imports, so it cannot reach the network, disk or clock.

export const PARAMS = [
  'strength', 'exposure', 'contrast', 'highlights', 'shadows', 'warmth', 'tint', 'saturation', 'clarity',
  'sharpen', 'denoise', 'subject', 'vignette', 'blur', 'focusX', 'focusY', 'look', 'lookAmount', 'grain',
  'angle', 'cropX0', 'cropY0', 'cropX1', 'cropY1', 'upright', 'glow', 'sheen',
];
export const NEUTRAL = {
  strength: 1, exposure: 0, contrast: 0, highlights: 0, shadows: 0, warmth: 0, tint: 0, saturation: 0, clarity: 0,
  sharpen: 0, denoise: 0, subject: 0, vignette: 0, blur: 0, focusX: -1, focusY: -1, look: 0, lookAmount: 0, grain: 0,
  angle: 0, cropX0: 0, cropY0: 0, cropX1: 1, cropY1: 1, upright: 0, glow: 0, sheen: 0,
};
export const LOOKS = ['signature', 'natural', 'airy', 'film', 'cinema', 'golden', 'vivid', 'silver', 'noir', 'calm', 'cool', 'dawn', 'vintage', 'pastel', 'forest', 'neon', 'sepia'];
/** `look` number that follows another photo: pass its `measure()` numbers as `like` */
export const LIKE = 32;
const FACTS = ['width', 'height', 'noise', 'softness', 'tilt', 'tiltTrust', 'subjectTrust', 'focusX', 'focusY', 'clipped', 'mono', 'deep', 'lean', 'leanTrust', 'turned'];
const FORMAT = { rgba: 0, jpeg: 1, png: 2, png16: 3, original: 4 };
const ERRORS = { 1: 'unsupported', 2: 'too-large', 3: 'corrupt', 4: 'color', 5: 'encode', 6: 'empty' };

export class GosuError extends Error {
  constructor(code) {
    super(code);
    this.name = 'GosuError';
    this.code = code;
  }
}

export class Gosu {
  /** @param {WebAssembly.Module} module compiled gosu.wasm */
  constructor(module) {
    this.x = new WebAssembly.Instance(module, {}).exports;
    this.facts = null;
    this.auto = null;
  }

  static async create({ wasm, tone, basis, subject, frame, level, turn }) {
    const module = wasm instanceof WebAssembly.Module ? wasm : await WebAssembly.compile(wasm);
    const g = new Gosu(module);
    if (tone) g.load(0, tone);
    if (basis) g.load(1, basis);
    if (subject) g.load(2, subject);
    if (frame) g.load(4, frame);
    if (level) g.load(5, level);
    if (turn) g.load(6, turn);
    return g;
  }

  #send(bytes, use) {
    const p = this.x.g_alloc(bytes.byteLength);
    try {
      new Uint8Array(this.x.memory.buffer, p, bytes.byteLength).set(bytes);
      return use(p, bytes.byteLength);
    } finally {
      this.x.g_free(p, bytes.byteLength);
    }
  }

  load(kind, bytes, w = 0, h = 0) {
    const code = this.#send(new Uint8Array(bytes.buffer ?? bytes, bytes.byteOffset ?? 0, bytes.byteLength), (p, n) => this.x.g_model(kind, p, n, w, h));
    if (code) throw new GosuError('model');
  }

  #opened(code) {
    if (code) throw new GosuError(ERRORS[code] ?? 'unknown');
    const v = new Float32Array(this.x.memory.buffer, this.x.g_info(), FACTS.length + PARAMS.length);
    this.facts = Object.fromEntries(FACTS.map((k, i) => [k, v[i]]));
    this.auto = Object.fromEntries(PARAMS.map((k, i) => [k, v[FACTS.length + i]]));
    return this.facts;
  }

  /** JPEG, PNG (8/16 bit), WebP or HEIC bytes. `turn` is an extra EXIF style orientation (1-8). */
  open(bytes, turn = 0) {
    return this.#opened(this.#send(bytes, (p, n) => this.x.g_open(p, n, turn)));
  }

  /** Pixels already decoded by the host, e.g. AVIF through a canvas. */
  openPixels(rgba, w, h, turn = 0) {
    return this.#opened(this.#send(rgba, (p, n) => this.x.g_open_rgba(p, n, w, h, turn)));
  }

  /** @returns {boolean} true when a depth map is ready for the lens effect */
  depth() {
    return this.x.g_depth() === 0;
  }

  /** @returns {{width:number,height:number,data:Uint8Array,map:number[]}} pixels for 'rgba'/'original', file bytes otherwise;
   *  `map` is the 3 x 3 matrix from a place in the result (0..1) to the place in the photo (0..1) */
  render(params = {}, { edge = 0, format = 'rgba', quality = 95 } = {}) {
    const full = { ...NEUTRAL, ...params };
    if (full.look === LIKE && this.#send(new Uint8Array(new Float32Array(full.like ?? []).buffer), (p, n) => this.x.g_style(p, n / 4))) throw new GosuError('style');
    const v = new Float32Array(PARAMS.map((k) => full[k]));
    const code = this.#send(new Uint8Array(v.buffer), (p) => this.x.g_render(p, v.length, edge, FORMAT[format], quality));
    if (code) throw new GosuError(ERRORS[code] ?? 'unknown');
    const data = new Uint8Array(this.x.memory.buffer, this.x.g_out(), this.x.g_out_len()).slice();
    return { width: this.x.g_out_w(), height: this.x.g_out_h(), data, map: [...new Float32Array(this.x.memory.buffer, this.x.g_map(), 9)] };
  }

  /** The manner of a picture (tone scale, toning, colour strength) as a short list of numbers. The picture cannot be rebuilt from it. */
  measure(rgba, w, h) {
    const p = this.#send(rgba, (p, n) => this.x.g_measure(p, n, w, h));
    if (!p) throw new GosuError('empty');
    return [...new Float32Array(this.x.memory.buffer, p, this.x.g_style_size())].map((v) => Math.round(v * 1e4) / 1e4);
  }

  /** Suggested crop for the photo as turned by `params`; `ratio` is width / height, 0 keeps its shape.
   *  @returns {{cropX0:number,cropY0:number,cropX1:number,cropY1:number,gain:number,mark:number}|null} */
  compose(params = {}, ratio = 0) {
    const full = { ...NEUTRAL, ...params }, v = new Float32Array(PARAMS.map((k) => full[k]));
    if (!this.facts) throw new GosuError('empty');
    const p = this.#send(new Uint8Array(v.buffer), (p) => this.x.g_compose(p, v.length, ratio));
    if (!p) return null;
    const [cropX0, cropY0, cropX1, cropY1, gain, mark] = new Float32Array(this.x.memory.buffer, p, 6);
    return { cropX0, cropY0, cropX1, cropY1, gain, mark };
  }

  /** The frame to use by itself: the photo's own shape where that gains enough, another shape only where it is clearly better still.
   *  @returns {{cropX0:number,cropY0:number,cropX1:number,cropY1:number,gain:number,mark:number,ratio:number}|null} */
  framing(params = {}) {
    const wide = this.facts?.width >= this.facts?.height, own = this.compose(params, 0);
    if (!own) return null;
    const whole = own.mark - own.gain;
    let best = own.gain >= 1.5 ? { ...own, ratio: 0 } : null;
    for (const ratio of wide ? [0.8, 1, 1.5, 16 / 9] : [0.8, 1, 2 / 3, 9 / 16]) {
      const f = this.compose(params, ratio);
      if (f && f.mark - whole >= 1.5 && f.mark >= (best?.ratio ? best.mark : own.mark + 0.8)) best = { ...f, gain: f.mark - whole, ratio };
    }
    return best;
  }

  /** Up to `n` clearly different frames for the photo, best first. */
  frames(params = {}, n = 3) {
    const area = (a) => Math.max(0, a.cropX1 - a.cropX0) * Math.max(0, a.cropY1 - a.cropY0);
    const same = (a, b) => {
      const both = area({ cropX0: Math.max(a.cropX0, b.cropX0), cropY0: Math.max(a.cropY0, b.cropY0), cropX1: Math.min(a.cropX1, b.cropX1), cropY1: Math.min(a.cropY1, b.cropY1) });
      return both / (area(a) + area(b) - both) > 0.82;
    };
    const wide = this.facts?.width >= this.facts?.height, picked = [];
    const all = [0, 0.8, 1, 1.5, wide ? 16 / 9 : 9 / 16].map((r) => this.compose(params, r)).filter(Boolean).sort((a, b) => b.mark - a.mark);
    for (const f of all) if (picked.length < n && area(f) < 0.94 && f.mark > all[0].mark - 2.2 && !picked.some((p) => same(p, f))) picked.push(f);
    return picked;
  }

  /** Overwrites and releases the photo. */
  close() {
    this.x.g_close();
    this.facts = this.auto = null;
  }
}
