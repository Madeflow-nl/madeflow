// Render-check: schiet een ruwe screenshot van een pagina zodat Claude hem kan
// lezen (de Read-tool ziet afbeeldingen). GEEN pixel-vergelijking - dat doet de
// visual-suite. Route + naam via env, zodat een enkele spec elke pagina schiet.
//
// Gebruik:  RENDER_ROUTE=/login/ npm run render
//           Alpine-laadpagina (wacht tot de inhoud er is):
//           RENDER_WAIT_SELECTOR='.pf-cards .card' RENDER_ROUTE=/products/12/bewerken/ npm run render
// Output:   tests-browser/.render-checks/<naam>-<desktop|mobile>.png  (gitignored)
const { test } = require('@playwright/test');
const path = require('path');
const { awaitPageReady } = require('../visual/fixture');

function slugify(route) {
  const s = route.replace(/^\/+|\/+$/g, '').replace(/\//g, '-');
  return s || 'home';
}

const ROUTE = process.env.RENDER_ROUTE || '/login/';
const NAME = process.env.RENDER_NAME || slugify(ROUTE);
const WAIT = process.env.RENDER_WAIT_SELECTOR || 'body';

test('render', async ({ page }, testInfo) => {
  // GEEN klok-bevriezen (anders dan de visual-suite). De render-check moet de
  // echte nu-staat tonen, geen deterministische tijdreis - een beeld dat liegt
  // is erger dan geen beeld. Alleen reduced-motion + awaitPageReady (animaties
  // uit, fonts wachten) stabiliseren zonder de staat te vervalsen.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(ROUTE);
  await awaitPageReady(page);

  // Wacht op Alpine-pagina's die hun inhoud na het laden ophalen. Default 'body'
  // is meteen aanwezig (één codepad, geen wachtkosten); geef een echte selector
  // mee via RENDER_WAIT_SELECTOR. Liever falen op een ontbrekende selector dan
  // een leeg "Product laden..."-beeld als waarheid schieten (incident 11 juni).
  await page.locator(WAIT).first().waitFor({ state: 'visible', timeout: 20_000 });
  if (WAIT !== 'body') {
    await page.waitForTimeout(300); // korte settle alleen bij een echte wachtselector
  }

  const project = testInfo.project.name.replace(/^render-/, ''); // desktop | mobile
  const outPath = path.join('tests-browser/.render-checks', `${NAME}-${project}.png`);
  await page.screenshot({ path: outPath, fullPage: true });
  console.log(`geschreven: ${outPath}`);
});
