// Works without a connection. Only the app's own files are kept; photos never pass through here.
const VERSION = 'dev'; // stamped by tools/site.mjs
const DIR = ''; // set when the app is packed: the versioned folder, whose files never change
const OWN = ['app.css', 'app.js', 'front.js', 'zip.js', 'worker.js', 'licenses.txt', 'fonts/edge-400.woff2', 'fonts/edge-600.woff2', 'fonts/poster.woff2',
  'core/engine.js', 'core/gosu.wasm', 'core/tone.bin', 'core/basis.bin', 'core/subject.bin', 'core/frame.bin', 'core/level.bin', 'core/turn.bin', 'core/aim.bin', 'core/glare.bin', 'demo/try.jpg', ...['l', 'p'].flatMap((s) => ['a', 'b', 'd', 'm'].map((k) => `demo/${s}1${k}.webp`))];
const TOP = ['./', 'privacy.html', 'terms.html', 'page.css', 'manifest.webmanifest', 'icon.svg', 'icon-192.png'];
const MINE = 'gosu-app-', CACHE = MINE + VERSION;

addEventListener('install', (e) => {
  // what the page has just loaded comes from the browser's own store, not over the network again
  const list = [...TOP.map((u) => new Request(u, { cache: 'reload' })), ...OWN.map((u) => new Request(DIR + u, { cache: DIR ? 'default' : 'reload' }))];
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(list)).then(() => skipWaiting()));
});
// the version before this one stays: a page that was open during the change goes on with its own files
addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((k) => Promise.all(k.filter((n) => n.startsWith('gosu-') && !n.startsWith('gosu-big') && n !== CACHE).slice(0, -1).map((n) => caches.delete(n)))).then(() => clients.claim()));
});
addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin || e.request.method !== 'GET') return;
  e.respondWith(caches.open(CACHE).then(async (c) => {
    const big = url.pathname.match(/depth-\w+\.bin$/)?.[0], box = big ? await caches.open('gosu-big') : c;
    const hit = (await box.match(big ?? e.request, { ignoreSearch: true })) ?? (/\/v\/\w+\//.test(url.pathname) && (await caches.match(e.request)));
    if (hit) return hit;
    let r = await fetch(e.request);
    // gone with its version: the same file of this one will do
    if (r.status === 404 && DIR && /\/v\/\w+\//.test(url.pathname)) {
      const same = new URL(url.pathname.replace(/^.*?\/v\/\w+\//, DIR), registration.scope);
      r = (await c.match(same)) ?? (await fetch(same));
    }
    if (r.ok && r.type === 'basic' && !url.pathname.endsWith('.html')) box.put(big ?? e.request, r.clone());
    return r;
  }));
});
