// Klikproef 9 dec 2026, ronde 2: een subrecept uit de kiezer zonder gewicht en dan "Proef opslaan"
// gaf in de lijstmodus `wijzigingen: []`, de toast "opgeslagen" en het subrecept was weg. Nu meldt
// het scherm "Geef X eerst een gewicht en sla dan op." en post het niets; het subrecept blijft.

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

function kaarten(rij) {
  return [
    { id: 'h', type: 'hoofddeeg', name: 'Brood', ingredients: [
      { uid: 'b', name: 'Tarwebloem', is_flour: true, amount_grams: 1000 },
      Object.assign({ uid: 'k', name: 'Roggedesem', childRef: { cardId: 'r', type: 'existing', recipeId: 9 } }, rij),
    ] },
    { id: 'r', type: 'voorbereiding', name: 'Roggedesem', linked_recipe_id: 9, _nogNietGeladen: true, ingredients: [] },
  ];
}

test('koppelZonderGewicht: gekozen zonder gewicht, getypt in de lijst, opgeslagen', async ({ page }) => {
  const r = await page.evaluate(async (k) => {
    const g = await import('/static/js/sheets/recipe-detail/getypt.js');
    const zet = (rij) => JSON.parse(JSON.stringify(k)).map((c) => (c.id === 'h' ? Object.assign(c, { ingredients: [c.ingredients[0], Object.assign(c.ingredients[1], rij)] }) : c));
    const opgeslagen = zet({});
    opgeslagen[1]._nogNietGeladen = false;
    return {
      leeg: g.koppelZonderGewicht(zet({ _nieuwKoppel: true }), []),
      lijst: g.koppelZonderGewicht(zet({ _nieuwKoppel: true, _nieuwSleutel: 'nieuw-1' }), [{ veld: 'nieuw_koppel', sleutel: 'nieuw-1', waarde: 100 }]),
      bestaand: g.koppelZonderGewicht(opgeslagen, []),
    };
  }, kaarten({}));
  expect(r).toEqual({ leeg: 'Roggedesem', lijst: null, bestaand: null });
});

async function proef(page, rij, lijst) {
  return page.evaluate(async ([k, l]) => {
    const v = await import('/static/js/sheets/recipe-detail/versies.js');
    const g = await import('/static/js/sheets/recipe-detail/getypt.js');
    const log = { posts: 0, toasts: [] };
    window.fetch = () => { log.posts += 1; return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ bijgewerkt: 'x' }) }); };
    window.showToast = (t, m) => log.toasts.push(m);
    const staat = Object.assign({}, g.getyptMixin, v.versiesMixin, {
      cards: k, _lijst: l, recipeId: 5, isDirty: true, prodDirty: false, isSaving: false,
      openVersie: { id: 3, status: 'proef', naam: 'p', bijgewerkt: 'x' },
      lijstModus: () => true, reloadAfterSave: async () => {},
    });
    await staat._bewaarProef({});
    log.kaarten = staat.cards.length;
    return log;
  }, [kaarten(rij), lijst || []]);
}

test('proef opslaan met een gekozen subrecept zonder gewicht post niets en houdt het subrecept', async ({ page }) => {
  const log = await proef(page, { _nieuwKoppel: true });
  expect(log.posts).toBe(0);
  expect(log.toasts).toEqual(['Geef Roggedesem eerst een gewicht en sla dan op.']);
  expect(log.kaarten).toBe(2);
});

test('proef opslaan met een getypt gewicht in de lijst post wel', async ({ page }) => {
  const log = await proef(page, { _nieuwKoppel: true, _nieuwSleutel: 'nieuw-1' },
    [{ veld: 'nieuw_koppel', sleutel: 'nieuw-1', waarde: 100, eenheid: 'g', kind: 9 }]);
  expect(log.posts).toBe(1);
  expect(log.toasts).toEqual(['Proef “p” opgeslagen']);
});

test('gewoon opslaan (lijstmodus) post niets bij een gekozen subrecept zonder gewicht', async ({ page }) => {
  const r = await page.evaluate(async (k) => {
    const s = await import('/static/js/sheets/recipe-detail/save.js');
    const g = await import('/static/js/sheets/recipe-detail/getypt.js');
    let posts = 0;
    window.fetch = () => { posts += 1; return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) }); };
    const staat = Object.assign({}, g.getyptMixin, s.saveMixin, { cards: k, _lijst: [], recipeId: 5, lijstModus: () => true });
    const ok = await staat._postOpslaan(true, false);
    return { ok, posts };
  }, kaarten({ _nieuwKoppel: true }));
  expect(r).toEqual({ ok: false, posts: 0 });
});
