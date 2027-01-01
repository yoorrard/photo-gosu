// Rebuilds everything derived from sources:
//   web/core/gosu.wasm    from core/ (needs Rust with the wasm32-unknown-unknown target)
//   web/sw.js             version stamp, so that installed copies notice an update
//   web/photo-gosu.html   the whole app in one file for computers without internet
// node tools/build.mjs [--no-rust]
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { copyFileSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url)), WEB = join(ROOT, 'web');
const read = (f, e) => readFileSync(join(WEB, f), e);

if (!process.argv.includes('--no-rust')) {
  execFileSync('cargo', ['build', '--release', '--locked', '--target', 'wasm32-unknown-unknown'], { cwd: join(ROOT, 'core'), stdio: 'inherit' });
  copyFileSync(join(ROOT, 'core/target/wasm32-unknown-unknown/release/gosu_core.wasm'), join(WEB, 'core/gosu.wasm'));
}

// ---- service worker stamp
const walk = (d) => readdirSync(join(WEB, d), { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(join(d, e.name)) : [join(d, e.name)])).sort();
const hash = createHash('sha256');
for (const f of walk('').filter((f) => f !== 'sw.js' && f !== 'photo-gosu.html')) hash.update(f).update(read(f));
const version = hash.digest('hex').slice(0, 12);
writeFileSync(join(WEB, 'sw.js'), read('sw.js', 'utf8').replace(/const VERSION = '.*?';/, `const VERSION = '${version}';`));

// ---- one file
const wrap = (file, names) => `const { ${names.join(', ')} } = (() => {\n${read(file, 'utf8').replace(/^import .*$/gm, '').replace(/^export (?=const|let|class|function)/gm, '')}\nreturn { ${names.join(', ')} };\n})();\n`;
const b64 = (f) => read(f).toString('base64');
const uri = (f, type) => `data:${type};base64,${b64(f)}`;
const engine = wrap('core/engine.js', ['Gosu', 'GosuError', 'NEUTRAL', 'LOOKS', 'LIKE']);
const worker = `'use strict';\n${engine}${read('worker.js', 'utf8').replace(/^import .*$/gm, '')}`;
const files = { worker };
for (const f of ['gosu.wasm', 'tone.gsu', 'basis.bin', 'subject.gsu', 'frame.gsu', 'level.gsu', 'turn.gsu', 'aim.gsu', 'glare.gsu']) files[f] = b64(`core/${f}`);
for (const f of readdirSync(join(WEB, 'demo')).filter((f) => f.endsWith('.jpg'))) files[f.replace('.jpg', '')] = uri(`demo/${f}`, 'image/jpeg');
const app = read('app.js', 'utf8').replace(/^import .*$/gm, '').replace('import.meta.url', "''");
const script = `globalThis.GOSU_FILES = ${JSON.stringify(files)};\n${engine}${wrap('i18n.js', ['language', 'paint', 't']).replace('language, paint, t } = (', 'language, paint: speak, t } = (')}${wrap('zip.js', ['Zip'])}${app}`.replace(/<\/script/gi, '<\\/script');
const style = read('app.css', 'utf8').replace(/url\(fonts\/gosu-sans\.woff2\)/, `url(${uri('fonts/gosu-sans.woff2', 'font/woff2')})`);
const sha = (s) => `'sha256-${createHash('sha256').update(s).digest('base64')}'`;
// nothing in this file can open a connection: connect-src is 'none'
const csp = `default-src 'none'; script-src ${sha(script)} 'wasm-unsafe-eval'; style-src ${sha(style)}; img-src blob: data:; font-src data:; worker-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'`;
const html = read('index.html', 'utf8')
  .replace(/(http-equiv="Content-Security-Policy" content=")[^"]*/, (_, a) => a + csp)
  .replace(/^<link rel="(manifest|apple-touch-icon|stylesheet)".*\n/gm, '')
  .replace('href="icons/icon.svg"', () => `href="${uri('icons/icon.svg', 'image/svg+xml')}"`)
  .replace('src="icons/icon.svg"', () => `src="${uri('icons/icon.svg', 'image/svg+xml')}"`)
  .replace('href="licenses.txt"', 'href="https://github.com/yoorrard/photo-gosu/blob/main/THIRD_PARTY.md" rel="noopener noreferrer"')
  .replace(/<script type="module" src="app.js"><\/script>\n/, () => `<style>${style}</style>\n`)
  .replace('</body>', () => `<script type="module">${script}</script>\n</body>`);
writeFileSync(join(WEB, 'photo-gosu.html'), html);
console.log(`version ${version}, photo-gosu.html ${(statSync(join(WEB, 'photo-gosu.html')).size / 1e6).toFixed(1)} MB`);
