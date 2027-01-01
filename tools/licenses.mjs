// Collects the full licence texts of everything inside the published app into web/licenses.txt.
//   node tools/licenses.mjs PRETENDARD_LICENSE.txt
import { execFileSync } from 'node:child_process';
import { readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const meta = JSON.parse(execFileSync('cargo', ['metadata', '--format-version', '1', '--locked', '--filter-platform', 'wasm32-unknown-unknown'], { cwd: join(ROOT, 'core'), maxBuffer: 1e9 }));
const texts = new Map(); // licence text -> names
const note = (text, name) => {
  const k = text.replace(/\r/g, '').trim();
  texts.set(k, [...(texts.get(k) ?? []), name]);
};
let apache = '';
const list = [];
for (const p of meta.packages.filter((p) => p.name !== 'gosu-core').sort((a, b) => a.name.localeCompare(b.name))) {
  const dir = dirname(p.manifest_path), files = readdirSync(dir).filter((f) => /licen|copying|notice/i.test(f));
  list.push(`${p.name} ${p.version}  ${p.license}  ${p.repository}`);
  const a = files.find((f) => /apache/i.test(f));
  if (a && !apache) apache = readFileSync(join(dir, a), 'utf8');
  // one offered licence is enough, except IJG which always applies
  const pick = [files.find((f) => /mit/i.test(f)) ?? files.find((f) => /^licen[sc]e(\.md|\.txt)?$/i.test(f)) ?? files.find((f) => /zlib/i.test(f)), files.find((f) => /ijg/i.test(f))].filter(Boolean);
  if (!pick.length) throw new Error(`no licence text for ${p.name}`);
  for (const f of pick) note(readFileSync(join(dir, f), 'utf8'), `${p.name} ${p.version}`);
}
const rule = '\n\n' + '='.repeat(78) + '\n\n';
const head = `Photo Gosu
${readFileSync(join(ROOT, 'LICENSE'), 'utf8').trim()}

This software is based in part on the work of the Independent JPEG Group.

MODELS

  Subject outline: U2-Net-p by Xuebin Qin and others. Apache License 2.0. Converted, weights in 16 bit.
      https://github.com/xuebinqin/U-2-Net
  Distance: Depth Anything V2 Small by Lihe Yang and others. Apache License 2.0. Converted, weights in 8 bit.
      https://github.com/DepthAnything/Depth-Anything-V2
  Automatic developing, framing, level and direction: trained for this project on public domain and CC0 photos from PD12M (Source.Plus),
      https://huggingface.co/datasets/Spawning/PD12M
      starting from MobileNetV3-Small in timm by Ross Wightman. Apache License 2.0. Modified.
      https://github.com/huggingface/pytorch-image-models

FONT

  Gosu Sans is a renamed subset of Pretendard by Kil Hyung-jin. SIL Open Font License 1.1, text below.

RUST LIBRARIES IN gosu.wasm

${list.map((l) => '  ' + l).join('\n')}`;
const font = process.argv[2] ? readFileSync(process.argv[2], 'utf8') : (() => { throw new Error('give the Pretendard licence file'); })();
const out = [head, `Apache License 2.0, for the models\n\n${apache.trim()}`, `Pretendard\n\n${font.replace(/\r/g, '').trim()}`, ...[...texts].map(([t, n]) => `${n.join(', ')}\n\n${t}`)].join(rule);
writeFileSync(join(ROOT, 'web/licenses.txt'), out + '\n');
console.log(out.length, 'characters,', texts.size, 'texts');
