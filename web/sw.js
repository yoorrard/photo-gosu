// Offline support. Only this site's own files are cached; photos never pass through here.
// There is no share target on purpose: without this worker the shared photo would be posted to the web host.
const VERSION = 'dc82544991be';
const SHELL = ['./', 'app.css', 'app.js', 'i18n.js', 'zip.js', 'worker.js', 'manifest.webmanifest', 'licenses.txt', 'fonts/gosu-sans.woff2',
  'icons/icon.svg', 'icons/icon-192.png', 'core/engine.js', 'core/gosu.wasm', 'core/tone.gsu', 'core/basis.bin', 'core/subject.gsu', 'core/frame.gsu', 'core/level.gsu', 'core/turn.gsu', 'core/aim.gsu', 'core/glare.gsu', 'demo/hero-a.jpg', 'demo/hero-b.jpg'];
// pictures of the start screen: the page has usually just loaded them, so this costs next to nothing
const DEMO = [...'abcdef'].flatMap((n) => [`demo/${n}-a.jpg`, `demo/${n}-b.jpg`]);
// other sites can live on the same origin (github.io), so only our own caches are ever touched
const MINE = 'photo-gosu-', CACHE = MINE + VERSION;

addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL.map((u) => new Request(u, { cache: 'reload' }))).then(() => Promise.all(DEMO.map((u) => c.add(new Request(u, { cache: 'force-cache' })).catch(() => {}))))).then(() => skipWaiting()));
});
addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((k) => Promise.all(k.filter((n) => n.startsWith(MINE) && n !== CACHE).map((n) => caches.delete(n)))).then(() => clients.claim()));
});
addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin) return;
  if (e.request.method !== 'GET') return;
  e.respondWith(caches.open(CACHE).then(async (c) => {
    const hit = await c.match(e.request, { ignoreSearch: true });
    if (hit) return hit;
    const r = await fetch(e.request);
    if (r.ok && r.type === 'basic' && !url.pathname.endsWith('.html')) c.put(e.request, r.clone());
    return r;
  }));
});
