/*
 * GRIDMIND · Playground service worker
 * Keeps the static playground shell available offline while passing every
 * live bridge / AI engine request straight through to the network.
 */
const PLAYGROUND_CACHE = 'gridmind-playground-v1';
const FONTS_CACHE = 'gridmind-fonts-v1';
const PLAYGROUND_PREFIX = 'gridmind-playground-';

const PRECACHE_URLS = [
  './',
  './index.html',
  './styles.css',
  './manifest.webmanifest',
  './favicon.svg',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './icons/icon-maskable-512.png',
  './icons/apple-touch-icon.png',
  './chennai_grid_data.js',
  './chennai_distribution_data.js',
  './topology_engine.js',
  './building_connector.js',
  './telemetry_charts.js',
  './telemetry_panel.js',
  './map.js',
  './destruction_engine.js',
  './gridmind_client.js'
];

function shouldBypassServiceWorker(request) {
  if (request.method !== 'GET') return true;
  const href = request.url;
  const containsBridgeSignal =
    href.includes('/api/gridmind/') ||
    href.includes('/healthz') ||
    href.includes('127.0.0.1') ||
    href.includes('localhost:8765') ||
    href.includes('onrender.com');
  if (!containsBridgeSignal) return false;
  // The local preview host can also serve the static playground shell at
  // http://127.0.0.1:<preview-port>; keep that same-origin shell cacheable
  // while bypassing every live bridge/API/health request unconditionally.
  if (href.includes('127.0.0.1')) {
    try {
      const parsed = new URL(href);
      const isSameOriginShell =
        parsed.origin === self.location.origin &&
        !parsed.pathname.startsWith('/api/gridmind/') &&
        !parsed.pathname.startsWith('/healthz');
      if (isSameOriginShell) return false;
    } catch (error) {
      return true;
    }
  }
  return true;
}

async function networkFirstShell(request) {
  const cache = await caches.open(PLAYGROUND_CACHE);
  try {
    const response = await fetch(request);
    if (response && response.ok) {
      cache.put(request, response.clone()).catch(() => {});
    }
    return response;
  } catch (error) {
    const cached = await cache.match(request, { ignoreSearch: true });
    if (cached) return cached;
    if (request.mode === 'navigate') {
      const shell = (await cache.match('./index.html')) || (await cache.match('./'));
      if (shell) return shell;
    }
    throw error;
  }
}

async function staleWhileRevalidateFont(request) {
  const cache = await caches.open(FONTS_CACHE);
  const cached = await cache.match(request);
  const networkPromise = fetch(request)
    .then((response) => {
      if (response && (response.ok || response.type === 'opaque')) {
        cache.put(request, response.clone()).catch(() => {});
      }
      return response;
    })
    .catch(() => null);
  if (cached) {
    networkPromise.catch(() => {});
    return cached;
  }
  const fresh = await networkPromise;
  if (fresh) return fresh;
  return new Response('', { status: 504, statusText: 'Offline' });
}

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(PLAYGROUND_CACHE)
      .then((cache) => cache.addAll(PRECACHE_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith(PLAYGROUND_PREFIX) && key !== PLAYGROUND_CACHE)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (shouldBypassServiceWorker(request)) return;

  let url = null;
  try {
    url = new URL(request.url);
  } catch (error) {
    return;
  }

  if (url.origin === self.location.origin) {
    event.respondWith(networkFirstShell(request));
    return;
  }

  if (url.hostname === 'fonts.googleapis.com' || url.hostname === 'fonts.gstatic.com') {
    event.respondWith(staleWhileRevalidateFont(request));
    return;
  }

  // Other cross-origin requests (map tiles, third-party scripts) stay network-only.
});
