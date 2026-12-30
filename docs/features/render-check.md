# Render-check (Claude's eigen browser-render)

## Wat

Een Playwright-tool waarmee Claude een pagina lokaal rendert, er een ruwe screenshot van maakt (desktop + mobiel), en die screenshot zelf leest. De werkwijze eist een browser-render-check bij UI-werk; tot nu toe moest Claude die teruggeven aan de productowner ("ik kan dit niet checken"). Met deze tool sluit Claude die lus zelf: render -> de Read-tool leest de PNG visueel -> Claude ziet de pagina en rapporteert wat hij ziet, daarna pas smaak-akkoord van de productowner.

Geen pixel-vergelijking - dat doet de bestaande visual-suite (`tests-browser/visual/`). Deze tool legt alleen vast om te bekijken.

## Waar de code leeft

- `playwright.render.config.js` - eigen config, lokaal-default (`RENDER_BASE_URL`, default `http://localhost:8000`), projects `render-desktop` + `render-mobile`. Bewust los van de visual-config.
- `tests-browser/render/render.spec.js` - leest `RENDER_ROUTE` + `RENDER_NAME`, hergebruikt `tests-browser/visual/fixture.js` (`stabilizePage`, `awaitPageReady`), schrijft `tests-browser/.render-checks/<naam>-<desktop|mobile>.png` en print het pad.
- npm-script: `render`.

## Hoe gebruiken

1. Zorg dat de lokale dev-server draait op `http://localhost:8000/` (zie `/devserver`).
2. `RENDER_ROUTE=/login/ npm run render`
3. Lees de PNG's: `tests-browser/.render-checks/login-desktop.png` en `...-mobile.png`.
4. Beschrijf wat je ziet, doe de render-check, daarna pas smaak-akkoord aan de productowner vragen.

Tegen de feature-server i.p.v. lokaal: `RENDER_BASE_URL=https://... RENDER_ROUTE=/... npm run render`.

Alpine-pagina's die hun inhoud pas na het laden ophalen (zoals het productformulier): geef met `RENDER_WAIT_SELECTOR` de selector mee die verschijnt zodra de data er is, zodat je niet een leeg "Product laden..."-beeld schiet:
`RENDER_WAIT_SELECTOR='.pf-cards .card' RENDER_ROUTE=/products/<id>/bewerken/ npm run render`. Default is `body` (geen wachten, één codepad); een ontbrekende selector laat de run bewust falen (liever falen dan een lege pagina als waarheid).

Ingelogde backoffice-pagina's: `render-auth.setup.js` gebruikt wachtwoordlogin.
Stel `RENDER_USER` en `RENDER_PASS` expliciet in voor een afzonderlijk lokaal testaccount.
De gedeelde publieke demo-identiteit heeft een onbruikbaar wachtwoord en is hiervoor
ongeschikt. De historische scriptdefaults maken dat account niet aan en zijn geen
werkende credentials na veilige demoseeding. Geef het publieke demoaccount geen wachtwoord.

## Wat niet doen

- De PNG-output NOOIT committen (`tests-browser/.render-checks/` is gitignored).
- Geen `toHaveScreenshot` toevoegen - dit is geen regressie-suite.
- Feature-server niet als default; lokaal-eerst zodat je je eigen net-geschreven code ziet.
- Geen succes-claim op UI zonder dat de PNG echt gelezen is.

## Achtergrond

Voortgekomen uit het gesprek "wat mist om Claude op vol vermogen te werken" (2026-06-09): de grootste hefboom is Claude zijn eigen verificatie-lussen laten sluiten i.p.v. ze terug te geven. Zie `docs/plans/PLAN_RENDER_CHECK.md`.
