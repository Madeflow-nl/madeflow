// Browser-unit-test voor het pincode-toetsenblok van de kassa in de paginataal (BO02T003):
// static/js/kassa/pinpad.js. NL blijft woordelijk gelijk (ook zonder catalogus).

const { test, expect } = require('@playwright/test');

async function stapTekst(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    document.body.innerHTML = `
      <form data-pinpad>
        <div data-step></div><div data-prompt></div>
        <div data-pin-dots><span class="k-pin-dot"></span><span class="k-pin-dot"></span></div>
        <input class="k-pin-fallback" data-step-prompt="een">
        <input class="k-pin-fallback" data-step-prompt="twee">
      </form>`;
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/pinpad.js' });
  return page.locator('[data-step]').textContent();
}

test('BO02T003 NL zonder catalogus: Stap 1 van 2 woordelijk gelijk', async ({ page }) => {
  expect(await stapTekst(page, null)).toBe('Stap 1 van 2');
});

test('BO02T003 EN uit de catalogus', async ({ page }) => {
  const tekst = await stapTekst(page, { 'Stap %(stap)s van %(totaal)s': 'Step %(stap)s of %(totaal)s' });
  expect(tekst).toBe('Step 1 of 2');
});

test('BO02T003 FR uit de catalogus', async ({ page }) => {
  const tekst = await stapTekst(page, { 'Stap %(stap)s van %(totaal)s': 'Étape %(stap)s sur %(totaal)s' });
  expect(tekst).toBe('Étape 1 sur 2');
});
