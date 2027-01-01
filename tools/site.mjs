// Puts the app together for any static host: app/ plus the engine and models of web/core, into site/.
//   node tools/site.mjs [https://address/]     the address is only used for the picture shown with shared links
// Everything but the first page sits in a folder named after its contents, so browsers can keep it for good.
import { createHash } from 'node:crypto';
import { copyFileSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url)), APP = join(ROOT, 'app'), CORE = join(ROOT, 'web/core'), OUT = join(ROOT, 'site');
const address = process.argv[2] ? new URL(process.argv[2].replace(/\/?$/, '/')).href : '';
if (/["<>]/.test(address)) throw new Error('not an address');
const walk = (d, b = '') => readdirSync(join(d, b), { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(d, `${b}${e.name}/`) : [b + e.name])).sort();
const short = (b) => createHash('sha256').update(b).digest('hex');

const files = new Map(walk(APP).map((f) => [f, join(APP, f)]));
const depth = `depth-${short(readFileSync(join(CORE, 'depth.gsu'))).slice(0, 8)}.bin`;
if (!readFileSync(join(APP, 'app.js'), 'utf8').includes(depth.slice(0, -3))) throw new Error(`app/app.js should ask for ${depth}`);
for (const f of ['engine.js', 'gosu.wasm', 'basis.bin']) files.set(`core/${f}`, join(CORE, f));
for (const f of ['tone', 'subject', 'frame', 'level', 'turn', 'aim', 'glare']) files.set(`core/${f}.bin`, join(CORE, `${f}.gsu`));
files.set(`core/${depth}`, join(CORE, 'depth.gsu'));

const version = createHash('sha256');
for (const [name, from] of [...files].sort(([a], [b]) => (a < b ? -1 : 1))) version.update(name).update(readFileSync(from));
const V = version.digest('hex').slice(0, 10), DIR = `v/${V}/`;

// hosts such as GitHub Pages cannot send headers, so the page carries its own rules; _headers is for those that can
const CSP = "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; worker-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'";
const RULES = `</title>
<meta http-equiv="Content-Security-Policy" content="${CSP}">
<meta name="referrer" content="no-referrer">`;
const HEAD = `${RULES}
<meta name="description" content="사진만 고르면 밝기, 색, 수평을 자동으로 보정합니다. 사진은 기기 안에서만 처리됩니다.">
<meta property="og:title" content="포토 고수">
<meta property="og:description" content="사진만 고르면 보정 끝">
<meta property="og:type" content="website">${address && `\n<meta property="og:url" content="${address}">\n<meta property="og:image" content="${address}og.jpg">`}`;
const swap = (s, a, b) => {
  if (s.split(a).length !== 2) throw new Error(`expected once: ${a}`);
  return s.replace(a, () => b);
};
const TOP = {
  'index.html': (s) => swap(swap(swap(s, 'href="app.css"', `href="${DIR}app.css"`), 'src="app.js"', `src="${DIR}app.js"`), '</title>', HEAD),
  'sw.js': (s) => swap(swap(s, "const VERSION = 'dev';", `const VERSION = '${V}';`), "const DIR = '';", `const DIR = '${DIR}';`),
  'privacy.html': (s) => swap(s, '</title>', RULES), 'terms.html': (s) => swap(s, '</title>', RULES), 'page.css': null,
  'manifest.webmanifest': null, 'icon.svg': null, 'icon-192.png': null, 'icon-512.png': null, 'icon-mask.png': null, 'og.jpg': null,
};
rmSync(OUT, { recursive: true, force: true });
for (const [name, from] of files) {
  const to = join(OUT, name in TOP ? name : DIR + name);
  mkdirSync(dirname(to), { recursive: true });
  TOP[name] ? writeFileSync(to, TOP[name](readFileSync(from, 'utf8'))) : copyFileSync(from, to);
}
writeFileSync(join(OUT, '_headers'), `/*
  Content-Security-Policy: ${CSP}; frame-ancestors 'none'
  Referrer-Policy: no-referrer
  X-Content-Type-Options: nosniff
  Cross-Origin-Opener-Policy: same-origin
  Cross-Origin-Resource-Policy: same-origin
  Permissions-Policy: camera=(), microphone=(), geolocation=()
/v/*
  Cache-Control: public, max-age=31536000, immutable
/sw.js
  Cache-Control: no-cache
`);
console.log(`site/ version ${V}, ${files.size} files`);
