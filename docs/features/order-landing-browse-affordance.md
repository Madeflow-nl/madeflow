# Order landing — rondkijken-affordance + welcome-refactor + login-modal

## Wat het doet

`/bestellen/start/` is herontworpen. De feature is gegroeid van "rondkijken-knop toevoegen" naar een complete refactor van het welcome-blok, kalender-styling en login-flow. Per customer-type:

**B2B (logged-in)**:
- Welcome: foto + greeting + line2 ("Kies een dag en we stellen het assortiment voor je samen.") in één rij.
- Kalender met 1.5px gold-border, bold + accent maand-header en weekday-labels, accent-tint op beschikbare data, sterkere accent op hover. Geen pre-selectie van datum.
- Eén "Eerst rondkijken" knop onderaan (max-width 360px, gecentreerd). Klikken op een datum gaat automatisch door naar het assortiment.

**Retail (logged-in)**:
- Welcome zoals B2B (foto + greeting + brandkit-line2).
- Genummerde stappen onder de welcome: "1. Waar wil je afhalen?" + locatie-tegels, daarna "2. Wanneer wil je bestellen?" + kalender.
- Eén "Eerst rondkijken" knop onderaan.

**Anonymous**:
- Welcome als retail. Daarna inline "**Heb je een account? Log dan hier in**" als accent-link direct na line2.
- Klik op de login-link opent een **modal-overlay** (Alpine-component) met brandkit-logo + "Inloggen" titel + email + wachtwoord + submit. Submit via fetch naar `/account/login/` met CSRF-header en `next` = huidige URL. Bij success: page reload, klant ingelogd. Bij error: error-message in modal.
- Zelfde genummerde stappen en CTA-knop als retail.

Verwijderd uit alle flows: oude `.landing-skip` link, "Hoe werkt bestellen?" steps-card, welcome-hint pill, welcome-line1 (vraag-prompt), welcome-line3 (slogan), tweekoloms knoppenrij, smart-default datum-selectie.

Plan-bron: `docs/plans/PLAN_ORDER_LANDING_RONDKIJKEN_CTA.md`. Visuele ankers:
- `docs/commitplan/order-landing-skip-mockup.html` (eerste-iteratie mockup, niet meer 1-op-1 geldig).
- `docs/commitplan/welcome-blok-tweak-mockup.html` (welcome-opruim + layout).
- `docs/commitplan/retail-flow-aanpassing-mockup.html` (retail-refactor + login-banner).
- `docs/commitplan/login-btn-varianten-mockup.html` (afgewogen alternatieven voor login-knop).
- `docs/commitplan/login-modal-logo-mockup.html` (logo-positie in modal, variant 3 gekozen).

## Waar de code leeft

- `templates/webshop/order_landing.html` — welcome-row (uniform voor alle flows), genummerde section-headers voor retail/anonymous, alleen voor anonymous: welcome-login-link + login-modal-overlay.
- `static/webshop/css/pages/_order-landing.css` (629 regels, baseline) — alle page-specifieke styling: welcome-row + welcome-text-block, welcome-login-link, login-modal-overlay + card + form, .btn-secondary.btn-accent modifier, .landing-section .calendar / .cal-month / .cal-weekday accent-overrides.
- `static/js/webshop/order-landing.js` — Alpine orderLanding component: kalender-state + login-modal-state (loginOpen, loginEmail, loginPassword, loginError, loginLoading, loginNextUrl, submitLogin()). Geen smart-default meer.
- `shop/tests_order_landing_browse.py` — 22 tests voor browse-affordance + welcome-refactor + login (in aparte file om hoofdtest-file onder 400-regel budget te houden).
- `shop/tests_order_landing.py` — bestaande view-context tests, één aangepast (welcome-login-btn → welcome-login-link).

Globaal raken (niet page-specifiek):
- `static/webshop/css/style.css`, `_status.css`, `_checkout.css`, `_detail-panel.css` — `--accent-light-bg` / `--accent-border-color` gerenamed naar de echte brandkit-variabelen `--color-accent-light-bg` / `--color-accent-border` (27 voorkomens).
- `static/webshop/css/style.css` `.date-bar` — ondoorzichtige basis (linear-gradient trick) zodat semi-transparante accent-tint geen scroll-through veroorzaakt.

Geen wijziging in `shop/views/order_landing.py`, `shop/views/checkout.py:products`, of `accounts/views/shop_auth.py`. Modal hergebruikt bestaande shop-login URL.

## Hoe je het test

```
python manage.py test shop.tests_order_landing shop.tests_order_landing_browse --keepdb -v 0
```

Browser-render-check op feature-server (`make deploy-test` → `deploy@feature-server`), per flow:
- B2B logged-in: welcome-row + kalender + één knop. Geen login-link.
- Retail logged-in: welcome + stap 1 (locatie) + stap 2 (kalender) + knop. Geen login-link.
- Anonymous: welcome met login-link, stap 1, stap 2, knop. Klik op login-link → modal opent met logo + form. Submit met goede creds → page reload als logged-in. Submit met foute creds → error in modal.

Plus: scroll op `/assortiment/` — date-bar bovenaan blijft ondoorzichtig (regressie-vangnet).

## Wat niet doen

- Geen pill-radius (999px / 50%) op enig element. DESIGN_SYSTEM ladder is 4/6/8/10/12; pill alleen voor radio-button (sectie 363-368).
- Geen wijzigingen aan `ctaLabel`, `canProceed`, `ctaUrl`, `goToAssortiment` getters in `order-landing.js` — `selectDate` gebruikt `goToAssortiment` nog voor auto-redirect bij datum-klik.
- Geen brandkit-veld voor login-link-tekst of modal-titel. Vaste platform-copy.
- Geen promotie van `.btn-accent` modifier naar shared CSS zonder een tweede gebruik-locatie elders.
- Geen herintroductie van smart-default datum-selectie of welcome-hint pill of steps-card — die zijn bewust verwijderd na render-check feedback.
- Geen `var(--accent-light-bg)` of `var(--accent-border-color)` (zonder `--color-` prefix) gebruiken — die variabelen bestaan niet in productie, brandkit produceert alleen `--color-accent-light-bg` en `--color-accent-border`.

## Post-launch verificatie

Twee metrics na release:

1. **Browse-traffic**: percentage klanten dat via `?browse=1` de products-page binnenkomt (vóór/na vergelijking). Plausible event op `.welcome-login-link` en `.landing-cta-secondary` clicks, of server-log-grep op `path=/assortiment/ AND query_string contains browse=1`.
2. **Login-conversie via modal**: percentage anonymous-sessions waarin login-modal opent én de klant succesvol inlogt vóór checkout. Plausible event op modal-open en op succesvol form-submit.

Als beide metrics na 4 weken geen meetbaar effect tonen, dan zijn componenten kandidaat voor versimpeling in een latere iteratie.
