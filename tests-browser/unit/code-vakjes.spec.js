// Browser-unit-test voor static/js/code-vakjes.js: de code van zes cijfers als zes vakjes
// (tweestaps instellen). Het echte veld blijft bestaan en krijgt de cijfers uit de vakjes.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/code-vakjes.spec.js

const { test, expect } = require('@playwright/test');

async function scherm(page) {
  await page.goto('/');
  await page.evaluate(() => {
    document.body.innerHTML = '<form><label for="id_code">Code van 6 cijfers</label>'
      + '<input type="text" name="code" id="id_code" maxlength="6" data-code-vakjes required autofocus>'
      + '<button type="submit">Inschakelen</button></form>';
  });
  await page.addScriptTag({ url: '/static/js/code-vakjes.js' });
}

const stand = (page) => page.evaluate(() => ({
  vakjes: [...document.querySelectorAll('.code-vakje')].map((v) => v.value).join('|'),
  waarde: document.querySelector('input[name="code"]').value,
  focus: [...document.querySelectorAll('.code-vakje')].indexOf(document.activeElement),
}));

test('zes vakjes; het echte veld is verborgen en het label wijst naar het eerste vakje', async ({ page }) => {
  await scherm(page);
  expect(await page.locator('.code-vakje').count()).toBe(6);
  expect(await page.evaluate(() => ({
    soort: document.querySelector('input[name="code"]').type,
    velden: document.querySelectorAll('input[name="code"]').length,
    eerste: document.querySelector('.code-vakje').id,
    aangeboden: document.querySelector('.code-vakje').getAttribute('autocomplete'),
    toetsen: document.querySelector('.code-vakje').getAttribute('inputmode'),
  }))).toEqual({ soort: 'hidden', velden: 1, eerste: 'id_code', aangeboden: 'one-time-code', toetsen: 'numeric' });
  expect((await stand(page)).focus).toBe(0);
});

test('typen vult de vakjes achter elkaar en het echte veld krijgt de code', async ({ page }) => {
  await scherm(page);
  await page.keyboard.type('123');
  expect(await stand(page)).toEqual({ vakjes: '1|2|3|||', waarde: '123', focus: 3 });
  await page.keyboard.type('456');
  expect(await stand(page)).toEqual({ vakjes: '1|2|3|4|5|6', waarde: '123456', focus: 5 });
  expect(await page.locator('.code-vakjes.is-vol').count()).toBe(1);
});

test('letters en andere tekens doen niets', async ({ page }) => {
  await scherm(page);
  await page.keyboard.type('a1-b 2');
  expect(await stand(page)).toEqual({ vakjes: '1|2||||', waarde: '12', focus: 2 });
});

test('backspace in een leeg vakje gaat een vakje terug en wist dat', async ({ page }) => {
  await scherm(page);
  await page.keyboard.type('123');
  await page.keyboard.press('Backspace');
  expect(await stand(page)).toEqual({ vakjes: '1|2||||', waarde: '12', focus: 2 });
  await page.keyboard.type('9');
  expect(await stand(page)).toEqual({ vakjes: '1|2|9|||', waarde: '129', focus: 3 });
});

test('plakken verdeelt de code over de vakjes, ook met een spatie erin', async ({ page }) => {
  await scherm(page);
  await page.evaluate(() => {
    const data = new DataTransfer();
    data.setData('text', '123 456');
    document.querySelector('.code-vakje').dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
  });
  expect(await stand(page)).toEqual({ vakjes: '1|2|3|4|5|6', waarde: '123456', focus: 5 });
});

test('een code die de telefoon in één keer in het eerste vakje zet verdeelt zich ook', async ({ page }) => {
  await scherm(page);
  await page.evaluate(() => {
    const eerste = document.querySelector('.code-vakje');
    eerste.value = '654321';
    eerste.dispatchEvent(new Event('input', { bubbles: true }));
  });
  expect(await stand(page)).toEqual({ vakjes: '6|5|4|3|2|1', waarde: '654321', focus: 5 });
});

test('zonder zes cijfers gaat het formulier niet weg', async ({ page }) => {
  await scherm(page);
  await page.keyboard.type('12');
  expect(await page.evaluate(() => document.querySelector('form').checkValidity())).toBe(false);
  await page.keyboard.type('3456');
  expect(await page.evaluate(() => document.querySelector('form').checkValidity())).toBe(true);
});
