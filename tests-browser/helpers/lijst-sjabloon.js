// Zet een echte lijst-template (Klanten, Facturen) in de browser-unit-pagina, met de echte
// Alpine, list-controller.js en het script van de pagina. De Django-tags gaan eruit: vertaalde
// tekst blijft als Nederlandse brontekst staan, de rest verdwijnt. Het lijstverzoek blijft hangen
// tot de test het zelf afrondt, zodat de laadtoestand te bekijken is.
//
// Gebruik: await zetLijstOp(page, { sjabloon, partials, script, lijstUrl });
//          await lijstAntwoord(page, { items: [], counts: {}, total: 0 });

async function zetLijstOp(page, { sjabloon, partials, script, lijstUrl }) {
  await page.goto('/');
  await page.evaluate(async ([sjabloon, partials, lijstUrl]) => {
    const haal = (pad) => fetch('/templates/' + pad).then((r) => r.text());
    let html = await haal(sjabloon);
    const includes = html.match(/\{% include "[^"]+"[^%]*%\}/g) || [];
    for (const tag of includes) {
      const pad = tag.match(/"([^"]+)"/)[1];
      html = html.replace(tag, pad.startsWith(partials) ? await haal(pad) : '');
    }
    html = html
      .replace(/<(script|link)\b[^>]*>(<\/script>)?/g, '')
      .replace(/\{% translate "([^"]*)"[^%]*%\}/g, (_, tekst) => (/ as \w+ %\}$/.test(_) ? '' : tekst))
      .replace(/\{% blocktranslate[\s\S]*?\{% endblocktranslate %\}/g, '')
      .replace(/\{%[\s\S]*?%\}/g, '')
      .replace(/\{#[\s\S]*?#\}/g, '')
      .replace(/\{\{[\s\S]*?\}\}/g, '');

    window.__lijstVerzoeken = 0;
    window.__los = null;
    window.fetch = (url) => {
      if (String(url).indexOf(lijstUrl) === 0) {
        window.__lijstVerzoeken += 1;
        return new Promise((klaar) => {
          window.__los = (data) => klaar({ ok: true, json: () => Promise.resolve(data) });
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    };
    window.showToast = () => {};
    window.loadWeetje = () => Promise.resolve(null);
    document.body.innerHTML = html;
  }, [sjabloon, partials || '', lijstUrl]);
  // base.html laadt de bedrag-hulp voor elk backoffice-scherm (NL-23a); de lijstscripts leunen erop.
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/list-controller.js' });
  await page.addScriptTag({ url: script });
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.waitForFunction(() => window.__lijstVerzoeken > 0);
  // Het verzoek loopt al voordat Alpine de pagina heeft getekend: wacht tot de laadtoestand er staat.
  await page.waitForFunction(() => document.querySelector('.table-card').classList.contains('is-loading'));
  await getekend(page);
}

// Wacht twee beeldverversingen, zodat alles wat Alpine in dezelfde ronde bijwerkt er staat.
function getekend(page) {
  return page.evaluate(() => new Promise((klaar) => requestAnimationFrame(() => requestAnimationFrame(klaar))));
}

// Rondt het hangende lijstverzoek af en wacht tot Alpine de pagina heeft bijgewerkt.
async function lijstAntwoord(page, data) {
  await page.evaluate((data) => { const los = window.__los; window.__los = null; los(data); }, data);
  await page.waitForFunction(() => !document.querySelector('.table-card').classList.contains('is-loading'));
  await getekend(page);
}

// Telt wat er staat: laadregels, en of de lege staat zichtbaar is.
function stand(page, laadregel) {
  return page.evaluate((laadregel) => {
    const zichtbaar = (el) => !!el && getComputedStyle(el).display !== 'none';
    return {
      laadregels: document.querySelectorAll(laadregel).length,
      leeg: zichtbaar(document.querySelector('.empty-state')),
      laadt: document.querySelector('.table-card').classList.contains('is-loading'),
      verzoeken: window.__lijstVerzoeken,
    };
  }, laadregel);
}

module.exports = { zetLijstOp, lijstAntwoord, stand };
