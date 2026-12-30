/* MadeFlow backoffice: offline lezen (service worker, versie {{ versie }}).
 *
 * Netwerk eerst. Lukt het netwerk, dan bewaart de worker een kopie van leespagina's
 * (bestellingen, bakplanning, dashboard) en van statische bestanden. Valt het netwerk
 * weg, dan toont hij de bewaarde kopie. Schrijven (POST e.d.) gaat altijd langs.
 * Uitloggen, een verlopen sessie of een kopie ouder dan zeven dagen wist de kopie.
 * Zie docs/features/backoffice-offline-lezen.md.
 */
'use strict';

const VERSIE = '{{ versie }}';
const PREFIX = 'mf-offline-';
const CACHE = PREFIX + VERSIE;
const STEMPEL = 'X-MF-Bewaard';
const MAX_LEEFTIJD_MS = 7 * 24 * 60 * 60 * 1000;
const NETWERK_GEDULD_MS = 6000;
{% if kassa %}// Kassa: de shell en de productkiezer, zodat herladen zonder verbinding werkt. De shell wacht
// met een bewaarde kopie maar kort op het netwerk: direct bruikbaar bij slechte wifi (COMMIT_9).
const NAVIGATIE_GEDULD_MS = 1500;
// Niet warm houden: de shell is de pagina zelf en wordt bij elke navigatie al bewaard. Een
// extra haalbeurt nam bij slechte wifi de lijn in beslag die de kiezer nodig had.
const WARM_PAGINAS = [];
const LEES_PREFIXEN = [
  '/orders/api/picker-products/', '/orders/api/picker-categories/',
  '/orders/api/free-line-config/', '/branding/',
];
const NOOIT_BEWAREN = [
  '/login', '/logout', '/pin/', '/wachtwoord-instellen/', '/api/', '/offline-sw.js',
];
const SESSIE_WEG = ['/login/', '/pin/'];
{% else %}const WARM_PAGINAS = ['/', '/orders/', '/production/'];
const LEES_PREFIXEN = ['/orders/', '/production/'];
const NOOIT_BEWAREN = [
  '/login', '/logout', '/account/', '/admin', '/platform', '/kassa',
  '/offline-sw.js', '/notifications/', '/api/support',
];
const SESSIE_WEG = ['/login/', '/account/2fa/'];
const NAVIGATIE_GEDULD_MS = NETWERK_GEDULD_MS;
{% endif %}

// Navigaties die uit de kopie kwamen, zodat de pagina kan vragen van wanneer ze is.
const uitKopie = new Map();

self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const namen = await caches.keys();
    await Promise.all(
      namen.filter((n) => n.startsWith(PREFIX) && n !== CACHE).map((n) => caches.delete(n))
    );
    await self.clients.claim();
  })());
});

function begintMet(pad, lijst) {
  return lijst.some((p) => pad === p || pad.startsWith(p));
}

function magBewaren(url) {
  if (begintMet(url.pathname, NOOIT_BEWAREN)) return false;
  return url.pathname === '/' || begintMet(url.pathname, LEES_PREFIXEN);
}

async function wis() {
  uitKopie.clear();
  const namen = await caches.keys();
  await Promise.all(namen.filter((n) => n.startsWith(PREFIX)).map((n) => caches.delete(n)));
}

function sessieWeg(response) {
  if (!response.redirected) return false;
  const pad = new URL(response.url).pathname;
  return SESSIE_WEG.some((p) => pad.startsWith(p));
}

async function bewaar(request, response) {
  if (!response.ok || response.type !== 'basic' || response.redirected) return;
  const kopie = response.clone();
  const headers = new Headers(kopie.headers);
  headers.set(STEMPEL, String(Date.now()));
  const body = await kopie.blob();
  const cache = await caches.open(CACHE);
  await cache.put(request, new Response(body, {
    status: kopie.status, statusText: kopie.statusText, headers,
  }));
}

async function uitCache(request) {
  const cache = await caches.open(CACHE);
  const gevonden = await cache.match(request, { ignoreVary: true });
  if (!gevonden) return null;
  const bewaard = Number(gevonden.headers.get(STEMPEL) || 0);
  if (!bewaard || Date.now() - bewaard > MAX_LEEFTIJD_MS) {
    await cache.delete(request, { ignoreVary: true });
    return null;
  }
  return { response: gevonden, bewaard };
}

function metGeduld(belofte, geduld) {
  return new Promise((resolve, reject) => {
    const wekker = setTimeout(() => reject(new Error('geen antwoord')), geduld);
    belofte.then(
      (r) => { clearTimeout(wekker); resolve(r); },
      (e) => { clearTimeout(wekker); reject(e); }
    );
  });
}

async function meldAanPaginas(bewaard) {
  const paginas = await self.clients.matchAll({ type: 'window' });
  paginas.forEach((p) => p.postMessage({ type: 'mf-offline-kopie', bewaard }));
}

function offlinePagina() {
  const html = '<!doctype html><html lang="nl"><head><meta charset="utf-8">'
    + '<meta name="viewport" content="width=device-width, initial-scale=1">'
    + '<title>Offline</title><style>body{font-family:system-ui,sans-serif;max-width:32rem;'
    + 'margin:4rem auto;padding:0 1rem;color:#2b2b2b}a{color:inherit}</style></head><body>'
    + '<h1>Je bent offline</h1>'
    + '<p>Deze pagina is nog niet bewaard op dit apparaat. Bewaard zijn:</p>'
    + '<ul><li><a href="/orders/">Bestellingen</a></li>'
    + '<li><a href="/production/">Bakplanning</a></li></ul>'
    + '<p>Zodra je weer online bent werkt alles zoals altijd.</p></body></html>';
  return new Response(html, {
    status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' },
  });
}

async function netwerkEerst(event) {
  const request = event.request;
  const netwerk = fetch(request);
  try {
    const geduld = request.mode === 'navigate' ? NAVIGATIE_GEDULD_MS : NETWERK_GEDULD_MS;
    const response = await metGeduld(netwerk, geduld);
    if (sessieWeg(response)) {
      await wis();
    } else {
      event.waitUntil(bewaar(request, response));
      if (request.mode === 'navigate') uitKopie.delete(request.url);
    }
    return response;
  } catch (fout) {
    const kopie = await uitCache(request);
    if (kopie) {
      if (request.mode === 'navigate') {
        uitKopie.set(request.url, kopie.bewaard);
      } else {
        event.waitUntil(meldAanPaginas(kopie.bewaard));
      }
      // Een trage server antwoordt misschien nog: ververs dan de kopie voor de volgende keer.
      event.waitUntil(
        netwerk.then((r) => (sessieWeg(r) ? wis() : bewaar(request, r))).catch(() => {})
      );
      return kopie.response;
    }
    // Geen kopie: alleen het geduld is op, niet het netwerk. Wacht dan gewoon op het
    // antwoord. Een fout hier liet de kassa leeg terwijl de server na 11 s wel antwoordde
    // (iPad, 20 nov 2026). Pas een echte netwerkfout geeft de offline-uitleg of de fout.
    try {
      const response = await netwerk;
      if (sessieWeg(response)) {
        await wis();
      } else {
        event.waitUntil(bewaar(request, response));
      }
      return response;
    } catch (netwerkFout) {
      if (request.mode === 'navigate') return offlinePagina();
      throw netwerkFout;
    }
  }
}

async function statisch(event) {
  const request = event.request;
  const kopie = await uitCache(request);
  if (kopie) return kopie.response;
  const response = await fetch(request);
  event.waitUntil(bewaar(request, response));
  return response;
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.method !== 'GET') {
    if (url.pathname.startsWith('/logout')) event.waitUntil(wis());
    return;
  }
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(statisch(event));
  } else if (magBewaren(url)) {
    event.respondWith(netwerkEerst(event));
  } else if (request.mode === 'navigate' && !begintMet(url.pathname, NOOIT_BEWAREN)) {
    // Niet bewaarde pagina: gewoon het netwerk, offline een nette uitleg.
    event.respondWith(fetch(request).catch(() => offlinePagina()));
  }
});

async function warm() {
  const cache = await caches.open(CACHE);
  await Promise.all(WARM_PAGINAS.map(async (pad) => {
    try {
      const response = await fetch(pad, { credentials: 'same-origin' });
      if (sessieWeg(response)) {
        await wis();
        return;
      }
      await bewaar(new Request(pad), response);
    } catch (e) {
      // offline of server weg: de bestaande kopie blijft staan
    }
  }));
  return cache;
}

self.addEventListener('message', (event) => {
  const data = event.data || {};
  if (data.type === 'mf-offline-warm') {
    event.waitUntil(warm());
  } else if (data.type === 'mf-offline-wis') {
    event.waitUntil(wis());
  } else if (data.type === 'mf-offline-stand' && event.source) {
    const bron = event.source;
    event.waitUntil((async () => {
      let bewaard = uitKopie.get(data.url) || null;
      if (!bewaard && data.offline) {
        const kopie = await uitCache(new Request(data.url));
        bewaard = kopie ? kopie.bewaard : null;
      }
      bron.postMessage({ type: 'mf-offline-stand', bewaard });
    })());
  }
});
