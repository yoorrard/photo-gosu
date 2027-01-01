// Loads the engine and its models from this package. Nothing is fetched from the network.
import { readFile } from 'node:fs/promises';
import { Gosu } from '../web/core/engine.js';

export { Gosu, GosuError, LIKE, LOOKS, NEUTRAL, PARAMS } from '../web/core/engine.js';

const file = (name) => readFile(new URL(`../web/core/${name}`, import.meta.url));

/** @param {{lens?: boolean}} options lens: also load the depth model used by background blur */
export async function load({ lens = false } = {}) {
  const [wasm, tone, basis, subject, frame, level, turn, aim, glare, depth] = await Promise.all([...['gosu.wasm', 'tone.gsu', 'basis.bin', 'subject.gsu', 'frame.gsu', 'level.gsu', 'turn.gsu', 'aim.gsu', 'glare.gsu'].map(file), lens ? file('depth.gsu') : null]);
  const gosu = await Gosu.create({ wasm, tone, basis, subject, frame, level, turn, aim, glare });
  if (depth) gosu.load(3, depth, 294, 294);
  return gosu;
}
