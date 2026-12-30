// Photo Gosu engine binding. Works unchanged in browsers, workers, Node, Deno and Bun.
// The WebAssembly module has no imports, so it cannot reach the network, disk or clock.

export const PARAMS = [
  'strength', 'exposure', 'contrast', 'highlights', 'shadows', 'warmth', 'tint', 'saturation', 'clarity',
  'sharpen', 'denoise', 'subject', 'vignette', 'blur', 'focusX', 'focusY', 'look', 'lookAmount', 'grain',
  'angle', 'cropX0', 'cropY0', 'cropX1', 'cropY1',
];
export const NEUTRAL = {
  strength: 1, exposure: 0, contrast: 0, highlights: 0, shadows: 0, warmth: 0, tint: 0, saturation: 0, clarity: 0,
  sharpen: 0, denoise: 0, subject: 0, vignette: 0, blur: 0, focusX: -1, focusY: -1, look: 0, lookAmount: 0, grain: 0,
  angle: 0, cropX0: 0, cropY0: 0, cropX1: 1, cropY1: 1,
};
export const LOOKS = ['signature', 'natural', 'airy', 'film', 'cinema', 'golden', 'vivid', 'silver', 'noir'];
const FACTS = ['width', 'height', 'noise', 'softness', 'tilt', 'tiltTrust', 'subjectTrust', 'focusX', 'focusY', 'clipped', 'mono', 'deep'];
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

  static async create({ wasm, tone, basis, subject }) {
    const module = wasm instanceof WebAssembly.Module ? wasm : await WebAssembly.compile(wasm);
    const g = new Gosu(module);
    if (tone) g.load(0, tone);
    if (basis) g.load(1, basis);
    if (subject) g.load(2, subject);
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
  open(bytes, turn = 1) {
    return this.#opened(this.#send(bytes, (p, n) => this.x.g_open(p, n, turn)));
  }

  /** Pixels already decoded by the host, e.g. AVIF through a canvas. */
  openPixels(rgba, w, h, turn = 1) {
    return this.#opened(this.#send(rgba, (p, n) => this.x.g_open_rgba(p, n, w, h, turn)));
  }

  /** @returns {boolean} true when a depth map is ready for the lens effect */
  depth() {
    return this.x.g_depth() === 0;
  }

  /** @returns {{width:number,height:number,data:Uint8Array}} pixels for 'rgba'/'original', file bytes otherwise */
  render(params = {}, { edge = 0, format = 'rgba', quality = 95 } = {}) {
    const full = { ...NEUTRAL, ...params };
    const v = new Float32Array(PARAMS.map((k) => full[k]));
    const code = this.#send(new Uint8Array(v.buffer), (p) => this.x.g_render(p, v.length, edge, FORMAT[format], quality));
    if (code) throw new GosuError(ERRORS[code] ?? 'unknown');
    const data = new Uint8Array(this.x.memory.buffer, this.x.g_out(), this.x.g_out_len()).slice();
    return { width: this.x.g_out_w(), height: this.x.g_out_h(), data };
  }

  /** Overwrites and releases the photo. */
  close() {
    this.x.g_close();
    this.facts = this.auto = null;
  }
}
