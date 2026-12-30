/* MadeFlow backoffice: offline lezen staat uit voor deze bakkerij.
 * Deze worker wist de bewaarde kopie en meldt zichzelf af.
 * Zie docs/features/backoffice-offline-lezen.md.
 */
'use strict';

self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const namen = await caches.keys();
    await Promise.all(
      namen.filter((n) => n.startsWith('mf-offline-')).map((n) => caches.delete(n))
    );
    await self.registration.unregister();
  })());
});
