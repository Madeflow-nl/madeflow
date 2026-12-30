# Webshop dag-overdracht naar de checkout

## Wat het doet
De dag die een klant op de assortiment-/landingspagina kiest (afhaal- of bezorgdag) reist betrouwbaar mee naar de checkout en blijft daar staan — voor afhalen én bezorgen, met of zonder afhaallocatie. De checkout vult nooit stil een andere dag in. Valt een eerder gekozen dag echt weg (zie hieronder), dan ziet de klant een melding en kiest opnieuw, in plaats van ongemerkt op een verkeerde dag te bestellen.

## Waarom het bestaat
De dag leefde op drie ontkoppelde plekken (URL-param `?date=`, localStorage `checkout_preselect`, en de Alpine-state per component) zonder leidende bron. Daardoor kon een wijziging bovenin de balk de checkout niet bereiken: bij afhalen viel de dag stil terug op de eerstvolgende beschikbare dag (vaak de oorspronkelijke, verkeerde dag), bij bezorgen verdween de dag en moest de klant opnieuw kiezen. Resultaat: bestellingen op de verkeerde dag. Dit was een live prod-incident.

## Het besluit (optie A)
Alleen de **dag** reist mee. De keuze **afhalen/bezorgen** blijft een checkout-keuze (de balk bovenin kent alleen afhalen en kan bezorgen niet betekenisvol meegeven). De checkout neemt `fulfilment` dus NIET over uit de overdracht.

## Waar de code leeft
- `static/js/webshop/checkout.js` → `_applyUrlPreselection()` — de **dag** is de enige harde eis; locatie wordt alleen toegepast als die geldig is (dan compacte samenvatting + `preselected=true`), anders staat de dag er wél maar blijft de afhaal/bezorg-toggle zichtbaar (`preselected=false`). `fulfilmentType` wordt niet uit de overdracht gezet.
- `static/js/webshop/checkout.js` → `selectLocation()` — een **expliciet** gekozen dag (`dateExplicit`) wordt nooit stil door `availableDates[0]` vervangen; valt die buiten de lijst, dan `dateUnavailable=true` + dag leeg (zichtbare her-keuze). Een verse checkout zonder keuze mag wél stil naar de eerstvolgende dag.
- `static/js/webshop/checkout.js` → `selectCalendarDate()` — zet `dateExplicit=true` en wist `dateUnavailable`.
- `static/js/webshop/date-picker.js` → `_updateUrl()` — schrijft de dag naar localStorage `checkout_preselect` óók zonder afhaallocatie, zodat de cart-icoon-route (geen URL-params) de dag bewaart voor bezorg/zakelijke klanten.
- `static/js/webshop/date-picker.js` → `init()` — bewaart een dag die via de URL binnenkomt (startpagina -> `/assortiment/?date=...`) meteen met `_bewaarDag()`, ook zonder klik in de balk, en opnieuw bij terugkeer uit de bfcache. Daarvóór kwam het cart-icoon na de startpagina uit op de vroegste dag (E2E 13 okt 2026).
- `templates/webshop/checkout/_form.html` → de "kies opnieuw"-melding (`role="status"` + `aria-live="polite"`, `x-show="dateUnavailable"`) boven beide kalenders (afhaal + bezorg).

## Wanneer valt een dag legitiem weg (de melding)
1. De klant wisselt op de checkout van afhaallocatie (beschikbare dagen zijn per locatie).
2. Het mandje wijzigt waardoor dag-gebonden producten de beschikbare dagen verschuiven (#19).
3. De besteldeadline/cutoff is verstreken tussen kiezen en afrekenen.

## Hoe je het test
- Lokaal rookalarm: `.venv/bin/python scripts/repro_date_sync.py` (Python-playwright; 4 scenario's, moet 4× PASS zijn).
- Canoniek (CI): `tests-browser/unit/checkout-date-sync.spec.js` (`npm run test:browser:unit`).
- Visueel anker van de keuze: `docs/mockups/webshop-dag-overdracht-keuze.html`.

## Wat je hier niet moet doen
- **Niet** `fulfilment` uit de overdracht overnemen in de checkout — dat forceert een bezorg-capabele klant naar afhalen (optie B, bewust verworpen).
- **Niet** `preselected=true` zetten in het locatieloze pad — dat verbergt de afhaal/bezorg-toggle en herintroduceert stil optie B.
- **Niet** een expliciet gekozen dag stil vervangen door een andere; toon de melding en laat de klant kiezen.
- Server-side blijft de fail-closed datum-check de vangrail — zie [checkout-pickup-date-validation.md](checkout-pickup-date-validation.md).
