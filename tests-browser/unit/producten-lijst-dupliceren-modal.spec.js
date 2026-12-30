// "Dupliceren" in de productlijst opent eerst een modal met alle opties; een kopie is standaard een
// concept (productowner 10 dec 2026, "6b"). "Direct zichtbaar" gaat als zichtbaar=true naar de server.

const { test, expect } = require('@playwright/test');

test('dupliceren: modal met opties, zichtbaar staat standaard uit en gaat mee naar de server', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const uit = await page.evaluate(async () => {
    const { KebabMixin } = await import('/static/js/products-list/kebab.js');
    window.showToast = () => {};
    window.gettext = (s) => s;
    const verstuurd = [];
    window.fetch = async (url, opties) => {
      verstuurd.push({ url, body: JSON.parse(opties.body) });
      return { ok: true, json: async () => ({ id: 9, name: 'Brood (kopie)' }) };
    };
    const lijst = Object.assign({}, KebabMixin, {
      closeMenu() {}, closeActionSheet() {}, fetchProducts() {}, _csrfToken: () => 'x',
      showDuplicate: false, dupProduct: null,
    });
    lijst.duplicateProduct({ id: 5, name: 'Brood' });
    const open = { modal: lijst.showDuplicate, naam: lijst.dupName, zichtbaar: lijst.dupZichtbaar };
    lijst.confirmDuplicate();
    await new Promise((r) => setTimeout(r, 30));
    const eerste = verstuurd[0];
    lijst.duplicateProduct({ id: 5, name: 'Brood' });
    lijst.dupZichtbaar = true;
    lijst.dupCopyRecipe = true;
    lijst.confirmDuplicate();
    await new Promise((r) => setTimeout(r, 30));
    return { open, eerste, tweede: verstuurd[1], dicht: lijst.showDuplicate };
  });
  expect(uit.open).toEqual({ modal: true, naam: 'Brood (kopie)', zichtbaar: false });
  expect(uit.eerste.url).toBe('/api/products/manage/5/duplicate/');
  expect(uit.eerste.body).toEqual({
    name: 'Brood (kopie)', copy_prices: true, copy_categories: true, copy_recipe: false, zichtbaar: false,
  });
  expect(uit.tweede.body.zichtbaar).toBe(true);
  expect(uit.tweede.body.copy_recipe).toBe(true);
  expect(uit.dicht).toBe(false);
});
