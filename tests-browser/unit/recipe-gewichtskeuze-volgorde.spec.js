// Klikproef gewichtskeuze 10 dec 2026 (KG Busbrood A, product 1890, recept 1625), in de echte
// schermvolgorde: in een proef 90 stuks typen, de vraag verschijnt, kies b ("het product blijft
// 1063 g"). Het getypte aantal blijft 90 (was: stil 99 uit één batch), het gewicht blijft te
// wijzigen, en een nieuw aantal laat de keuze vervallen zodat de vraag terugkomt. De echte modules
// en Alpine draaien; de server is nagebootst en geeft de producten zoals rekenblad_producten.

const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const gevallen = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'fixtures', 'recept-pariteit.json'), 'utf8'));
const clone = (o) => JSON.parse(JSON.stringify(o));
const PROEF = { id: 3, status: 'proef', naam: 'Meer water', nummer: 2, bijgewerkt: '2026-12-09T10:00:00+00:00' };

function blad(geval, rekenwijze) {
  const b = clone(gevallen[geval].rekenblad);
  b.eenduidig = true;
  b.rekenwijze = rekenwijze;
  return b;
}

async function open(page, geval, server) {
  const detail = gevallen[geval].detail;
  Object.assign(server, { voorbeelden: [], proefOpslaan: [], opslaan: [] });
  await page.route('**/recipes/api/**', async (route) => {
    const v = route.request();
    const pad = new URL(v.url()).pathname;
    const basis = `/recipes/api/recipes/${detail.id}/`;
    if (pad === basis) return route.fulfill({ json: detail });
    if (pad === basis + 'rekenblad/') return route.fulfill({ json: server.rust });
    if (pad === basis + 'versies/') return route.fulfill({ json: { versies: [] } });
    if (pad === basis + 'rekenblad/voorbeeld/') {
      const body = JSON.parse(v.postData());
      server.voorbeelden.push(body);
      const a = server.voorbeeld(body, server.voorbeelden.length);
      return route.fulfill({ status: a.status || 200, json: a.json });
    }
    if (pad === basis + 'proeven/' && v.method() === 'POST') {
      server.proefMaken = (server.proefMaken || []).concat([JSON.parse(v.postData())]);
      return route.fulfill({ json: { id: 3, nummer: 4, bijgewerkt: PROEF.bijgewerkt } });
    }
    if (pad === basis + 'proeven/3/opslaan/') {
      const body = JSON.parse(v.postData());
      server.proefOpslaan.push(body);
      const a = server.proef ? server.proef(body) : { json: { id: 3, wijzigingen: [], bijgewerkt: PROEF.bijgewerkt } };
      return route.fulfill({ status: a.status || 200, json: a.json });
    }
    if (pad === basis + 'opslaan/') {
      server.opslaan.push(JSON.parse(v.postData()));
      return route.fulfill({ json: { id: detail.id, updated_at: detail.updated_at } });
    }
    return route.fulfill({ status: 400, json: { error: 'test: geen antwoord nodig' } });
  });
  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([config, index]) => {
    window.showToast = (soort, tekst) => { (window.__toasts = window.__toasts || []).push([soort, tekst]); };
    document.body.innerHTML =
      `<script id="detail-config" type="application/json">${JSON.stringify(config)}</script>` +
      '<div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, [{ recipe_id: detail.id }, INDEX]);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => staat(page, (s) => !!(s.geladen && s.calculationResult)), { timeout: 5000 }).toBe(true);
}

function staat(page, fn, arg) {
  return page.evaluate(([f, a]) => {
    const s = window.Alpine.$data(document.getElementById('root'));
    const hd = s.cards.find((c) => c.type === 'hoofddeeg');
    const rij = (naam) => hd.ingredients.find((i) => i.name === naam);
    // eslint-disable-next-line no-new-func
    return new Function('s', 'hd', 'rij', 'a', `return (${f})(s, hd, rij, a);`)(s, hd, rij, a);
  }, [fn.toString(), arg === undefined ? null : arg]);
}

function inProef(page) {
  return staat(page, (s, hd, rij, p) => { s.versiesAan = true; s.openVersie = Object.assign({}, p); s.openVersieId = p.id; }, PROEF);
}


const PRODUCT = 1890;
const IN_GEBRUIK = { id: PRODUCT, naam: 'KG Busbrood A', stuks: 100, stuks_eigen: 100, gewicht: 1063, gebakken: 1062.5, afwegen: 1250, verlies_pct: 15, per_stuk: false, uit_batch: null, gewicht_keuze: null };

// Wat de server na het voorbeeld teruggeeft, uit de getypte producten van het scherm.
function producten(body) {
  const rij = (body.producten || []).find((p) => p.product_id === PRODUCT) || {};
  if (rij.gewicht_keuze === 'stuk') {
    return [Object.assign({}, IN_GEBRUIK, { stuks: null, stuks_eigen: rij.stuks_per_batch, gebakken: 1063, afwegen: 1250.59, per_stuk: true, uit_batch: 99 })];
  }
  if (rij.stuks_per_batch === 90) {
    return [Object.assign({}, IN_GEBRUIK, { stuks: 90, stuks_eigen: 90, gebakken: 1180.56, afwegen: 1388.89, gewicht_keuze: { gewicht: 1063, batch_gewicht: 1181, stuks_voorstel: 99 } })];
  }
  return [IN_GEBRUIK];
}

test('KG Busbrood: 90 stuks, kies b, het aantal blijft 90 en een nieuw aantal vraagt opnieuw', async ({ page }) => {
  const server = {
    rust: Object.assign(blad('met_grammen', 'gram'), { producten: [IN_GEBRUIK] }),
    voorbeeld: (body) => ({ json: Object.assign(blad('met_grammen', 'gram'), { producten: producten(body) }) }),
  };
  await open(page, 'met_grammen', server);
  await inProef(page);
  await staat(page, (s, hd, rij, p) => { s.batchInvoer = true; s.rekenbladProducten = [p]; }, IN_GEBRUIK);

  // 1. In de proef 90 stuks typen: het voorbeeld rekent, de vraag verschijnt.
  await staat(page, (s) => s.maakStuksGewijzigd(s.maakRegels()[0], { value: '90' }));
  await expect.poll(() => staat(page, (s) => s.maakKeuzeVraag(s.maakRegels()[0]))).toContain('1181 g per stuk');

  // 2. Kies b: het product blijft 1063 g.
  await staat(page, (s) => s.maakKiesGewicht(s.maakRegels()[0], 'stuk'));
  await expect.poll(() => staat(page, (s) => s.maakRegels()[0].perStuk)).toBe(true);
  const naB = await staat(page, (s) => {
    const r = s.maakRegels()[0];
    return { stuks: s.maakStuksTekst(r, 1), licht: s.maakStuksVolgt(r, 1), vraag: s.maakKeuzeVraag(r), gewicht: s.maakKanGewicht(r), body: s.maakProductenBody() };
  });
  expect(naB).toEqual({
    stuks: '90', licht: false, vraag: '', gewicht: true,
    body: [{ product_id: PRODUCT, stuks_per_batch: 90, gewicht_keuze: 'stuk' }],
  });

  // 3. Proef opslaan neemt de keuze en het aantal mee.
  await staat(page, (s) => s.saveAll());
  await expect.poll(() => server.proefOpslaan.length).toBe(1);
  expect(server.proefOpslaan[0].producten).toEqual([{ product_id: PRODUCT, stuks_per_batch: 90, gewicht_keuze: 'stuk' }]);

  // 4. Na opslaan en opnieuw openen: de regel toont 90 (niet "99 uit één batch").
  await inProef(page);
  // De nagebootste detailpagina is per stuk; na het herladen zet de test per batch terug.
  await staat(page, (s) => { s.batchInvoer = true; });
  const terug = await staat(page, (s) => {
    const r = s.maakRegels()[0];
    return { stuks: s.maakStuksTekst(r, 1), gewicht: s.maakKanGewicht(r), vraag: s.maakKeuzeVraag(r) };
  });
  expect(terug).toEqual({ stuks: '90', gewicht: true, vraag: '' });
});

test('KG Busbrood: na b een nieuw aantal typen laat de keuze vervallen', async ({ page }) => {
  const server = {
    rust: Object.assign(blad('met_grammen', 'gram'), { producten: [IN_GEBRUIK] }),
    voorbeeld: (body) => ({ json: Object.assign(blad('met_grammen', 'gram'), { producten: producten(body) }) }),
  };
  await open(page, 'met_grammen', server);
  await inProef(page);
  await staat(page, (s, hd, rij, p) => { s.batchInvoer = true; s.rekenbladProducten = [p]; }, IN_GEBRUIK);
  await staat(page, (s) => s.maakStuksGewijzigd(s.maakRegels()[0], { value: '90' }));
  await expect.poll(() => staat(page, (s) => !!s.maakRegels()[0].keuze)).toBe(true);
  await staat(page, (s) => s.maakKiesGewicht(s.maakRegels()[0], 'stuk'));
  await expect.poll(() => staat(page, (s) => s.maakRegels()[0].perStuk)).toBe(true);
  // Niets stil opnieuw toegepast: met 80 stuks gaat de oude keuze niet meer mee.
  await staat(page, (s) => s.maakStuksGewijzigd(s.maakRegels()[0], { value: '80' }));
  expect(await staat(page, (s) => s.maakProductenBody())).toEqual([{ product_id: PRODUCT, stuks_per_batch: 80 }]);
});
