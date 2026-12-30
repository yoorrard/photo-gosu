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
  if (parts.depth) g.load(3, parts.depth, 294, 294);
}

async function viaBrowser(file, turn, limit) {
  let b;
  try {
    b = await createImageBitmap(file);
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

async function open({ file, turn = 1 }) {
  photo = null;
  g.close();
  let reduced = false;
  try {
    g.open(new Uint8Array(await file.arrayBuffer()), turn);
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
  compose: ({ params, ratio }) => g.compose(params, ratio),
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
