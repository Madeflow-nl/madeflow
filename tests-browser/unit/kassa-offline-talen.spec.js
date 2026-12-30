// Browser-unit-test voor de offline- en sessiemeldingen van de kassa in de paginataal (BO15T007, BO15T008):
// static/js/kassa/wachtrij.js en static/js/offline-lezen.js. NL blijft woordelijk gelijk (ook zonder
// catalogus); een andere taal krijgt hele zinnen uit de catalogus, met het meervoud van die taal.

const { test, expect } = require('@playwright/test');

const FR = {
  gettext: {
    'Offline.': 'Hors ligne.',
    'Geen verbinding met MadeFlow.': 'Pas de connexion avec MadeFlow.',
    'Je ziet de bewaarde stand van %(tijd)s.': 'Vous voyez la version enregistrée le %(tijd)s.',
    'Wijzigen kan pas als je weer online bent.': 'Vous ne pourrez modifier qu’une fois de nouveau en ligne.',
  },
  plural: {
    '%(aantal)s verkoop wacht op verbinding met MadeFlow.': [
      '%(aantal)s vente en attente de connexion avec MadeFlow.',
      '%(aantal)s ventes en attente de connexion avec MadeFlow.',
    ],
    '%(aantal)s verkoop wacht: de kassa is uitgelogd. Herlaad de kassa en voer je PIN in, dan gaan ze vanzelf door.': [
      '%(aantal)s vente en attente : la caisse est déconnectée.',
      '%(aantal)s ventes en attente : la caisse est déconnectée.',
    ],
    '%(aantal)s verkoop wacht: MadeFlow geeft even een fout. Ze gaan vanzelf door; blijft dit staan, bel MadeFlow.': [
      '%(aantal)s vente en attente : MadeFlow signale une erreur.',
      '%(aantal)s ventes en attente : MadeFlow signale une erreur.',
    ],
    '%(aantal)s offline verkoop is geweigerd, kijk in Geschiedenis of bel MadeFlow.': [
      '%(aantal)s vente hors ligne a été refusée.',
      '%(aantal)s ventes hors ligne ont été refusées.',
    ],
  },
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    localStorage.clear();
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus.gettext[s] || s,
        // Frans: 0 en 1 zijn enkelvoud.
        ngettext: (een, meer, n) => {
          const eigen = catalogus.plural[een];
          if (eigen) return n > 1 ? eigen[1] : eigen[0];
          return n === 1 ? een : meer;
        },
      };
    }
    document.body.setAttribute('data-offline-kassa', '1');
    const el = document.createElement('div');
    el.id = 'kassa-wachtrij';
    document.body.appendChild(el);
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/wachtrij.js' });
}

// Zet verkopen in de wachtrij; 'reden' komt uit het antwoord van de server bij versturen.
async function melding(page, wachtend, probleem, status) {
  return page.evaluate(async ({ wachtend, probleem, status }) => {
    const lijst = [];
    for (let i = 0; i < wachtend; i++) lijst.push({ payload: { idempotency_key: 'w' + i }, status: 'wacht' });
    for (let i = 0; i < probleem; i++) lijst.push({ payload: { idempotency_key: 'p' + i }, status: 'probleem' });
    localStorage.setItem('mf-kassa-wachtrij-v1', JSON.stringify(lijst));
    if (status) {
      window.fetch = () => Promise.resolve({ ok: false, status: status, type: 'basic' });
      await window.kassaWachtrij.verstuur();
    } else {
      await window.kassaWachtrij.verstuur();
    }
    return document.getElementById('kassa-wachtrij').textContent;
  }, { wachtend, probleem, status });
}

test('BO15T007 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  expect(await melding(page, 1, 0, 500)).toBe(
    '1 verkoop wacht: MadeFlow geeft even een fout. Ze gaan vanzelf door; blijft dit staan, bel MadeFlow.'
  );
  expect(await melding(page, 2, 0, 401)).toBe(
    '2 verkopen wachten: de kassa is uitgelogd. Herlaad de kassa en voer je PIN in, dan gaan ze vanzelf door.'
  );
  expect(await melding(page, 2, 1, 500)).toContain(
    ' 1 offline verkoop is geweigerd, kijk in Geschiedenis of bel MadeFlow.'
  );
  expect(await melding(page, 0, 3, null)).toBe(
    '3 offline verkopen zijn geweigerd, kijk in Geschiedenis of bel MadeFlow.'
  );
});

test('BO15T007 FR uit de catalogus: hele zinnen met het Franse meervoud', async ({ page }) => {
  await boot(page, FR);
  expect(await melding(page, 1, 0, 500)).toBe('1 vente en attente : MadeFlow signale une erreur.');
  expect(await melding(page, 2, 0, 401)).toBe('2 ventes en attente : la caisse est déconnectée.');
  expect(await melding(page, 2, 1, 500)).toBe(
    '2 ventes en attente : MadeFlow signale une erreur. 1 vente hors ligne a été refusée.'
  );
  expect(await melding(page, 0, 3, null)).toBe('3 ventes hors ligne ont été refusées.');
});

async function balk(page, catalogus, bewaard) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus.gettext[s] || s };
    document.documentElement.lang = catalogus ? 'fr' : 'nl';
    document.body.setAttribute('data-offline-sw', '/offline-sw.js');
    Object.defineProperty(navigator, 'onLine', { get: () => false });
    const el = document.createElement('div');
    el.id = 'offline-balk';
    el.innerHTML = '<span data-offline-tekst></span>';
    document.body.appendChild(el);
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/offline-lezen.js' });
  return page.evaluate((bewaard) => {
    if (bewaard) {
      navigator.serviceWorker.dispatchEvent(
        new MessageEvent('message', { data: { type: 'mf-offline-stand', bewaard: 1700000000000 } })
      );
    }
    return document.querySelector('[data-offline-tekst]').textContent;
  }, bewaard);
}

test('BO15T008 offline-balk: NL woordelijk gelijk, FR uit de catalogus', async ({ page }) => {
  expect(await balk(page, null, false)).toBe('Offline. Wijzigen kan pas als je weer online bent.');
  expect(await balk(page, FR, false)).toBe('Hors ligne. Vous ne pourrez modifier qu’une fois de nouveau en ligne.');
  const nl = await balk(page, null, true);
  expect(nl).toMatch(/^Offline\. Je ziet de bewaarde stand van .+\. Wijzigen kan pas als je weer online bent\.$/);
  const fr = await balk(page, FR, true);
  expect(fr).toMatch(/^Hors ligne\. Vous voyez la version enregistrée le .+\. Vous ne pourrez modifier/);
});
