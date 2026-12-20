const CACHE_NAME = 'playmate-graph-shell-v4-ppt-style';
const APP_SHELL = [
  '/',
  '/static/manifest.webmanifest',
  '/static/icons/player-192.svg',
  '/static/icons/player-512.svg',
  '/static/icons/player-192.png',
  '/static/icons/player-512.png',
  '/static/mobile-layout.js?v=2',
  '/static/notifications.js?v=1',
  '/static/pwa.js?v=3',
];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.addAll(APP_SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(
    keys.filter(key => key !== CACHE_NAME).map(key => caches.delete(key))
  )).then(() => self.clients.claim()));
});

self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/') || url.pathname === '/admin') return;
  event.respondWith(fetch(request).then(response => {
    if (response.ok && (url.pathname === '/' || url.pathname.startsWith('/static/'))) {
      const copy = response.clone();
      caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
    }
    return response;
  }).catch(() => caches.match(request).then(cached => cached || caches.match('/'))));
});
