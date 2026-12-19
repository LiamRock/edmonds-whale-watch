'use strict';
const SHELL = 'whale-watch-shell-v6';
const LIB = 'whale-watch-lib-v1';
const TILES = 'whale-watch-tiles-v1';
const SHELL_FILES = ['./', 'index.html', 'manifest.webmanifest', 'viewpoints.js', 'privacy.html', 'icon-192.png', 'icon-512.png', 'badge-72.png'];
const MAX_TILES = 400;

self.addEventListener('install', e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(SHELL_FILES)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => ![SHELL, LIB, TILES].includes(k)).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

async function trim(cache) {
  const keys = await cache.keys();
  if (keys.length > MAX_TILES) await Promise.all(keys.slice(0, keys.length - MAX_TILES).map(k => cache.delete(k)));
}

async function cacheFirst(cacheName, req, limit) {
  const cache = await caches.open(cacheName);
  const hit = await cache.match(req.url);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok) cache.put(req.url, res.clone()).then(() => limit && trim(cache));
  return res;
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);

  // App files: network first so updates arrive, saved copy when offline.
  if (url.origin === self.location.origin) {
    e.respondWith(
      fetch(req).then(res => {
        if (res.ok) { const copy = res.clone(); caches.open(SHELL).then(c => c.put(req, copy)); }
        return res;
      }).catch(() => caches.match(req).then(r => r || caches.match('index.html')))
    );
    return;
  }
  if (url.hostname === 'unpkg.com') { e.respondWith(cacheFirst(LIB, req)); return; }
  if (url.hostname === 'tile.openstreetmap.org') { e.respondWith(cacheFirst(TILES, req, true)); return; }
  // Sightings and GitHub status go straight to the network; the page keeps its own copy.
});

self.addEventListener('push', e => {
  let msg = {};
  try { msg = e.data ? e.data.json() : {}; } catch { msg = {body: e.data && e.data.text()}; }
  e.waitUntil(self.registration.showNotification(msg.title || 'Whales nearby', {
    body: msg.body || '',
    tag: msg.tag || 'whales',
    renotify: true,
    icon: 'icon-192.png',
    badge: 'badge-72.png',
    vibrate: [200, 100, 200],
    data: {url: msg.url || './'},
  }));
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  const target = new URL(e.notification.data?.url || './', self.registration.scope).href;
  e.waitUntil((async () => {
    const wins = await clients.matchAll({type: 'window', includeUncontrolled: true});
    for (const w of wins) {
      if (w.url.startsWith(self.registration.scope)) { await w.navigate(target).catch(() => {}); return w.focus(); }
    }
    return clients.openWindow(target);
  })());
});

// The browser changed or dropped this phone's push subscription. Get a new one and tell any open page,
// which sends it to GitHub. With no page open, the app syncs it the next time it opens.
self.addEventListener('pushsubscriptionchange', e => {
  e.waitUntil((async () => {
    let sub = e.newSubscription;
    if (!sub) {
      const key = e.oldSubscription && e.oldSubscription.options && e.oldSubscription.options.applicationServerKey;
      if (!key) return;
      sub = await self.registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: key}).catch(() => null);
    }
    if (!sub) return;
    for (const w of await clients.matchAll({type: 'window', includeUncontrolled: true})) w.postMessage({type: 'resubscribed'});
  })());
});
