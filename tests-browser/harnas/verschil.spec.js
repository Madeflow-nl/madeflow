// Schermharnas (ADR-0027): het echte receptscherm tegen de echte Django-views.
// Gestart door recipes/tests/harnas/test_harnas_scherm.py (HARNAS_SCHERM=1); zie het runbook
// docs/runbooks/scherm-gelijk-aan-productie.md.
const fs = require('fs');
const path = require('path');
const { test } = require('@playwright/test');

const API = `http://127.0.0.1:${process.env.HARNAS_POORT}`;
const UIT = process.env.HARNAS_UIT;
const INDEX = '/static/js/sheets/recipe-detail/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
let CONFIG = {};
const ALLEEN = process.env.HARNAS_ALLEEN ? process.env.HARNAS_ALLEEN.split(',') : null;

async function api(pad, methode = 'GET', body) {
  const r = await fetch(API + pad, { method: methode, body, headers: body ? { 'Content-Type': 'application/json' } : {} });
  return r.json();
}

async function open(page, id, log) {
  await page.route('**/recipes/api/**', async (route) => {
    const v = route.request();
    const u = new URL(v.url());
    const body = v.method() === 'POST' ? v.postData() : undefined;
    if (u.pathname === '/recipes/api/calculate/') log.calc = JSON.parse(body);
    if (u.pathname.endsWith('/opslaan/')) {
      const b = JSON.parse(body);
      if (b.structuur) log.structuur.push(b.structuur);
      if (b.productie) log.productie.push(b.productie);
    }
    const r = await fetch(API + u.pathname + u.search, { method: v.method(), body, headers: body ? { 'Content-Type': 'application/json' } : {} });
    const tekst = await r.text();
    if (r.status >= 400) log.fouten.push([u.pathname, r.status, tekst.slice(0, 300)]);
    return route.fulfill({ status: r.status, body: tekst, contentType: 'application/json' });
  });
  page.on('pageerror', (e) => log.fouten.push(['pageerror', String(e)]));
  await page.goto('/static/js/sheets/');
  await page.evaluate(async ([config, index]) => {
    window.showToast = (soort, tekst) => { (window.__toasts = window.__toasts || []).push([soort, tekst]); };
    document.body.innerHTML =
      `<script id="detail-config" type="application/json">${JSON.stringify(config)}</script>` +
      '<div id="root" x-data="recipeDetail"></div>';
    await import(index);
  }, [Object.assign({ recipe_id: id }, CONFIG), INDEX]);
  await page.addScriptTag({ url: ALPINE });
}

// Wacht tot het scherm geladen is, gerekend heeft en niet meer verandert.
async function rust(page) {
  let vorige = null; let stabiel = 0;
  for (let t = 0; t < 80; t++) {
    await page.waitForTimeout(250);
    const s = await page.evaluate(() => {
      const d = window.Alpine && window.Alpine.$data(document.getElementById('root'));
      if (!d || !d.geladen || !d.calculationResult || d.isCalculating || d._calcTimeout && false) return null;
      return JSON.stringify([d.calculationResult.total_dough_weight, d.cards.map((c) => c.ingredients.map((i) => i.amount_grams))]);
    });
    if (s && s === vorige) { if (++stabiel >= 4) return true; } else { vorige = s; stabiel = 0; }
  }
  return false;
}

async function meet(page) {
  return page.evaluate(() => {
    const d = window.Alpine.$data(document.getElementById('root'));
    const engine = {};
    (d.calculationResult.components || []).forEach((c) => (c.ingredients || []).forEach((i) => {
      engine[i.ingredient_name] = (engine[i.ingredient_name] || 0) + (+i.grams || 0);
    }));
    const kaart = {};
    d.cards.forEach((c) => c.ingredients.forEach((i) => {
      if (i.childRef || !i.name) return;
      kaart[i.name] = (kaart[i.name] || 0) + (parseFloat(i.amount_grams) || 0);
    }));
    const kaarten = d.cards.map((c) => ({ naam: c.name, type: c.type, rijen: c.ingredients.map((i) => [i.name, i.percentage, i.amount_grams, !!i.childRef, !!i.inherited]) }));
    return { engine, kaart, kaarten, quantity: d.quantity, finalWeight: d.finalWeight, toasts: window.__toasts || [] };
  });
}

function vergelijk(scherm, db, absoluut) {
  const tS = Object.values(scherm).reduce((a, b) => a + b, 0);
  const tD = Object.values(db).reduce((a, b) => a + b, 0);
  const f = absoluut || !tD ? 1 : tS / tD;
  const uit = [];
  for (const k of new Set([...Object.keys(scherm), ...Object.keys(db)])) {
    const s = scherm[k] || 0; const p = (db[k] || 0) * f;
    if (Math.abs(s - p) > Math.max(0.5 * Math.max(1, f), 0.001 * Math.max(s, p))) uit.push([k, Math.round(s * 100) / 100, Math.round(p * 100) / 100]);
  }
  return { totaalScherm: Math.round(tS * 100) / 100, totaalDb: Math.round(tD * f * 100) / 100, afwijkingen: uit };
}

function verschilStaat(a, b, pad = '') {
  const uit = [];
  if (typeof a !== typeof b || a === null || b === null || typeof a !== 'object') {
    if (JSON.stringify(a) !== JSON.stringify(b)) uit.push(`${pad}: ${JSON.stringify(a)} -> ${JSON.stringify(b)}`);
    return uit;
  }
  const sleutels = new Set([...Object.keys(a), ...Object.keys(b)]);
  for (const k of sleutels) uit.push(...verschilStaat(a[k], b[k], pad + '/' + k));
  return uit;
}

async function vergelijkMetDb(page, naam, scherm) {
  const db = await api(`/db/${encodeURIComponent(naam)}?q=${parseInt(scherm.quantity, 10) || ''}`);
  const absoluut = db.final_weight !== 'None';
  return { engine_vs_db: vergelijk(scherm.engine, db.per_ingredient, absoluut), kaart_vs_db: vergelijk(scherm.kaart, db.per_ingredient, absoluut), db_totaal: Object.values(db.per_ingredient).reduce((a, b) => a + b, 0) };
}

test('schermharnas receptvormen', async ({ browser }) => {
  test.setTimeout(5_400_000);
  const start = await api('/vormen');
  CONFIG = start.config;
  const vormen = start.vormen.filter((v) => !ALLEEN || ALLEEN.includes(v.naam));
  const resultaten = {};
  for (const { naam, id } of vormen) {
    const r = { id };
    resultaten[naam] = r;
    try {
      // A. laden en vergelijken
      let ctx = await browser.newContext(); let page = await ctx.newPage();
      let log = { calc: null, structuur: [], productie: [], fouten: [] };
      await open(page, id, log);
      r.rust = await rust(page);
      const scherm = await meet(page);
      r.laden = { ...(await vergelijkMetDb(page, naam, scherm)), quantity: scherm.quantity };
      r.kaarten = scherm.kaarten;
      r.calcPayload = log.calc;

      // R. opslaan zonder wijziging, twee keer (structure-update zoals Opslaan het stuurt)
      const voor = (await api(`/snap/${encodeURIComponent(naam)}`, 'POST')).staat;
      await page.evaluate(async () => { const d = window.Alpine.$data(document.getElementById('root')); await d._postStructure(); await d.reloadAfterSave(); });
      await rust(page);
      const na1 = (await api(`/staat/${encodeURIComponent(naam)}`)).staat;
      const scherm1 = await meet(page);
      const cmp1 = (await vergelijkMetDb(page, naam, scherm1)).engine_vs_db;
      await page.evaluate(async () => { const d = window.Alpine.$data(document.getElementById('root')); await d._postStructure(); await d.reloadAfterSave(); });
      await rust(page);
      const scherm2 = await meet(page);
      const na2 = (await api(`/terug/${encodeURIComponent(naam)}`, 'POST')).staat;
      r.roundtrip = {
        opslag1: verschilStaat(voor, na1), opslag2: verschilStaat(na1, na2),
        scherm_na_opslag_vs_db: cmp1,
        payload: log.structuur[0],
      };
      r.fouten = log.fouten.slice();
      await ctx.close();

      // C. een regel wijzigen (gewicht +10% op de eerste eigen regel die geen meel is), opslaan, vergelijken
      ctx = await browser.newContext(); page = await ctx.newPage();
      log = { calc: null, structuur: [], productie: [], fouten: [] };
      await open(page, id, log);
      await rust(page);
      const voorC = (await api(`/snap/${encodeURIComponent(naam)}`, 'POST')).staat;
      const schermC0 = await meet(page);
      const gewijzigd = await page.evaluate(() => {
        const d = window.Alpine.$data(document.getElementById('root'));
        const kaart = d.cards.find((c) => c.type === 'hoofddeeg') || d.cards[0];
        const kandidaten = kaart.ingredients.filter((i) => !i.childRef && !i.inherited && i.name && parseFloat(i.amount_grams) > 0);
        const ing = kandidaten.find((i) => !i.is_flour) || kandidaten[0];
        if (!ing) return null;
        const oud = parseFloat(ing.amount_grams); const nieuw = Math.round(oud * 1.1 * 10) / 10;
        // Variant op slot: het gewicht van een eigen regel is alleen-lezen, de bakker typt het
        // percentage. Dan dat doen, anders meet de proef niets.
        if (typeof d.gramOpSlot === 'function' && d.gramOpSlot(kaart, ing)) {
          const pctOud = parseFloat(ing.percentage); const pctNieuw = Math.round(pctOud * 1.1 * 100) / 100;
          d.onAnyPctInput(kaart, ing, String(pctNieuw));
          return { naam: ing.name, soort: 'pct', oud: pctOud, nieuw: pctNieuw };
        }
        d.onAnyGramInput(kaart, ing, String(nieuw));
        return { naam: ing.name, soort: 'gram', oud, nieuw };
      });
      await rust(page);
      const schermC1 = await meet(page);
      // De echte opslagknop: die wist de wijzigvlag en herlaadt, zodat het scherm daarna de
      // opgeslagen stand toont (met het rekenblad aan: het rekenblad).
      await page.evaluate(async () => { const d = window.Alpine.$data(document.getElementById('root')); await d.saveAll(); });
      await rust(page);
      const schermC2 = await meet(page);
      const naC = (await api(`/staat/${encodeURIComponent(naam)}`)).staat;
      const cmpC = await vergelijkMetDb(page, naam, schermC2);
      await page.evaluate(async () => { const d = window.Alpine.$data(document.getElementById('root')); await d._postStructure(); await d.reloadAfterSave(); });
      await rust(page);
      const naC2 = (await api(`/terug/${encodeURIComponent(naam)}`, 'POST')).staat;
      // Bijvangst: wat er in de database veranderde buiten de getypte regel. Een percentage van
      // een andere regel, of een koppeling (percentage, of het gewicht als er geen percentage is).
      const bijvangst = [];
      if (gewijzigd) {
        const anders = (a, b) => (a === 'None') !== (b === 'None') || (a !== 'None' && Math.abs(parseFloat(a) - parseFloat(b)) > Math.max(0.011, 0.002 * Math.abs(parseFloat(a))));
        voorC.regels.forEach((rij, i) => {
          const na = naC.regels.find((x) => x[0] === rij[0]);
          if (!na) { bijvangst.push(['regel weg', rij[1]]); return; }
          if (rij[1] === gewijzigd.naam) return;
          if (anders(rij[2], na[2])) bijvangst.push(['pct', rij[1], rij[2], na[2]]);
          else if (rij[2] === 'None' && anders(rij[3], na[3])) bijvangst.push(['gram', rij[1], rij[3], na[3]]);
        });
        voorC.koppels.forEach((k) => {
          const na = naC.koppels.find((x) => x.kind === k.kind);
          if (!na) { bijvangst.push(['koppel weg', k.kind]); return; }
          if (anders(k.pct, na.pct)) bijvangst.push(['koppel pct', k.kind, k.pct, na.pct]);
          else if (k.pct === 'None' && anders(k.gram, na.gram)) bijvangst.push(['koppel gram', k.kind, k.gram, na.gram]);
        });
      }
      r.regel = { gewijzigd, bijvangst, voor: schermC0.kaart, getypt: schermC1.kaart, na_opslag: schermC2.kaart, db: verschilStaat(voorC, naC),
        engine_vs_db: cmpC.engine_vs_db, kaart_vs_db: cmpC.kaart_vs_db, opslag2: verschilStaat(naC, naC2) };
      r.foutenC = log.fouten.slice();
      await ctx.close();
    } catch (e) {
      r.uitzondering = String(e && e.stack || e);
    }
    fs.writeFileSync(path.join(UIT, 'resultaten.json'), JSON.stringify(resultaten, null, 1));
  }
  await api('/einde', 'POST');
});
