// All photo work happens here, off the main thread. This worker never touches the network.
import { Gosu, GosuError } from './core/engine.js';

const BIG = 12e6; // pixels kept when the device cannot hold the full photo
let parts, module, g, photo;

function fresh() {
  g = new Gosu(module);
  g.load(0, parts.tone);
  g.load(1, parts.basis);
  g.load(2, parts.subject);
  g.load(4, parts.frame);
  g.load(5, parts.level);
  g.load(6, parts.turn);
  g.load(7, parts.aim);
  g.load(8, parts.glare);
  if (parts.depth) g.load(3, parts.depth, 294, 294);
}

// the one-file version sends bytes: opened from disk, Safari lets a worker read no blob, not even its own
const bytes = async (f) => new Uint8Array(f instanceof ArrayBuffer ? f : await f.arrayBuffer());
const asBlob = (f) => (f instanceof ArrayBuffer ? new Blob([f]) : f);

async function viaBrowser(file, turn, limit) {
  let b;
  try {
    b = await createImageBitmap(asBlob(file));
  } catch {
    throw new GosuError('unsupported');
  }
  const k = Math.min(1, Math.sqrt(limit / (b.width * b.height)));
  const [w, h] = [Math.max(1, Math.round(b.width * k)), Math.max(1, Math.round(b.height * k))];
  const c = new OffscreenCanvas(w, h).getContext('2d', { willReadFrequently: true });
  c.imageSmoothingQuality = 'high';
  c.drawImage(b, 0, 0, w, h);
  b.close();
  g.openPixels(new Uint8Array(c.getImageData(0, 0, w, h).data.buffer), w, h, turn);
  return k < 1;
}

async function open({ file, turn = 0 }) {
  photo = null;
  g.close();
  let reduced = false;
  try {
    g.open(await bytes(file), turn);
  } catch (e) {
    if (e instanceof GosuError && !['unsupported', 'color'].includes(e.code)) throw e;
    if (!(e instanceof GosuError)) fresh();
    reduced = await viaBrowser(file, turn, e instanceof GosuError ? 50e6 : BIG);
  }
  photo = { file, turn };
  return { facts: g.facts, auto: g.auto, reduced };
}

const ops = {
  async init(files) {
    parts = files;
    module = await WebAssembly.compile(files.wasm);
    fresh();
  },
  open,
  render: ({ params, edge, format, quality }) => g.render(params, { edge, format, quality }),
  framing: ({ params }) => g.framing(params),
  compose: ({ params, ratio }) => g.compose(params, ratio),
  frames: ({ params }) => g.frames(params, 3),
  /** manner of another photo; read beside the open one, which stays as it is */
  async measure({ file }) {
    const t = new Gosu(module);
    try {
      t.open(await bytes(file));
      const r = t.render({}, { edge: 256, format: 'original' });
      return t.measure(r.data, r.width, r.height);
    } catch {
      const b = await createImageBitmap(asBlob(file), { resizeWidth: 256, resizeQuality: 'high' }).catch(() => { throw new GosuError('unsupported'); });
      const c = new OffscreenCanvas(b.width, b.height).getContext('2d');
      c.drawImage(b, 0, 0);
      return g.measure(new Uint8Array(c.getImageData(0, 0, b.width, b.height).data.buffer), b.width, b.height);
    }
  },
  lens({ depth }) {
    if (depth) {
      parts.depth = depth;
      g.load(3, depth, 294, 294);
    }
    return g.depth();
  },
  close() {
    photo = null;
    g.close();
  },
};

let line = Promise.resolve();
onmessage = ({ data: { id, op, arg } }) => {
  line = line.then(async () => {
    try {
      const r = await ops[op](arg);
      postMessage({ id, r }, r?.data ? [r.data.buffer] : []);
    } catch (e) {
      if (e instanceof GosuError) return postMessage({ id, error: e.code });
      // a trap (normally out of memory) poisons the instance: start a clean one and reopen the photo
      const again = photo;
      try {
        fresh();
        if (op !== 'open' && again) await open(again);
      } catch {}
      postMessage({ id, error: 'memory' });
    }
  });
};
