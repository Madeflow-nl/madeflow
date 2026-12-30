// Browser-unit-test voor het venster "Vandaag nog te koop in de bakkerij" (winkelpot).
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/vandaag-te-koop.spec.js

const { test, expect } = require('@playwright/test');

function stand(extra) {
  return Object.assign({
    zichtbaar: true,
    bijgewerkt: new Date().toISOString(),
    sluit_om: '13:00',
    broden: [
      { naam: 'Proefbrood', vrij: 8, foto: null },
      { naam: '<b>Proefrogge</b>', vrij: 1, foto: null },
    ],
    whatsapp: '31600000000',
    telefoon: '0512 000000',
    bestel_url: '/',
    bestel_dag: 'zondag',
  }, extra || {});
}

async function laad(page, antwoord, opties) {
  const o = opties || {};
  await page.goto('/');
  await page.evaluate(({ data, gezien, status }) => {
    document.body.innerHTML = '<a class="whatsapp-fab" href="#">wa</a>' +
      '<div id="vandaag-te-koop" class="vtk" hidden data-url="/stand" data-knop="Vandaag nog te koop" ' +
      'data-titel="Vandaag nog te koop in de bakkerij" data-uitleg="Zonder bestellen" data-open-tot="open tot" ' +
      'data-bijgewerkt="bijgewerkt" data-nog="nog" data-whatsapp="WhatsApp ons" data-bel="Bel de bakkerij" ' +
      'data-bestel="Bestel voor" data-bestel-vooruit="Bestel vooruit" data-sluiten="Sluiten" ' +
      'data-kies="+ Kies" data-minder="Minder" data-meer="Meer" data-reserveer="Vandaag ophalen" data-andere-dag="Ik wil voor een andere dag bestellen" ' +
      'data-brood="brood" data-broden="broden"></div>';
    sessionStorage.clear();
    if (gezien) sessionStorage.setItem('vandaag-te-koop-gezien', '1');
    window.fetch = () => Promise.resolve({ ok: status === 200, status, json: () => Promise.resolve(data) });
  }, { data: antwoord, gezien: !!o.gezien, status: o.status || 200 });
  await page.addStyleTag({ url: '/static/webshop/css/components/_vandaag-te-koop.css' });
  await page.addScriptTag({ url: '/static/js/webshop/vandaag-te-koop.js' });
  await page.waitForTimeout(100);
}

test('begin van een bezoek: venster opent met tegels en knoppen', async ({ page }) => {
  await laad(page, stand());
  // De wortel heeft zelf geen afmeting (alles erin zweeft); het hidden-attribuut is de toets.
  expect(await page.evaluate(() => document.getElementById('vandaag-te-koop').hidden)).toBe(false);
  await expect(page.locator('.vtk-venster')).toBeVisible();
  await expect(page.locator('.vtk-titel')).toHaveText('Vandaag nog te koop in de bakkerij');
  await expect(page.locator('.vtk-tegel')).toHaveCount(2);
  await expect(page.locator('.vtk-aantal').nth(0)).toHaveText('8');
  await expect(page.locator('.vtk-aantal--laag')).toHaveText('nog 1');
  await expect(page.locator('.vtk-actie--whatsapp')).toHaveAttribute('href', 'https://wa.me/31600000000');
  await expect(page.locator('.vtk-actie').nth(1)).toHaveAttribute('href', 'tel:0512000000');
  await expect(page.locator('.vtk-bestel')).toHaveText('Bestel voor zondag');
  expect(await page.evaluate(() => document.querySelector('.vtk').className)).toContain('vtk--boven-whatsapp');
});

test('een productnaam met opmaaktekens blijft tekst', async ({ page }) => {
  await laad(page, stand());
  await expect(page.locator('.vtk-naam').nth(1)).toHaveText('<b>Proefrogge</b>');
  expect(await page.locator('.vtk-naam b').count()).toBe(0);
});

test('verder in hetzelfde bezoek: alleen de knop, het venster opent op een tik en sluit met Escape', async ({ page }) => {
  await laad(page, stand(), { gezien: true });
  await expect(page.locator('.vtk-knop')).toBeVisible();
  await expect(page.locator('.vtk-venster')).toBeHidden();
  await page.locator('.vtk-knop').click();
  await expect(page.locator('.vtk-venster')).toBeVisible();
  await expect(page.locator('.vtk-knop')).toHaveAttribute('aria-expanded', 'true');
  await page.keyboard.press('Escape');
  await expect(page.locator('.vtk-venster')).toBeHidden();
  await expect(page.locator('.vtk-knop')).toBeFocused();
});

test('sluiten met het kruisje en met een tik buiten het venster', async ({ page }) => {
  await laad(page, stand());
  await page.locator('.vtk-sluit').click();
  await expect(page.locator('.vtk-venster')).toBeHidden();
  await page.locator('.vtk-knop').click();
  await page.locator('.vtk-waas').click({ position: { x: 5, y: 5 } });
  await expect(page.locator('.vtk-venster')).toBeHidden();
});

test('niets te koop, een fout of een oude stand: er verschijnt niets', async ({ page }) => {
  const oud = new Date(Date.now() - 16 * 60 * 1000).toISOString();
  for (const [antwoord, opties] of [
    [{ zichtbaar: false }, {}],
    [stand({ broden: [] }), {}],
    [stand({ bijgewerkt: oud }), {}],
    [stand(), { status: 500 }],
  ]) {
    await laad(page, antwoord, opties);
    expect(await page.evaluate(() => document.getElementById('vandaag-te-koop').hidden)).toBe(true);
    expect(await page.locator('.vtk-knop').count()).toBe(0);
  }
});

test('zonder telefoonnummer een knop over de volle breedte, zonder besteldag de algemene tekst', async ({ page }) => {
  await laad(page, stand({ telefoon: null, bestel_dag: null }));
  await expect(page.locator('.vtk-actie')).toHaveCount(1);
  expect(await page.evaluate(() => document.querySelector('.vtk-acties').className)).toContain('vtk-acties--een');
  await expect(page.locator('.vtk-bestel')).toHaveText('Bestel vooruit');
});

// De bestelsite heeft plakkende balken (kop 100, datumbalk 95, categoriebalk 90). Het venster en
// de waas horen daarboven te liggen: anders valt de titel achter de kop weg en steken de balken
// als lichte vakken door de waas heen (melding 15 nov 2026).
for (const [naam, breedte, hoogte] of [['desktop', 1280, 560], ['telefoon', 390, 700]]) {
  test(`venster en waas liggen boven de plakkende balken van de site (${naam})`, async ({ page }) => {
    await page.setViewportSize({ width: breedte, height: hoogte });
    const veel = Array.from({ length: 10 }, (_, i) => ({ naam: 'Proefbrood ' + i, vrij: 3, foto: null }));
    await laad(page, stand({ broden: veel }));
    await page.evaluate(() => {
      const balk = (top, z, id) => {
        const el = document.createElement('div');
        el.id = id;
        el.style.cssText = 'position:fixed;left:0;right:0;height:90px;background:#fff;top:' + top + 'px;z-index:' + z;
        document.body.appendChild(el);
      };
      balk(0, 100, 'proef-kop');
      balk(90, 95, 'proef-datumbalk');
      balk(260, 90, 'proef-categoriebalk');
    });
    const bovenop = await page.evaluate(() => {
      const raakt = (x, y) => {
        const el = document.elementFromPoint(x, y);
        return el ? (el.closest('.vtk-venster') ? 'venster' : el.className || el.id) : 'niets';
      };
      const titel = document.querySelector('.vtk-titel').getBoundingClientRect();
      const venster = document.querySelector('.vtk-venster').getBoundingClientRect();
      const sluit = document.querySelector('.vtk-sluit').getBoundingClientRect();
      return {
        titel: raakt(titel.left + 5, titel.top + titel.height / 2),
        sluit: raakt(sluit.left + sluit.width / 2, sluit.top + sluit.height / 2),
        middenVenster: raakt(venster.left + venster.width / 2, 300),
        // Linksboven, buiten het venster: daar hoort de waas over de kop van de site te liggen.
        kopVanDeSite: venster.left > 20 ? raakt(5, 20) : 'vtk-waas',
        bovenrand: venster.top,
      };
    });
    expect(bovenop.titel).toBe('venster');
    expect(bovenop.sluit).toBe('venster');
    expect(bovenop.middenVenster).toBe('venster');
    expect(bovenop.kopVanDeSite).toBe('vtk-waas');
    expect(bovenop.bovenrand).toBeGreaterThanOrEqual(0);
  });
}

test('het venster opent een keer per bezoek: na openen onthoudt dit tabblad het, een oude dagmarkering telt niet', async ({ page }) => {
  await laad(page, stand());
  await expect(page.locator('.vtk-venster')).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem('vandaag-te-koop-gezien'))).toBe('1');
  // Wie het venster onder de oude regel (een keer per dag, localStorage) al zag, krijgt het bij een nieuw bezoek weer.
  await page.evaluate(() => {
    const nu = new Date();
    localStorage.setItem('vandaag-te-koop-gezien', nu.getFullYear() + '-' + (nu.getMonth() + 1) + '-' + nu.getDate());
  });
  await laad(page, stand());
  await expect(page.locator('.vtk-venster')).toBeVisible();
});

// Reserveer direct: prijs, '+ Kies', aantal en de knop met de keuze in de link.
function reserveerStand() {
  return stand({
    broden: [
      { id: 12, naam: 'Proefbrood', vrij: 2, foto: null, prijs: '5.50' },
      { id: 15, naam: 'Proefrogge', vrij: 4, foto: null, prijs: '3.95' },
      { id: 18, naam: 'Zonder prijs', vrij: 3, foto: null, prijs: null },
    ],
    whatsapp: null,
    telefoon: null,
    reserveer_url: '/vandaag/reserveer/',
  });
}

test('reserveren aan: prijs en + Kies per brood, geen bellen, appen of vooruit bestellen', async ({ page }) => {
  await laad(page, reserveerStand());
  await expect(page.locator('.vtk-prijs').nth(0)).toHaveText('€ 5,50');
  await expect(page.locator('.vtk-kies')).toHaveCount(2); // brood zonder prijs is niet te kiezen
  await expect(page.locator('.vtk-actie')).toHaveCount(0);
  await expect(page.locator('.vtk-bestel')).toHaveCount(0);
  await expect(page.locator('.vtk-reserveer')).toHaveCount(0);
  await expect(page.locator('.vtk-sub')).not.toContainText('Zonder bestellen');
});

test('kiezen bouwt de knop met aantal, totaal en keuze in de link', async ({ page }) => {
  await laad(page, reserveerStand());
  await page.locator('.vtk-kies').nth(0).click();
  await page.getByRole('button', { name: 'Meer Proefbrood' }).click();
  await page.locator('.vtk-kies').nth(0).click(); // nu de rogge
  const knop = page.locator('.vtk-reserveer');
  await expect(knop).toHaveText('Vandaag ophalen · 3 broden · € 14,95');
  await expect(knop).toHaveAttribute('href', '/vandaag/reserveer/?keuze=12:2,15:1');
});

test('aantal stopt bij wat er vrij is en minder haalt de keuze weg', async ({ page }) => {
  await laad(page, reserveerStand());
  await page.locator('.vtk-kies').nth(0).click();
  const meer = page.getByRole('button', { name: 'Meer Proefbrood' });
  await meer.click();
  await expect(meer).toBeDisabled();
  await expect(page.locator('.vtk-reserveer')).toHaveText('Vandaag ophalen · 2 broden · € 11,00');
  await page.getByRole('button', { name: 'Minder Proefbrood' }).click();
  await page.getByRole('button', { name: 'Minder Proefbrood' }).click();
  await expect(page.locator('.vtk-reserveer')).toHaveCount(0);
});

test('reserveren aan: onder de tegels de knop voor een andere dag naar de webshop', async ({ page }) => {
  await laad(page, reserveerStand());
  const andereDag = page.locator('.vtk-andere-dag');
  await expect(andereDag).toHaveText('Ik wil voor een andere dag bestellen');
  await expect(andereDag).toHaveAttribute('href', stand().bestel_url);
  await page.locator('.vtk-kies').nth(0).click();
  // de gouden knop komt erboven, de knop voor een andere dag blijft eronder
  await expect(page.locator('.vtk-reserveer + .vtk-andere-dag')).toHaveCount(1);
});

test('reserveren aan: + Kies staat in een rij op dezelfde hoogte, ook bij een lange naam', async ({ page }) => {
  const data = reserveerStand();
  data.broden[1].naam = 'Een heel lange broodnaam die over twee regels loopt';
  data.broden[2].prijs = '2.00';
  await laad(page, data);
  const onderkanten = await page.locator('.vtk-kies').evaluateAll(
    (knoppen) => knoppen.map((k) => Math.round(k.getBoundingClientRect().bottom))
  );
  expect(onderkanten.length).toBe(3);
  expect(new Set(onderkanten).size).toBe(1);
});

test('het groene lampje staat in het venster', async ({ page }) => {
  await laad(page, reserveerStand());
  await expect(page.locator('.vtk-sub .vtk-stip')).toHaveCount(1);
});

test('reserveren uit: geen prijsknoppen, venster zoals voorheen', async ({ page }) => {
  await laad(page, stand());
  await expect(page.locator('.vtk-kies')).toHaveCount(0);
  await expect(page.locator('.vtk-actie')).toHaveCount(2);
  await expect(page.locator('.vtk-andere-dag')).toHaveCount(0);
});
