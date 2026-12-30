// Browser-unit-tests voor de proef-modus van het receptscherm (static/js/sheets/recipe-detail/versies.js,
// ADR-0023, PLAN_RECEPT_VERSIES B8b).

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/versies.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('opslaan gaat live zonder schakelaar, naar de open proef, of vraagt eerst een naam', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.opslaanDoel({ versiesAan: false, recipeId: 5 }),
      m.opslaanDoel({ versiesAan: true, recipeId: null }),
      m.opslaanDoel({ versiesAan: true, recipeId: 5, openVersie: { status: 'proef' } }),
      m.opslaanDoel({ versiesAan: true, recipeId: 5, openVersie: { status: 'eerder' } }),
      m.opslaanDoel({ versiesAan: true, recipeId: 5, openVersie: null }),
    ];
  }, MOD);
  expect(r).toEqual(['live', 'live', 'proef', 'nieuw', 'nieuw']);
});

test('begin-state: versies uit, geen proef open', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return m.versieState({});
  }, MOD);
  expect(r).toMatchObject({ versiesAan: false, openVersieId: null, openVersie: null, proefNaamOpen: false, subreceptKeuzeOpen: false });
});

test('subrecept kiezen slaat niet op: eerst het gewicht', async ({ page }) => {
  // Testbakkerij 26 nov 2026: direct opslaan gaf een koppeling zonder hoeveelheid (hele subrecept).
  const r = await page.evaluate(async () => {
    const { pickerMixin } = await import('/static/js/sheets/recipe-detail/picker.js');
    const hoofddeeg = { type: 'hoofddeeg', ingredients: [] };
    let opgeslagen = 0;
    const zelf = Object.assign({}, pickerMixin, {
      cards: [hoofddeeg],
      isDirty: false,
      _hoofddeegCard() { return hoofddeeg; },
      saveStructure: async function () { opgeslagen += 1; },
      reloadAfterSave: async function () { opgeslagen += 1; },
    });
    const ok = await zelf.chooseSubrecipe({ id: 9, name: 'Desem', used_in: 0 });
    const { childrenMixin } = await import('/static/js/sheets/recipe-detail/children.js');
    // Inhoud nog niet geladen: niet bewerkbaar tot na opslaan (anders vervangt hij het subrecept).
    const bewerkbaar = childrenMixin.canEditRows(zelf.cards[1]);
    return [ok, opgeslagen, zelf.cards.length, hoofddeeg.ingredients.length, zelf.isDirty, bewerkbaar];
  });
  expect(r).toEqual([true, 0, 2, 1, true, false]);
});

test('subrecept dat zelf een subrecept van hier gebruikt wordt geweigerd', async ({ page }) => {
  // Sukerbole gebruikt Tarwe voordeeg, dat al in Stol zit: de eigen koppeling viel weg.
  const r = await page.evaluate(async () => {
    const { overlapMetKaarten } = await import('/static/js/sheets/recipe-detail/picker.js');
    const cards = [{ name: 'Hoofddeeg' }, { name: 'Tarwe voordeeg', linked_recipe_id: 629 }, { name: 'Roggedesem', linked_recipe_id: 671 }];
    return [
      overlapMetKaarten({ components: [{ child_recipe_id: 629 }], nested_compositions: [] }, cards),
      overlapMetKaarten({ components: [{ child_recipe_id: 5 }], nested_compositions: [{ recipe_id: 671 }] }, cards),
      overlapMetKaarten({ components: [{ child_recipe_id: 5 }], nested_compositions: [] }, cards),
      overlapMetKaarten(null, cards),
    ];
  });
  expect(r).toEqual(['Tarwe voordeeg', 'Roggedesem', null, null]);
});

test('een onthouden nieuw subrecept dat inmiddels gekoppeld is, wordt vergeten zonder vraag', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const { pickerMixin } = await import('/static/js/sheets/recipe-detail/picker.js');
    window.localStorage.setItem('rd-los-subrecept-5', JSON.stringify({ id: 9, naam: 'Desem' }));
    const zelf = Object.assign({}, pickerMixin, { recipeId: 5, cards: [{ linked_recipe_id: 9 }], losSubrecept: null });
    await zelf._losSubreceptNaLaden();
    return [zelf.losSubrecept, window.localStorage.getItem('rd-los-subrecept-5')];
  });
  expect(r).toEqual([null, null]);
});
