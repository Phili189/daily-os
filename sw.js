const CACHE_NAME = 'phil-daily-os-v18';
const ASSETS_TO_CACHE = [
  './',
  './index.html',
  './manifest.json',
  './apple-touch-icon.png',
  './data/fitbit.json',
  './data/user_state.json',
  './data/calendar.json'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => Promise.allSettled(ASSETS_TO_CACHE.map((url) => cache.add(url))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) =>
        Promise.all(
          keys.map((k) =>
            ((k.startsWith('phil-daily-os-') || k.startsWith('sub315-')) && k !== CACHE_NAME)
              ? caches.delete(k)
              : Promise.resolve()
          )
        )
      )
      .then(() => self.clients.claim())
  );
});

// Network-first with fast 2.2s timeout fallback to Offline Cache:
// -> Works identically on GitHub Pages subpath (`https://<user>.github.io/<repo>/`) AND `http://localhost:8315/`!
// -> API requests (`/api/*` & `api.github.com`) always bypass the cache so two-way sync stays live.
// -> Only HTML navigations fall back to `./index.html`; uncached JSON/ICS requests return 503 instead of HTML!
self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.pathname.includes('/api/') || url.hostname === 'api.github.com') return;
  if (url.origin !== self.location.origin) return;

  const isNav = event.request.mode === 'navigate' || (event.request.headers.get('accept') || '').includes('text/html');

  const fetchWithTimeout = new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('offline-timeout')), 2200);
    fetch(event.request)
      .then((res) => {
        clearTimeout(timer);
        if (res && res.status === 200) {
          const clone = res.clone();
          const putPromise = caches.open(CACHE_NAME)
            .then((c) => c.put(event.request, clone))
            .catch(() => {});
          if (typeof event.waitUntil === 'function') event.waitUntil(putPromise);
        }
        resolve(res);
      })
      .catch((err) => {
        clearTimeout(timer);
        reject(err);
      });
  });

  event.respondWith(
    fetchWithTimeout.catch(() =>
      caches.match(event.request, { ignoreSearch: true }).then((r) => {
        if (r) return r;
        if (isNav) {
          return caches.match('./index.html', { ignoreSearch: true })
            .then((h) => h || caches.match('./', { ignoreSearch: true }))
            .then((h) => h || new Response('Offline – bitte einmal online öffnen.', {
              status: 503,
              headers: { 'Content-Type': 'text/plain; charset=utf-8' }
            }));
        }
        return new Response(JSON.stringify({ ok: false, offline: true }), {
          status: 503,
          headers: { 'Content-Type': 'application/json; charset=utf-8' }
        });
      })
    )
  );
});
