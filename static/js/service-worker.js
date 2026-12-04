const CACHE_NAME = 'annasetu-static-v3';
const PRECACHE = [
  '/static/css/style.css',
  '/static/js/main.js',
  '/static/vendor/leaflet.css',
  '/static/vendor/leaflet.js',
  '/static/favicon/site.webmanifest',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key.startsWith('annasetu-') && key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET' || request.mode === 'navigate') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith('/static/')) {
    return;
  }

  event.respondWith(
    fetch(request)
      .then((response) => {
        const cacheControl = response.headers.get('Cache-Control') || '';
        const isPrivate = /\b(private|no-store)\b/i.test(cacheControl);
        const hasWildcardVary = response.headers.get('Vary') === '*';
        const responseUrl = response.url ? new URL(response.url) : url;
        const isStaticResponse = responseUrl.origin === self.location.origin
          && responseUrl.pathname.startsWith('/static/');
        if (
          response.ok
          && response.type !== 'opaque'
          && !isPrivate
          && !hasWildcardVary
          && isStaticResponse
        ) {
          return caches.open(CACHE_NAME)
            .then((cache) => cache.put(request, response.clone()))
            .catch(() => undefined)
            .then(() => response);
        }
        return response;
      })
      .catch(() =>
        caches.match(request, { cacheName: CACHE_NAME })
          .then((cached) => cached || Response.error())
      )
  );
});
