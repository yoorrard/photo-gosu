// Offline support. Only this site's own files are cached; photos never pass through here
// except when another app shares one to us, and then it stays in memory until the page takes it.
const VERSION = '1e01be77c21c';
const SHELL = ['./', 'app.css', 'app.js', 'i18n.js', 'zip.js', 'worker.js', 'manifest.webmanifest', 'licenses.txt', 'fonts/gosu-sans.woff2',
  'icons/icon.svg', 'icons/icon-192.png', 'core/engine.js', 'core/gosu.wasm', 'core/tone.gsu', 'core/basis.bin', 'core/subject.gsu', 'demo/hero-a.jpg', 'demo/hero-b.jpg'];
// other sites can live on the same origin (github.io), so only our own caches are ever touched
const MINE = 'photo-gosu-', CACHE = MINE + VERSION;
let shared = [];

addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL.map((u) => new Request(u, { cache: 'reload' })))).then(() => skipWaiting()));
});
addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((k) => Promise.all(k.filter((n) => n.startsWith(MINE) && n !== CACHE).map((n) => caches.delete(n)))).then(() => clients.claim()));
});
addEventListener('message', (e) => {
  if (e.data === 'shared') {
    e.source.postMessage({ shared });
    shared = [];
  }
});
addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin) return;
  if (e.request.method === 'POST' && url.pathname.endsWith('/share')) {
    e.respondWith(e.request.formData().then((d) => {
      shared = d.getAll('photos').filter((f) => f instanceof File);
      return Response.redirect('./?shared', 303);
    }));
    return;
  }
  if (e.request.method !== 'GET') return;
  e.respondWith(caches.open(CACHE).then(async (c) => {
    const hit = await c.match(e.request, { ignoreSearch: true });
    if (hit) return hit;
    const r = await fetch(e.request);
    if (r.ok && r.type === 'basic' && !url.pathname.endsWith('.html')) c.put(e.request, r.clone());
    return r;
  }));
});
