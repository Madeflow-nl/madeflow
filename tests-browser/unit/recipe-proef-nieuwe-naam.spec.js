// Koude blik ecee1cee7, M2: opslaan naar een proef liep langs de controle op nieuwe ingrediëntnamen.
// Annuleren in de modal moet ook daar betekenen: niets opslaan en niets aanmaken.

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

async function draai(page, antwoord, roep) {
  return page.evaluate(async ([ok, functie]) => {
    const m = await import('/static/js/sheets/recipe-detail/versies.js');
    const log = { gecontroleerd: 0, bewaard: 0, posts: 0 };
    window.fetch = () => { log.posts += 1; return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ id: 7, nummer: 2 }) }); };
    const staat = Object.assign({}, m.versiesMixin, {
      versiesAan: true, recipeId: 5, isDirty: true, prodDirty: false, isSaving: false,
      openVersie: functie === 'saveAll' ? { id: 3, status: 'proef' } : null,
      proefNaam: 'meer water', inLeesStand: () => false,
      controleerNieuweNamen: async () => { log.gecontroleerd += 1; return ok; },
      _bewaarProef: async () => { log.bewaard += 1; },
    });
    await staat[functie]();
    return log;
  }, [antwoord, roep]);
}

test('proef opslaan: geannuleerde nieuwe naam slaat niets op', async ({ page }) => {
  expect(await draai(page, false, 'saveAll')).toEqual({ gecontroleerd: 1, bewaard: 0, posts: 0 });
});

test('proef opslaan: namen in orde, dan opslaan', async ({ page }) => {
  expect(await draai(page, true, 'saveAll')).toEqual({ gecontroleerd: 1, bewaard: 1, posts: 0 });
});

test('nieuwe proef maken: geannuleerde nieuwe naam maakt geen proef aan', async ({ page }) => {
  expect(await draai(page, false, 'maakProefEnBewaar')).toEqual({ gecontroleerd: 1, bewaard: 0, posts: 0 });
});
