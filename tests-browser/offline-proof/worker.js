// Alleen een publieke synthetische shell. Geen persoonsgegevens, auth of API-cache.
const CACHE = 'offline-proof-c08-v1';
const ROUTES = new Set(['/', '/klanten', '/orders']);
const ASSETS = ['/fixture.html', ...(self.PROOF_ASSETS || [])];

async function hashResponse(response) {
  const digest = await crypto.subtle.digest('SHA-256', await response.arrayBuffer());
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
}

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await cache.addAll(ASSETS);
    const assets = {};
    for (const path of ASSETS) assets[path] = await hashResponse(await cache.match(path));
    await cache.put('/manifest', new Response(JSON.stringify({
      version: 'c08-v1', hash: assets['/fixture.html'], assets,
    })));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

async function verifiedAssets() {
  const cache = await caches.open(CACHE);
  const manifest = await (await cache.match('/manifest'))?.json();
  if (manifest?.version !== 'c08-v1' || JSON.stringify(Object.keys(manifest.assets).sort())
    !== JSON.stringify([...ASSETS].sort())) throw new Error('Onvolledig manifest');
  const responses = new Map();
  for (const path of ASSETS) {
    const response = await cache.match(path);
    if (!response?.ok || await hashResponse(response.clone()) !== manifest.assets[path]) {
      throw new Error('Onvolledige assets');
    }
    responses.set(path, response);
  }
  return responses;
}

self.addEventListener('fetch', event => {
  event.respondWith((async () => {
    const url = new URL(event.request.url);
    if (event.request.method === 'GET' && url.origin === self.location.origin
      && (self.PROOF_RESOURCES || []).includes(url.pathname)) return fetch(event.request);
    const page = event.request.mode === 'navigate' && ROUTES.has(url.pathname);
    const asset = ASSETS.includes(url.pathname) && url.pathname !== '/fixture.html';
    if (event.request.method !== 'GET' || url.origin !== self.location.origin || !(page || asset)) {
      return new Response('Niet beschikbaar in deze proef.', { status: 503 });
    }
    try {
      const responses = await verifiedAssets();
      return responses.get(page ? '/fixture.html' : url.pathname);
    } catch { /* Ontbrekend of onleesbaar bewijs blijft gesloten. */ }
    return new Response('Niet voorbereid', { status: 503 });
  })());
});
