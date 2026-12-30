// Browser-unit-test voor het keuzeblad van de kassa (static/js/kassa/keuzeblad.js,
// PLAN_KEUZELIJSTEN COMMIT_26). Global factory window.kassaKeuzeblad, geen Alpine nodig:
// de states uit het UI-anker (leeg, bezig, compleet, max bereikt, auto-keuze, balie).

const { test, expect } = require('@playwright/test');

const SMAKEN = { lijst_id: 1, naam: 'Smaken', min: 2, max: 2, herhaling: true, niet_aan_balie: true,
  keuzes: [{ id: 11, naam: 'Pistache', getal: null, meerprijs_incl: '0.50' },
           { id: 12, naam: 'Mango', getal: null, meerprijs_incl: '0.00' }] };
const EXTRA = { lijst_id: 2, naam: "Extra's", min: 0, max: 3, herhaling: false, niet_aan_balie: false,
  keuzes: [{ id: 21, naam: 'Slagroom', getal: null, meerprijs_incl: '1.80' }] };
const EEN = { lijst_id: 3, naam: 'Coupe 1 persoon', min: 1, max: 1, herhaling: false, niet_aan_balie: false,
  keuzes: [{ id: 31, naam: '1 persoon', getal: 1, meerprijs_incl: '0.00' }] };
const DRANK = { lijst_id: 4, naam: 'Drankkeuze', min: 1, max: 1, herhaling: false, niet_aan_balie: false,
  keuzes: [{ id: 41, naam: 'Koffie', getal: null, meerprijs_incl: '0.00' },
           { id: 42, naam: 'Thee', getal: null, meerprijs_incl: '0.00' }] };

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/keuzeblad.js' });
});

async function draai(page, fn, args) {
  return page.evaluate(([src, a]) => {
    var geleverd = [];
    var blad = window.kassaKeuzeblad(a.opties);
    var klaar = function (_p, uit) { geleverd.push(uit); };
    // eslint-disable-next-line no-new-func
    var r = new Function('blad', 'klaar', 'a', src)(blad, klaar, a);
    return { r: r, geleverd: geleverd, open: blad.open };
  }, [fn.toString().replace(/^[^{]*{|}$/g, ''), args]);
}

test('product zonder lijsten gaat meteen op de bon', async ({ page }) => {
  const uit = await draai(page, function () { return blad.start({ keuzelijsten: [] }, klaar); }, {});
  expect(uit.r).toBe(false);
  expect(uit.geleverd).toEqual([{ keuzes: [], namen: [], meerprijsIncl: 0 }]);
});

test('coupe: verplichte enige keuze vanzelf, optionele lijst open je later', async ({ page }) => {
  const uit = await draai(page, function () {
    return blad.start({ keuzelijsten: [a.EEN, a.EXTRA] }, klaar);
  }, { EEN, EXTRA });
  expect(uit.r).toBe(false);
  expect(uit.geleverd[0].keuzes).toEqual([{ keuze_id: 31, aantal: 1 }]);
});

test('2 bollen: herhaling telt op, maximum stopt, vol sluit vanzelf', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.start({ keuzelijsten: [a.SMAKEN] }, klaar);
    var l = blad.lijsten[0];
    var tussen = [blad.open, blad.nogTekst(l)];
    blad.tik(l, l.keuzes[0]);
    tussen.push(blad.nogTekst(l));
    blad.tik(l, l.keuzes[0]);
    return tussen;
  }, { SMAKEN });
  expect(uit.r).toEqual([true, 'nog 2', 'nog 1']);
  expect(uit.open).toBe(false);
  expect(uit.geleverd[0]).toEqual({ keuzes: [{ keuze_id: 11, aantal: 2 }], namen: ['Pistache 2x'], meerprijsIncl: 1 });
});

test('maximum bereikt: verdere tikken doen niets', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.start({ keuzelijsten: [a.SMAKEN, a.EXTRA] }, klaar, [{ keuze_id: 11, aantal: 2 }]);
    var l = blad.lijsten[0];
    blad.tik(l, l.keuzes[1]);
    return blad.totaal(l);
  }, { SMAKEN, EXTRA });
  expect(uit.r).toBe(2);
});

test('één verplichte keuze uit twee: één tik kiest en levert', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.start({ keuzelijsten: [a.DRANK] }, klaar);
    blad.tik(blad.lijsten[0], blad.lijsten[0].keuzes[1]);
  }, { DRANK });
  expect(uit.geleverd[0].namen).toEqual(['Thee']);
});

test('zonder herhaling is een tik aan/uit', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.start({ keuzelijsten: [a.DRANK, a.EXTRA] }, klaar);
    var x = blad.lijsten[1];
    blad.tik(x, x.keuzes[0]);
    var aan = blad.aantal(x, x.keuzes[0]);
    blad.tik(x, x.keuzes[0]);
    return [aan, blad.aantal(x, x.keuzes[0]), blad.compleet()];
  }, { DRANK, EXTRA });
  expect(uit.r).toEqual([1, 0, false]);
});

test('balietoestel slaat "niet aan de balie" over', async ({ page }) => {
  const uit = await draai(page, function () {
    return blad.start({ keuzelijsten: [a.SMAKEN] }, klaar);
  }, { SMAKEN, opties: { balie: true } });
  expect(uit.r).toBe(false);
  expect(uit.geleverd[0].keuzes).toEqual([]);
});

test('toevoegen kan pas als alles verplichte gekozen is; daarna meteen op de bon', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.start({ keuzelijsten: [a.SMAKEN, a.EXTRA] }, klaar);
    blad.toevoegen();
    var voor = blad.open;
    var l = blad.lijsten[0];
    blad.tik(l, l.keuzes[0]);
    blad.tik(l, l.keuzes[1]);
    return voor;
  }, { SMAKEN, EXTRA });
  expect(uit.r).toBe(true);
  expect(uit.open).toBe(false);
  expect(uit.geleverd[0].namen).toEqual(['Pistache', 'Mango']);
  expect(uit.geleverd[0].meerprijsIncl).toBe(0.5);
});

test('tafelregel: het blad opent met de keuzes van de regel en levert de nieuwe keuzes', async ({ page }) => {
  const uit = await page.evaluate((smaken) => {
    var geleverd = [];
    var scherm = window.kassaKeuzebladScherm({});
    scherm.init();
    window.keuzebladTafel(
      { naam: '2 bollen', keuzelijsten: [smaken], keuzes: [{ keuze_id: 12, aantal: 2 }] },
      function (r) { geleverd.push(r); }
    );
    var open = scherm.open;
    var l = scherm.lijsten[0];
    scherm.min1(l, l.keuzes[1]);
    scherm.tik(l, l.keuzes[0]);
    return { open: open, bewerkt: scherm.bewerkt, geleverd: geleverd };
  }, SMAKEN);
  expect(uit.open).toBe(true);
  expect(uit.bewerkt).toBe(true);
  expect(uit.geleverd).toEqual([{ keuzes: [{ keuze_id: 11, aantal: 1 }, { keuze_id: 12, aantal: 1 }],
    namen: ['Pistache', 'Mango'], meerprijsIncl: 0.5 }]);
});

// PLAN_KASSA_ZOALS_DE_DEMO COMMIT_11/13: personen als eerste stap, meteen op de bon, bewaren bij sluiten.
const PERSONEN = { lijst_id: 5, naam: 'Personen', min: 0, max: 1, herhaling: false, niet_aan_balie: false,
  keuzes: [{ id: 51, naam: '1 persoon', getal: 1, meerprijs_incl: '0.00' },
           { id: 52, naam: '2 personen', getal: 2, meerprijs_incl: '0.00' }] };

test('balie + bollen: eerst personen, daarna meteen op de bon zonder smaken', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.start({ keuzelijsten: [a.PERSONEN, a.SMAKEN, a.EXTRA] }, klaar);
    var stap = blad.stap;
    blad.kiesPersonen(blad.personenLijst().keuzes[1]);
    return stap;
  }, { PERSONEN, SMAKEN, EXTRA, opties: { balie: true } });
  expect(uit.r).toBe('personen');
  expect(uit.open).toBe(false);
  expect(uit.geleverd[0].keuzes).toEqual([{ keuze_id: 52, aantal: 1 }]);
});

test('handheld + bollen: personen, dan smaken; na de laatste smaak op de bon (geen sprong naar Extra\'s)', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.start({ keuzelijsten: [a.PERSONEN, a.SMAKEN, a.EXTRA] }, klaar);
    blad.kiesPersonen(blad.personenLijst().keuzes[0]);
    var tussen = [blad.stap, blad.lijsten[blad.actief].naam, blad.personenTekst(), blad.nogVoet()];
    var l = blad.lijsten[blad.actief];
    blad.tik(l, l.keuzes[0]);
    blad.tik(l, l.keuzes[1]);
    return tussen;
  }, { PERSONEN, SMAKEN, EXTRA });
  expect(uit.r).toEqual(['keuzes', 'Smaken', '1 pers.', 'nog 2']);
  expect(uit.open).toBe(false);
  expect(uit.geleverd[0].keuzes).toEqual([
    { keuze_id: 51, aantal: 1 }, { keuze_id: 11, aantal: 1 }, { keuze_id: 12, aantal: 1 }]);
});

test('volle lijst: tik zegt hoe je wisselt; tik op een bol maakt plaats', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.bewerkt = true;
    blad.start({ keuzelijsten: [a.SMAKEN] }, klaar, [{ keuze_id: 11, aantal: 2 }]);
    var l = blad.lijsten[0];
    blad.tik(l, l.keuzes[1]);
    var melding = blad.melding;
    blad.min1(l, l.keuzes[0]);
    blad.tik(l, l.keuzes[1]);
    return [melding !== '', blad.melding];
  }, { SMAKEN });
  expect(uit.r).toEqual([true, '']);
  expect(uit.geleverd[0].keuzes).toEqual([{ keuze_id: 11, aantal: 1 }, { keuze_id: 12, aantal: 1 }]);
});

test('× bewaart als het compleet is, en gooit een onvolledig blad weg', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.bewerkt = true;
    blad.start({ keuzelijsten: [a.SMAKEN, a.EXTRA] }, klaar, [{ keuze_id: 11, aantal: 2 }]);
    blad.tik(blad.lijsten[1], blad.lijsten[1].keuzes[0]);
    blad.bewaarEnSluit();
    var na1 = blad.open;
    blad.start({ keuzelijsten: [a.SMAKEN] }, klaar);
    blad.bewaarEnSluit();
    return na1;
  }, { SMAKEN, EXTRA });
  expect(uit.r).toBe(false);
  expect(uit.open).toBe(false);
  expect(uit.geleverd.length).toBe(1);
  expect(uit.geleverd[0].namen).toEqual(['Pistache 2x', 'Slagroom']);
});

// C10c (PLAN_KASSA_HANDHELD): het blad bouwt alleen de open lijst, en start() wisselt de stap
// vóór de lijsten, zodat Alpine bij een personen-stap niet eerst de keuzetegels bouwt.
test('alleen de open lijst staat in het blad', async ({ page }) => {
  const uit = await draai(page, function () {
    blad.start({ keuzelijsten: [a.DRANK, a.EXTRA] }, klaar);
    var eerst = blad.actieveLijst().map(function (l) { return l.naam; });
    blad.actief = 1;
    return [eerst, blad.actieveLijst().map(function (l) { return l.naam; })];
  }, { DRANK, EXTRA });
  expect(uit.r).toEqual([['Drankkeuze'], ["Extra's"]]);
});

test('start wisselt de stap vóór de lijsten', async ({ page }) => {
  const volgorde = await page.evaluate((a) => {
    var blad = window.kassaKeuzeblad({});
    var gezet = [];
    var p = new Proxy(blad, { set: function (t, k, v) { gezet.push(k); t[k] = v; return true; } });
    p.start({ keuzelijsten: [a.DRANK] }, function () {});
    return gezet;
  }, { DRANK });
  expect(volgorde.indexOf('stap')).toBeLessThan(volgorde.indexOf('lijsten'));
});
