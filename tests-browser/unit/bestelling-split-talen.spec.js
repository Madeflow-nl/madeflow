// Browser-unit-test voor het splitscript van een bestelling in de paginataal (BO04T062):
// mailstatus-zinnen en foutmeldingen.

const { test, expect } = require('@playwright/test');

const DE = {
  'Bevestigingsmail is verzonden naar de klant.': 'Die Bestätigungsmail wurde an den Kunden gesendet.',
  'Geen bevestigingsmail (toonbankverkoop).': 'Keine Bestätigungsmail (Verkauf an der Theke).',
  'Pickup date voor nieuwe bestelling #%(nr)s is verplicht.': 'Abholdatum für neue Bestellung #%(nr)s ist erforderlich.',
  'Je moet minstens één orderregel toewijzen aan een nieuwe bestelling.': 'Du musst mindestens eine Bestellposition einer neuen Bestellung zuweisen.',
  'Fout bij splitsen: %(fout)s': 'Fehler beim Teilen: %(fout)s',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.matchMedia = () => ({ matches: false, addEventListener() {} });
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/order-detail-split.js' });
}

function teksten(page) {
  return page.evaluate(async () => {
    const self = { orderLines: [{ id: 1, quantity: 3, unitPriceIncl: '2.00', productName: 'Brood' }], orderId: 5 };
    const toasts = [];
    self._toast = (soort, tekst) => toasts.push(tekst);
    self._apiRequest = () => Promise.reject(new Error('boem'));
    window.installSplitState(self);
    self.openSplitModal();
    self.executeSplit();
    const geenDatum = self.splitError;
    self.splitAllocations[1][0] = 1;
    self.splitPickupDates = { 0: '2030-01-01', 1: '2030-01-02', 2: '', 3: '' };
    await self.executeSplit();
    await new Promise((r) => setTimeout(r, 20));
    self.splitAllocations[1] = { 0: 0, 1: 0, 2: 0, 3: 0 };
    self.executeSplit();
    return { geenDatum, toasts, geenRegel: self.splitError };
  });
}

test('BO04T062 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const t = await teksten(page);
  expect(t.geenDatum).toBe('Pickup date voor nieuwe bestelling #1 is verplicht.');
  expect(t.toasts).toEqual(['Fout bij splitsen: boem']);
  expect(t.geenRegel).toBe('Je moet minstens één orderregel toewijzen aan een nieuwe bestelling.');
});

test('BO04T062 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await teksten(page);
  expect(t.geenDatum).toBe('Abholdatum für neue Bestellung #1 ist erforderlich.');
  expect(t.toasts).toEqual(['Fehler beim Teilen: boem']);
  expect(t.geenRegel).toBe('Du musst mindestens eine Bestellposition einer neuen Bestellung zuweisen.');
});

function mailtekst(page, status) {
  return page.evaluate(async (status) => {
    const self = { orderLines: [{ id: 1, quantity: 3, unitPriceIncl: '2.00', productName: 'Brood' }], orderId: 5 };
    self._toast = () => {};
    self._apiRequest = () => Promise.resolve({ split_ok: true, children: [{ display_number: '1' }], mail_status: status });
    window.installSplitState(self);
    self.splitAllocations[1][0] = 1;
    self.splitPickupDates = { 0: '2030-01-01', 1: '2030-01-02', 2: '', 3: '' };
    self.executeSplit();
    await new Promise((r) => setTimeout(r, 20));
    return self.splitSuccess.mailStatusText;
  }, status);
}

test('BO04T062 mailstatus per taal', async ({ page }) => {
  await boot(page, null);
  expect(await mailtekst(page, { 1: 'sent' })).toBe('Bevestigingsmail is verzonden naar de klant.');
  await boot(page, DE);
  expect(await mailtekst(page, { 1: 'sent' })).toBe('Die Bestätigungsmail wurde an den Kunden gesendet.');
  expect(await mailtekst(page, { 1: 'skipped_counter' })).toBe('Keine Bestätigungsmail (Verkauf an der Theke).');
});
