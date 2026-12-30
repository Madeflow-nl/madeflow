// Nieuw ingrediënt in het receptscherm: een getypte naam die nog geen ingrediënt is opent de modal,
// geannuleerd maakt niets aan en blokkeert opslaan, en de melding "N ingrediënten nog aanvullen".
// Pure bedrading uit static/js/sheets/recipe-detail/aanvullen.js met gestubde fetch en modal.

const { test, expect } = require('@playwright/test');

const MODULE = '/static/js/sheets/recipe-detail/aanvullen.js';
const NIEUW = { bestaat: null, bedoel: null };

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

/** Voer `code` uit met een nep-scherm (mixins + logboek) en gestubde fetch/modal. */
function draai(page, opties, code) {
  return page.evaluate(async ({ mod, opties, code }) => {
    const m = await import(mod);
    const log = { fetches: [], modals: [], gekozen: [], dirty: 0, rijen: 0 };
    window.fetch = (url) => {
      log.fetches.push(decodeURIComponent(url.split('name=')[1] || ''));
      if (opties.fetchFout) return Promise.reject(new Error('offline'));
      return Promise.resolve({ ok: true, json: () => Promise.resolve(opties.voorstel) });
    };
    window.NieuwIngredientModal = {
      open: (o) => { log.modals.push(o.naam); return Promise.resolve(opties.modal); },
    };
    const staat = Object.assign({
      cards: opties.cards || [],
      lastDetail: opties.lastDetail || null,
            markDirty() { log.dirty += 1; },
      addRowAny() { log.rijen += 1; },
      closeIngredientAutocomplete() {},
    }, m.nieuwIngredientMixin, m.aanvullenMixin);
    // eslint-disable-next-line no-new-func
    const uit = await new Function('staat', 'log', `return (async () => { ${code} })();`)(staat, log);
    return { uit, log };
  }, { mod: MODULE, opties, code });
}

const rij = (extra) => Object.assign({ uid: 'u1', name: 'Tonkabonen', ingredient_id: null }, extra || {});

test('nieuwe naam: modal opent, gemaakt ingrediënt wordt aan de regel gekoppeld', async ({ page }) => {
  const r = await draai(page, { voorstel: NIEUW, modal: { id: 42, name: 'Tonkabonen', category: 'overig', allergens: [], cost_per_kg: null } }, `
    const card = { id: 1, ingredients: [] }; const ing = (${rij.toString()})();
    const eerste = await staat.controleerNieuweNaam(card, ing);
    const tweede = await staat.controleerNieuweNaam(card, ing);
    return { eerste, tweede, ok: ing._naamOk, rij: { id: ing.ingredient_id, category: ing.category, flour: ing.is_flour } };`);
  expect(r.uit).toMatchObject({ eerste: true, tweede: true, ok: 'tonkabonen' });
  expect(r.log.modals).toEqual(['Tonkabonen']);
  expect(r.log.fetches).toEqual(['Tonkabonen']);
  expect(r.uit.rij).toEqual({ id: 42, category: 'overig', flour: false });
  expect(r.log.dirty).toBe(1);
});

test('bestaande naam: geen modal, niets aanmaken, regel krijgt soort en allergenen van het ingrediënt', async ({ page }) => {
  const r = await draai(page, { voorstel: { bestaat: { id: 3, name: 'Tonkabonen', category: 'bloem', allergens: ['gluten'], cost_per_kg: '2.50' }, bedoel: null }, modal: null }, `
    const ing = (${rij.toString()})();
    const ok = await staat.controleerNieuweNaam({ id: 1 }, ing);
    return { ok, id: ing.ingredient_id, cat: ing.category, flour: ing.is_flour, prijs: ing.cost_per_kg };`);
  expect(r.uit).toEqual({ ok: true, id: 3, cat: 'bloem', flour: true, prijs: 2.5 });
  expect(r.log.modals).toEqual([]);
});

test('Annuleren: false, tekst blijft, en de vraag komt terug', async ({ page }) => {
  const r = await draai(page, { voorstel: NIEUW, modal: null }, `
    const ing = (${rij.toString()})();
    const a = await staat.controleerNieuweNaam({ id: 1 }, ing);
    const b = await staat.controleerNieuweNaam({ id: 1 }, ing);
    return { a, b, naam: ing.name, ok: ing._naamOk || null };`);
  expect(r.uit).toEqual({ a: false, b: false, naam: 'Tonkabonen', ok: null });
  expect(r.log.modals).toEqual(['Tonkabonen', 'Tonkabonen']);
  expect(r.log.gekozen).toEqual([]);
});

test('Ja op bedoel-je koppelt het bestaande ingrediënt', async ({ page }) => {
  const r = await draai(page, { voorstel: { bestaat: null, bedoel: { id: 7, name: 'Manitobabloem' } }, modal: { id: 7, name: 'Manitobabloem', category: 'bloem', allergens: ['gluten'], cost_per_kg: null, bestaand: true } }, `
    const ing = (${rij.toString()})({ name: 'Manitoba bloem' });
    const ok = await staat.controleerNieuweNaam({ id: 1 }, ing);
    return { ok, naam: ing._naamOk, id: ing.ingredient_id, cat: ing.category, flour: ing.is_flour, allergens: ing.allergens };`);
  expect(r.uit).toMatchObject({ ok: true, naam: 'manitobabloem' });
  expect(r.uit.id).toBe(7);
  expect(r.uit.cat).toBe('bloem');
  expect(r.uit.flour).toBe(true);
  expect(r.uit.allergens).toEqual(['gluten']);
});

test('regels die geen losse naam zijn worden overgeslagen; een getypte naam op een gekoppelde regel niet', async ({ page }) => {
  const getypt = await draai(page, { voorstel: NIEUW, modal: null }, `
    return await staat.controleerNieuweNaam({ id: 1 }, (${rij.toString()})({ ingredient_id: 5, _getypt: true }));`);
  expect(getypt.uit).toBe(false);
  expect(getypt.log.modals).toEqual(['Tonkabonen']);
  const r = await draai(page, { voorstel: NIEUW, modal: null }, `
    const uit = [];
    uit.push(await staat.controleerNieuweNaam({ id: 1 }, (${rij.toString()})({ ingredient_id: 5 })));
    uit.push(await staat.controleerNieuweNaam({ id: 1 }, (${rij.toString()})({ childRef: { type: 'existing' } })));
    uit.push(await staat.controleerNieuweNaam({ id: 1 }, (${rij.toString()})({ inherited: true })));
    uit.push(await staat.controleerNieuweNaam({ id: 1 }, (${rij.toString()})({ name: '   ' })));
    return uit;`);
  expect(r.uit).toEqual([true, true, true, true]);
  expect(r.log.fetches).toEqual([]);
});

test('geen antwoord van de server: oude gedrag, geen modal', async ({ page }) => {
  const r = await draai(page, { fetchFout: true, modal: null }, `
    return await staat.controleerNieuweNaam({ id: 1 }, (${rij.toString()})());`);
  expect(r.uit).toBe(true);
  expect(r.log.modals).toEqual([]);
});

test('opslaan-poort: eerste geannuleerde naam stopt de controle', async ({ page }) => {
  const r = await draai(page, {
    voorstel: NIEUW, modal: null,
    cards: [{ id: 1, ingredients: [{ uid: 'a', name: 'Eerste', ingredient_id: 4 }, { uid: 'b', name: 'Tweede' }, { uid: 'c', name: 'Derde' }] }],
  }, `return await staat.controleerNieuweNamen();`);
  expect(r.uit).toBe(false);
  expect(r.log.modals).toEqual(['Tweede']);
});

test('opslaan-poort: alle namen in orde geeft true', async ({ page }) => {
  const r = await draai(page, {
    voorstel: { bestaat: { id: 1, name: 'x' } }, modal: null,
    cards: [{ id: 1, ingredients: [{ uid: 'a', name: 'Tweede' }] }, { id: 2, ingredients: [{ uid: 'b', name: 'Derde' }] }],
  }, `return await staat.controleerNieuweNamen();`);
  expect(r.uit).toBe(true);
});

test('Enter: de volgende regel komt pas na een goede naam', async ({ page }) => {
  const goed = await draai(page, { voorstel: { bestaat: { id: 1, name: 'x' } }, modal: null }, `
    await staat.naamAfrondenEnVolgende({ id: 1 }, (${rij.toString()})()); return null;`);
  expect(goed.log.rijen).toBe(1);
  const geannuleerd = await draai(page, { voorstel: NIEUW, modal: null }, `
    await staat.naamAfrondenEnVolgende({ id: 1 }, (${rij.toString()})()); return null;`);
  expect(geannuleerd.log.rijen).toBe(0);
});

test('melding: enkelvoud, meervoud en leeg', async ({ page }) => {
  const een = await draai(page, { lastDetail: { ingredients_aanvullen: [{ id: 1, name: 'Tonkabonen' }] } }, `return staat.aanvullenTekst();`);
  expect(een.uit).toBe('1 ingrediënt nog aanvullen: Tonkabonen');
  const meer = await draai(page, { lastDetail: { ingredients_aanvullen: [{ id: 1, name: 'A' }, { id: 2, name: 'B' }] } }, `return staat.aanvullenTekst();`);
  expect(meer.uit).toBe('2 ingrediënten nog aanvullen: A, B');
  const leeg = await draai(page, {}, `return staat.sideAanvullen().length;`);
  expect(leeg.uit).toBe(0);
});

test('Opslaan terwijl de naamcontrole nog loopt: wacht en gaat door, geen tweede venster (7 dec)', async ({ page }) => {
  const r = await draai(page, { voorstel: { bestaat: { id: 3, name: 'Tonkabonen', category: 'overig', allergens: [], cost_per_kg: null }, bedoel: null }, modal: null }, `
    const ing = (${rij.toString()})();
    staat.cards = [{ id: 1, ingredients: [ing] }];
    // De regel verlaten start de controle; meteen daarna Opslaan (vroeger stil false).
    const verlaten = staat.controleerNieuweNaam(staat.cards[0], ing);
    const opslaan = await staat.controleerNieuweNamen();
    return { opslaan, verlaten: await verlaten, ok: ing._naamOk, lopend: staat._nimLopend };`);
  expect(r.uit).toEqual({ opslaan: true, verlaten: true, ok: 'tonkabonen', lopend: null });
  expect(r.log.fetches).toEqual(['Tonkabonen']);
});

test('Opslaan tijdens een geannuleerd venster: dezelfde regel geeft false zonder het venster opnieuw', async ({ page }) => {
  const r = await draai(page, { voorstel: NIEUW, modal: null }, `
    const ing = (${rij.toString()})();
    staat.cards = [{ id: 1, ingredients: [ing] }];
    const verlaten = staat.controleerNieuweNaam(staat.cards[0], ing);
    const opslaan = await staat.controleerNieuweNamen();
    return { opslaan, verlaten: await verlaten };`);
  expect(r.uit).toEqual({ opslaan: false, verlaten: false });
  expect(r.log.modals).toEqual(['Tonkabonen']);
});

test('Opslaan tijdens de controle van een andere regel: daarna wordt deze regel ook gecontroleerd', async ({ page }) => {
  const r = await draai(page, { voorstel: NIEUW, modal: { id: 9, name: 'X', category: 'overig', allergens: [], cost_per_kg: null } }, `
    const a = (${rij.toString()})({ uid: 'a', name: 'Anijs' });
    const b = (${rij.toString()})({ uid: 'b', name: 'Bonen' });
    const eerst = staat.controleerNieuweNaam({ id: 1 }, a);
    const dan = await staat.controleerNieuweNaam({ id: 1 }, b);
    return { eerst: await eerst, dan };`);
  expect(r.uit).toEqual({ eerst: true, dan: true });
  expect(r.log.modals).toEqual(['Anijs', 'Bonen']);
});

// Bakkersproef 10 dec 2026, punt 5: het keuzelijstje bleef open na Tab en lag over de knop eronder;
// een klik daarop koos stil "Water 2". Het naamveld verlaten sluit het lijstje.
test('naam verlaten: het keuzelijstje van deze regel sluit, de naam wordt gecontroleerd', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    let gesloten = 0;
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({ bestaat: { id: 1, name: 'Water', category: 'vloeistof', allergens: [] } }) });
    window.NieuwIngredientModal = { open: () => Promise.resolve(null) };
    const staat = Object.assign({
      cards: [], activeIngredientUid: 'u1', closeIngredientAutocomplete() { gesloten += 1; },
    }, m.nieuwIngredientMixin, m.aanvullenMixin);
    const ing = { uid: 'u1', name: 'Water', ingredient_id: null };
    await staat.naamVerlaten({ id: 1, ingredients: [] }, ing);
    const eigen = gesloten;
    staat.activeIngredientUid = 'u2'; // lijstje van een andere regel blijft met rust
    await staat.naamVerlaten({ id: 1, ingredients: [] }, { uid: 'u1', name: 'Water', ingredient_id: null });
    return { eigen, totaal: gesloten, id: ing.ingredient_id };
  }, MODULE);
  expect(r).toEqual({ eigen: 1, totaal: 1, id: 1 });
});
