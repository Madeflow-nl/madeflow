# Browser tests (Playwright)

## Waarom

Plannen hebben "Verificatie"-secties met concrete browser-checks ("open recept X, controleer dat Y zichtbaar is, klik Z, verifieer grammen"). Die stappen worden nu geautomatiseerd via Playwright, zodat Claude ze kan uitvoeren in plaats van de gebruiker.

## Waar draait het tegen

- **Test-server (default)**: `https://testbakker-feature-backoffice.madeflow.nl`
- Reden: aparte feature-tenant met realistische data (52 producten, 16 recepten uit korenschoof prod gekopieerd). NOOIT tegen prod.
- Override via `FEATURE_BASE_URL` in `.env.playwright` als je lokaal wilt testen.

## Credentials

Staan in `.env.playwright` (niet in git):

```
FEATURE_USER_PASSWORD=<wachtwoord van feature-user>
FEATURE_USER_USERNAME=feature-user  # optioneel, default feature-user
FEATURE_BASE_URL=https://...        # optioneel
```

## Commando's

| Commando | Wat |
|---|---|
| `npm run test:browser` | Alle projects (5 browsers) |
| `npm run test:browser:desktop` | Alleen chromium, firefox, webkit |
| `npm run test:browser:mobile` | Alleen mobile-chrome, mobile-safari |
| `npm run test:browser:ui` | Playwright UI mode voor debuggen |
| `npm run test:browser:headed` | Zichtbare browser (niet headless) |
| `npx playwright test specs/smoke.spec.js` | Specifiek bestand |
| `npx playwright show-report` | HTML rapport open na run |

## Structuur

```
tests-browser/
  auth.setup.js           # login 1x, storage-state bewaard in .auth/user.json
  specs/
    smoke.spec.js         # dashboard + recipes index bereikbaar
    recipe-detail-*.spec.js  # per feature een bestand (unit-specs in tests-browser/unit/)
```

Elke spec start met een al ingelogde sessie (storage-state wordt automatisch ingeladen via `playwright.config.js`).

## Hoe Claude dit gebruikt

Een plan met verificatie-stappen als:

> - Tarwe Voordeeg verschijnt als ingredient-rij in Hoofddeeg EN als eigen kaart
> - Grammen schalen bij wijziging stuksgewicht

wordt vertaald naar een spec-bestand. Claude draait `npx playwright test` en rapporteert pass/fail per stap terug. Bij falen gebruikt Claude de screenshot + trace (in `test-results/`) om te diagnoseren.

## Safari 14 / iOS 14 baseline

De `webkit` en `mobile-safari` projects draaien Playwright's WebKit engine, die **huidige Safari** volgt - niet Safari 14. Dit vangt de meeste webkit-quirks maar niet "deze API is pas in Safari 15.4 gelanceerd"-regressies. Voor harde Safari 14 / iOS 14 validatie: BrowserStack of een echt toestel. De fallbacks in de code (crypto.randomUUID, structuredClone, etc.) blijven de eerste verdedigingslinie.

## Wat NIET testen via browser tests

- Unit logic (gebruik Django TestCase)
- API contracts (gebruik DRF test client)
- Query budgets (gebruik `assertNumQueries`)

Browser tests zijn voor dingen die alleen in een echte browser breken: JS-timing, Alpine reactivity, form-submit roundtrip, visuele elementen.
