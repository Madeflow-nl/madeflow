// Browser-unit-test: het tafelpaneel raakt het toonbankmandje nooit aan.
//
// De tripwire van dit plan: een tafel is geen mandje. Een tafel openen laadt
// niets in orderLines en wist niets; aanslaan in tafelstand gaat naar de server
// (/api/tables/add/) in plaats van naar het mandje; sluiten geeft het mandje
// terug zoals het was. Deze spec bewaakt precies dat.
//
// De kassa-scripts zijn globals (geen ES-modules), dus we laden ze via
// addScriptTag en stubben fetch. Draait lokaal via playwright.unit.config.js
// (geen server, geen auth).

const { test, expect } = require('@playwright/test');

const KEY = 'kassa_test_tafelpaneel_cart';

const TAFEL = {
  id: 3,
  naam: 'Terras 3',
  bezet: true,
  seats: 4,
  bedrag: '35.00',
  totaal: '35.00',
  al_betaald: '0.00',
  regels: 2,
  regels_kort: ['2x Koffie', '1x Appeltaart'],
  stil_minuten: 12,
  afrekenbaar: true,
};

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/cart.js' });
  await page.addScriptTag({ url: '/static/js/kassa/zaal_bouw.js' });
  await page.addScriptTag({ url: '/static/js/kassa/zaal.js' });
  await page.addScriptTag({ url: '/static/js/kassa/zaal_bewerken.js' });
  await page.addScriptTag({ url: '/static/js/kassa/zaal_rekening.js' });
  await page.addScriptTag({ url: '/static/js/kassa/tafel_paneel.js' });
  await page.addScriptTag({ url: '/static/js/kassa/splitsen.js' });
  // verkoop.js gebruikt de mixin uit verkoop_losse_bon.js; shell.html laadt die ook eerst.
  await page.addScriptTag({ url: '/static/js/kassa/verkoop_losse_bon.js' });
  await page.addScriptTag({ url: '/static/js/kassa/pin_feedback.js' });
  await page.addScriptTag({ url: '/static/js/kassa/verkoop_betalen.js' });
  await page.addScriptTag({ url: '/static/js/kassa/verkoop.js' });
  await page.evaluate(
    ([k, tafel]) => {
      localStorage.removeItem(k);
      window.__calls = [];
      window.__toasts = [];
      window.showToast = function (soort, tekst) {
        window.__toasts.push({ soort: soort, tekst: tekst });
      };
      window.__antwoord = { ok: true, body: {} };
      window.fetch = function (url, opts) {
        window.__calls.push({
          url: url,
          body: opts && opts.body ? JSON.parse(opts.body) : null,
        });
        // De zaal-lijst en de bouwlaag geven altijd dezelfde tafel terug.
        if (String(url).indexOf('/api/tables/') === 0 && (!opts || opts.method !== 'POST')) {
          return Promise.resolve({
            ok: true,
            json: function () { return Promise.resolve({ tafels: [tafel] }); },
          });
        }
        if (String(url).indexOf('/api/floor/') === 0) {
          return Promise.resolve({
            ok: true,
            json: function () {
              return Promise.resolve({ elementen: [], breedte: 1000, diepte: 900, vorm: 'rechthoek' });
            },
          });
        }
        if (String(url).indexOf('/api/tables/receipt/') === 0) {
          return Promise.resolve({
            ok: true,
            json: function () {
              return Promise.resolve({
                tafel: tafel.naam,
                totaal: tafel.totaal,
                regels: [{ line_id: 11, naam: 'Koffie', aantal: 2, bedrag: '6.00' }],
              });
            },
          });
        }
        var antwoord = window.__antwoord;
        return Promise.resolve({
          ok: antwoord.ok,
          json: function () { return Promise.resolve(antwoord.body); },
        });
      };
      window.__kassa = window.kassaVerkoop();
      window.__kassa.cartStorageKey = k;
      window.__kassa.zaalTafels = [tafel];
      // Twee regels in het toonbankmandje van de klant aan de balie.
      window.__kassa.orderLines = [
        { productId: 7, productName: 'Brood', qty: 1, unitPrice: 3, unitPriceExcl: 3, optionIds: [], optionNames: [] },
        { productId: 8, productName: 'Koek', qty: 2, unitPrice: 2, unitPriceExcl: 2, optionIds: [], optionNames: [] },
      ];
    },
    [KEY, TAFEL]
  );
});

test('een tafel openen laat het toonbankmandje ongemoeid', async ({ page }) => {
  const res = await page.evaluate(async ([k, tafel]) => {
    var kassa = window.__kassa;
    kassa.saveCart();
    var voor = localStorage.getItem(k);
    await kassa.openTafel(tafel);
    return {
      regels: kassa.orderLines.length,
      actief: kassa.zaalActief && kassa.zaalActief.naam,
      opslagGelijk: localStorage.getItem(k) === voor,
    };
  }, [KEY, TAFEL]);

  expect(res.regels).toBe(2);
  expect(res.actief).toBe('Terras 3');
  expect(res.opslagGelijk).toBe(true);
});

test('openen met een gevuld mandje zegt dat het bewaard is', async ({ page }) => {
  const toasts = await page.evaluate(async (tafel) => {
    await window.__kassa.openTafel(tafel);
    return window.__toasts;
  }, TAFEL);

  expect(toasts.some((t) => t.tekst.indexOf('Mandje bewaard') !== -1)).toBe(true);
});

test('openen met een leeg mandje zegt niets over een mandje', async ({ page }) => {
  const toasts = await page.evaluate(async (tafel) => {
    window.__kassa.orderLines = [];
    await window.__kassa.openTafel(tafel);
    return window.__toasts;
  }, TAFEL);

  expect(toasts.some((t) => t.tekst.indexOf('Mandje bewaard') !== -1)).toBe(false);
});

test('aanslaan in tafelstand gaat naar de tafel, niet in het mandje', async ({ page }) => {
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    window.__calls = [];
    await kassa.voegToeAanTafel({ productId: 42, qty: 1, optionIds: [], product: { name: 'Cappuccino' } });
    var add = window.__calls.filter(function (c) { return c.url === '/api/tables/add/'; });
    return {
      regels: kassa.orderLines.length,
      adds: add.length,
      body: add.length ? add[0].body : null,
    };
  }, TAFEL);

  expect(res.regels).toBe(2);
  expect(res.adds).toBe(1);
  expect(res.body.table_id).toBe(3);
  expect(res.body.lines).toEqual([{ product_id: 42, quantity: 1, selected_option_ids: [] }]);
  expect(res.body.idempotency_key).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-/);
});

test('een mislukte bijbestelling laat de regels staan en meldt de reden', async ({ page }) => {
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    window.__toasts = [];
    window.__antwoord = { ok: false, body: { detail: 'Terras 3 is vrij; open de tafel eerst.' } };
    await kassa.voegToeAanTafel({ productId: 42, qty: 1, optionIds: [], product: { name: 'Cappuccino' } });
    return {
      regels: kassa.orderLines.length,
      actief: !!kassa.zaalActief,
      fout: window.__toasts.filter(function (t) { return t.soort === 'error'; }).length,
    };
  }, TAFEL);

  expect(res.regels).toBe(2);
  expect(res.actief).toBe(true);
  expect(res.fout).toBe(1);
});

test('een tafel sluiten geeft het mandje terug', async ({ page }) => {
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    kassa.sluitTafel();
    return { actief: kassa.zaalActief, regels: kassa.orderLines.length, stand: kassa.rekStand };
  }, TAFEL);

  expect(res.actief).toBe(null);
  expect(res.regels).toBe(2);
  expect(res.stand).toBe('afrekenen');
});

test('een tafel die inmiddels vrij is opent niet', async ({ page }) => {
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    var vrij = JSON.parse(JSON.stringify(tafel));
    vrij.bezet = false;
    kassa.zaalTafels = [vrij];
    window.fetch = function (url) {
      if (String(url).indexOf('/api/floor/') === 0) {
        return Promise.resolve({
          ok: true,
          json: function () {
            return Promise.resolve({ elementen: [], breedte: 1000, diepte: 900, vorm: 'rechthoek' });
          },
        });
      }
      return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ tafels: [vrij] }); } });
    };
    window.__toasts = [];
    await kassa.openTafel(tafel);
    return { actief: kassa.zaalActief, toasts: window.__toasts };
  }, TAFEL);

  expect(res.actief).toBe(null);
  expect(res.toasts.some((t) => t.tekst.indexOf('inmiddels vrij') !== -1)).toBe(true);
});

test('een QR starten aan tafel raakt het toonbankmandje niet', async ({ page }) => {
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    window.__antwoord = { ok: true, body: { order_id: 77, qr: 'data:image/png;base64,x', bedrag: '35.00' } };
    window.__calls = [];
    await kassa.startTafelQr();
    var start = window.__calls.filter(function (c) { return c.url === '/api/tables/qr/start/'; });
    return {
      regels: kassa.orderLines.length,
      starts: start.length,
      body: start.length ? start[0].body : null,
      stand: kassa.rekStand,
      qr: kassa.zaalQr && kassa.zaalQr.bedrag,
    };
  }, TAFEL);

  expect(res.regels).toBe(2);
  expect(res.starts).toBe(1);
  expect(res.body).toEqual({ table_id: 3 });
  expect(res.stand).toBe('qr');
  expect(res.qr).toBe('35.00');
});

test('een tweede betaalweg openen kan niet zolang er een loopt', async ({ page }) => {
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    window.__antwoord = { ok: true, body: { order_id: 77, qr: 'x', bedrag: '35.00' } };
    await kassa.startTafelQr();
    window.__calls = [];
    await kassa.startTafelBitcoin();
    return {
      bitcoinStarts: window.__calls.filter(function (c) {
        return c.url === '/api/tables/bitcoin/start/';
      }).length,
      betaaltAl: kassa.tafelBetaaltAl(),
    };
  }, TAFEL);

  expect(res.bitcoinStarts).toBe(0);
  expect(res.betaaltAl).toBe(true);
});

test('sluiten kan niet zolang er een betaling loopt', async ({ page }) => {
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    window.__antwoord = { ok: true, body: { order_id: 77, qr: 'x', bedrag: '35.00' } };
    await kassa.startTafelQr();
    kassa.sluitTafel();
    return { actief: kassa.zaalActief && kassa.zaalActief.naam };
  }, TAFEL);

  expect(res.actief).toBe('Terras 3');
});

test('een betaalde tafel laat het toonbankmandje staan', async ({ page }) => {
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    window.__antwoord = { ok: true, body: { order_id: 77, qr: 'x', bedrag: '35.00' } };
    await kassa.startTafelQr();
    // Doe wat de poll doet als de webhook binnen is.
    kassa._tafelBetalingKlaar(tafel, 'success', 'Terras 3 afgerekend');
    await new Promise(function (r) { setTimeout(r, 100); });
    return { regels: kassa.orderLines.length, qr: kassa.zaalQr, stand: kassa.rekStand };
  }, TAFEL);

  expect(res.regels).toBe(2);
  expect(res.qr).toBe(null);
  expect(res.stand).toBe('afrekenen');
});

test('de stepper leest de rekening vers voor hij hem terugschrijft', async ({ page }) => {
  // Twee tablets op dezelfde tafel: A opent, B bestelt bij, A tikt op min.
  // Schrijft A zijn oude momentopname terug, dan verdwijnt de bijbestelling,
  // want edit_table_lines verwijdert alles wat niet in de POST staat.
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    var bon = [{ line_id: 11, naam: 'Koffie', aantal: 2, bedrag: '6.00' }];
    window.fetch = function (url, opts) {
      window.__calls.push({ url: url, body: opts && opts.body ? JSON.parse(opts.body) : null });
      if (String(url).indexOf('/api/floor/') === 0) {
        return Promise.resolve({
          ok: true,
          json: function () {
            return Promise.resolve({ elementen: [], breedte: 1000, diepte: 900, vorm: 'rechthoek' });
          },
        });
      }
      if (String(url).indexOf('/api/tables/receipt/') === 0) {
        return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ regels: bon }); } });
      }
      if (String(url).indexOf('/api/tables/') === 0 && (!opts || opts.method !== 'POST')) {
        return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ tafels: [tafel] }); } });
      }
      return Promise.resolve({ ok: true, json: function () { return Promise.resolve({}); } });
    };
    await kassa.openTafel(tafel);
    // openTafel wacht niet op rekLaadRegels; die moet binnen zijn voor we tikken.
    await new Promise(function (r) { setTimeout(r, 150); });
    // Tablet B bestelt bij: de bon heeft er nu een regel bij.
    bon = bon.concat([{ line_id: 12, naam: 'Appeltaart', aantal: 1, bedrag: '4.50' }]);
    window.__calls = [];
    kassa.tafelStepper(kassa.rekRegels[0], -1);
    await new Promise(function (r) { setTimeout(r, 250); });
    var edit = window.__calls.filter(function (c) { return c.url === '/api/tables/edit-lines/'; });
    return { edits: edit.length, regels: edit.length ? edit[0].body.lines : null };
  }, TAFEL);

  expect(res.edits).toBe(1);
  // De bijbestelde regel moet meegestuurd zijn, anders wist de server hem.
  expect(res.regels).toEqual([
    { line_id: 11, quantity: 1 },
    { line_id: 12, quantity: 1 },
  ]);
});

test('pin afbreken aan tafel raakt de rekening niet', async ({ page }) => {
  // /api/pin/cancel/ zet de hele order op cancelled; aan een tafel is die order
  // de rekening. De knop moet naar het tafel-eigen endpoint.
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    kassa.zaalPin = { order_id: 99, bedrag: '35.00', tafel: tafel };
    window.__calls = [];
    await kassa.afbrekenTafelPin();
    return {
      urls: window.__calls.map(function (c) { return c.url; }),
      body: window.__calls.filter(function (c) {
        return c.url === '/api/tables/pin/cancel/';
      }).map(function (c) { return c.body; })[0],
      pin: kassa.zaalPin,
    };
  }, TAFEL);

  expect(res.urls).not.toContain('/api/pin/cancel/');
  expect(res.urls).toContain('/api/tables/pin/cancel/');
  expect(res.body).toEqual({ table_id: 3 });
  expect(res.pin).toBe(null);
});

test('splitsen: het bedrag gaat mee met elke betaalweg en alles of niets is geen deel', async ({ page }) => {
  const uit = await page.evaluate(async (tafel) => {
    const k = window.__kassa;
    const stil = () => new Promise((r) => setTimeout(r, 10));
    k.zaalActief = tafel;
    k._startTafelPoll = () => {};
    k._pollTafelPin = () => {};
    k.resetPinMelding = () => {};
    k.openSplitsen();
    const geldig = [];
    for (const b of ['', '0', '35', '36', '12,50']) { k.rekBedrag = b; geldig.push(k.splitsGeldig()); }
    k.rekBedrag = '';
    ['1', '2', ',', '5', '0', '9'].forEach((t) => k.splitsToets(t));
    const getikt = k.rekBedrag;
    const rest = k.splitsRest();
    window.__calls = [];
    window.__antwoord = { ok: true, body: { order_id: 1, openstaand: '22.50', klaar: false } };
    k.pinTerminals = [{ id: 1 }];
    for (const weg of ['contant', 'qr', 'bitcoin', 'pin']) {
      k.zaalActief = tafel;
      k.zaalQr = k.zaalBitcoin = k.zaalPin = null;
      k.zaalBezig = k.rekBezig = false;
      k.rekBedrag = '12,50';
      k.splitsBetaal(weg);
      await stil();
    }
    return {
      geldig, getikt, rest,
      calls: window.__calls.filter((c) => c.body && c.body.amount).map((c) => [c.url, c.body.amount]),
    };
  }, TAFEL);
  expect(uit.geldig).toEqual([false, false, false, false, true]);
  expect(uit.getikt).toBe('12,50');
  expect(uit.rest).toBe(2250);
  expect(uit.calls).toEqual([
    ['/api/tables/split-pay/', '12.50'],
    ['/api/tables/qr/start/', '12.50'],
    ['/api/tables/bitcoin/start/', '12.50'],
    ['/api/tables/pin/start/', '12.50'],
  ]);
});

test('splitsen aan de toonbank: mandje wordt balierekening en pas dan gaat het mandje leeg', async ({ page }) => {
  const uit = await page.evaluate(async (tafel) => {
    const k = window.__kassa;
    k.zaalActief = null;
    k.orderLines = [{ productId: 1, productName: 'Brood', qty: 2, unitPrice: 10, unitPriceExcl: 9 }];
    k._idempotencyKey = 'sleutel';
    k.receiptEmail = '';
    k.metKorting = (x) => x;
    k.metLosseBon = (x) => x;
    const paden = [];
    let ok = false;
    k._postZaal = (url, body) => {
      paden.push([url, body.amount || null]);
      const data = url.indexOf('/api/balie/open/') === 0
        ? { tafel: Object.assign({}, tafel, { is_balie: true, naam: 'Balie 14:32' }) }
        : { klaar: false, openstaand: '15.00', regels: [] };
      return Promise.resolve({ ok: ok, data: ok ? data : { detail: 'nee' } });
    };
    k.openSplitsen();
    k.rekBedrag = '5';
    const rest = k.splitsRest();
    await k.splitsBetaal('contant');
    const naFout = { regels: k.orderLines.length, tafel: k.zaalActief };
    ok = true;
    k.openSplitsen();
    k.rekBedrag = '5';
    await k.splitsBetaal('contant');
    return { rest, naFout, regels: k.orderLines.length, paden };
  }, TAFEL);
  expect(uit.rest).toBe(1500);
  expect(uit.naFout).toEqual({ regels: 1, tafel: null });
  expect(uit.regels).toBe(0);
  expect(uit.paden.filter((x) => x[0].indexOf('receipt') < 0)).toEqual([
    ['/api/balie/open/', null],
    ['/api/balie/open/', null],
    ['/api/tables/split-pay/', '5.00'],
  ]);
});

test('afhalen splitsen: het deel gaat mee met elke betaalweg en alleen een keer', async ({ page }) => {
  await page.addScriptTag({ url: '/static/js/kassa/afhaal_splitsen.js' });
  const uit = await page.evaluate(() => {
    const m = window.kassaAfhaalSplitsenMixin();
    const k = Object.assign({}, m, {
      openOrder: { id: 9, openstaand_saldo: '10.00', total: '10.00' },
      busy: false,
      saldo: (o) => parseFloat(o.openstaand_saldo),
      euro: (x) => 'EUR ' + x,
      calls: [],
    });
    ['settleAndPickup', 'startQr', 'startBitcoin', 'payPin'].forEach((f) => {
      k[f] = function (o, methode) { k.calls.push([f, methode || null, k.metDeel({}).amount || null]); };
    });
    const geldig = ['', '10', '11', '2,5'].map((b) => { k.rekBedrag = b; return k.splitsGeldig(); });
    ['contant', 'qr', 'bitcoin', 'pin'].forEach((w) => { k.rekBedrag = '2,5'; k.splitsBetaal(w); });
    k.deelBedrag = '';
    return { geldig, calls: k.calls, nu: k.teBetalenNu(k.openOrder) };
  });
  expect(uit.geldig).toEqual([false, false, false, true]);
  expect(uit.calls).toEqual([
    ['settleAndPickup', 'contant', '2.50'],
    ['startQr', null, '2.50'],
    ['startBitcoin', null, '2.50'],
    ['payPin', null, '2.50'],
  ]);
  expect(uit.nu).toBe(10);
});

test('snel tikken aan tafel: elke tik telt, op volgorde, zonder dubbele regels', async ({ page }) => {
  const res = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    window.__calls = [];
    // Het antwoord op een bijbestelling komt pas als de test het loslaat:
    // zo ligt de eerste tik nog bij de server als de volgende twee komen.
    var oud = window.fetch;
    var wacht = [];
    window.fetch = function (url, opts) {
      if (url === '/api/tables/add/') {
        window.__calls.push({ url: url, body: JSON.parse(opts.body) });
        return new Promise(function (klaar) {
          wacht.push(function () {
            klaar({ ok: true, json: function () { return Promise.resolve({}); } });
          });
        });
      }
      return oud(url, opts);
    };
    var tikken = [
      kassa.voegToeAanTafel({ productId: 41, qty: 1, optionIds: [] }),
      kassa.voegToeAanTafel({ productId: 42, qty: 1, optionIds: [] }),
      kassa.voegToeAanTafel({ productId: 43, qty: 2, optionIds: [] }),
    ];
    var tijdensEerste = window.__calls.length;
    var bezigTijdens = kassa.zaalBezig;
    // Laat de server één voor één antwoorden.
    for (var i = 0; i < 3; i++) {
      await new Promise(function (r) { setTimeout(r, 0); });
      if (wacht.length) wacht.shift()();
    }
    await Promise.all(tikken.map(function (t) { return t || Promise.resolve(); }));
    var add = window.__calls.filter(function (c) { return c.url === '/api/tables/add/'; });
    return {
      tijdensEerste: tijdensEerste,
      bezigTijdens: bezigTijdens,
      bezigNa: kassa.zaalBezig,
      producten: add.map(function (c) { return c.body.lines[0].product_id; }),
      aantallen: add.map(function (c) { return c.body.lines[0].quantity; }),
      sleutels: new Set(add.map(function (c) { return c.body.idempotency_key; })).size,
      mandje: kassa.orderLines.length,
    };
  }, TAFEL);

  expect(res.tijdensEerste).toBeLessThanOrEqual(1);  // niet alles tegelijk de deur uit
  expect(res.bezigTijdens).toBe(true);
  expect(res.bezigNa).toBe(false);
  expect(res.producten).toEqual([41, 42, 43]);
  expect(res.aantallen).toEqual([1, 1, 2]);
  expect(res.sleutels).toBe(3);
  expect(res.mandje).toBe(2);
});

test('een tik tijdens een andere boeking (afrekenen) telt niet', async ({ page }) => {
  const adds = await page.evaluate(async (tafel) => {
    var kassa = window.__kassa;
    await kassa.openTafel(tafel);
    window.__calls = [];
    kassa.zaalBezig = true;  // bv. de pin loopt
    await kassa.voegToeAanTafel({ productId: 42, qty: 1, optionIds: [] });
    return window.__calls.filter(function (c) { return c.url === '/api/tables/add/'; }).length;
  }, TAFEL);

  expect(adds).toBe(0);
});
