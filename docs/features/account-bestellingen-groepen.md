# Account-bestellingen groeperen + accountgegevens verhuizen

## Wat het doet

Op `/account/bestellingen/` (webshop self-service) worden orders gesplitst in twee groepen: **Actieve bestellingen** (lopend, datum in toekomst) en **Eerdere bestellingen** (afgerond / geannuleerd / datum verleden). Eerste 5 eerdere zichtbaar, rest achter "Meer tonen"-knop. Card-header toont datum prominent met een relatief-pill bij actief ("over 2 dagen"), locatie-regel met label ("Afhaalpunt:" of "Bezorgadres:"), ordernummer secundair. Knop "Bekijken / wijzigen" reageert op `OrderEditService.can_edit()`; klant ziet "Bekijken" zodra wijzigen niet meer kan.

Het accountgegevens-blok (Naam, E-mail, Prijscategorie, Betaaltermijn) verhuist 1-op-1 van `bestellingen.html` naar `gegevens.html`. Geen herontwerp van die pagina nu (komt in een latere iteratie).

Plan-bron: `docs/plans/PLAN_ACCOUNT_BESTELLINGEN_GROEPEN.md`. Mockup-anker: `docs/plans/MOCKUP_ACCOUNT_BESTELLINGEN_GROEPEN.html` (variant B akkoord 2026-05-18).

## Waar de code leeft

- `orders/services/order_classification.py` - pure classificatie-helpers (`is_active_for_customer`, `effective_fulfilment_date`, `classify_orders`). Werkt op al-opgehaalde orders, geen DB-queries, geen tenant-context.
- `shop/templatetags/relative_date.py` - `relative_label_text(d, today)` helper en `{% relative_label %}` simple-tag voor "vandaag" / "morgen" / "over X dagen" / "" (>7 dagen of verleden).
- `accounts/services/account_orders_overview.py` (COMMIT_3) - read-side service die orders ophaalt, classificeert, locatie-labels opbouwt en `is_editable` per actieve order resolvet via `OrderEditService.can_edit()`. Returnt `AccountOrdersOverview(active, past, past_total_count, past_initial_limit)`.
- `accounts/views/shop_self_service.py:shop_orders` (COMMIT_3) - roept de overview-service aan en geeft door aan template.
- `accounts/views/shop_self_service.py:shop_profile` (COMMIT_4) - krijgt account_*-context-keys (verhuisd vanaf shop_orders).
- `shop/templates/shop/account/bestellingen.html` (COMMIT_3) - twee groep-koppen, Alpine `x-show` op de wrapper-div voor "Meer tonen", geen `$index` (werkt niet buiten `x-for`).
- `shop/templates/shop/account/gegevens.html` (COMMIT_4) - krijgt accountgegevens-blok bovenaan.
- `static/css/shop-bestellingen.css` (COMMIT_2 extract; COMMIT_3 nieuwe classes) - alle pagina-styling, niet meer inline in template.

## Queries per pagina

Sinds 3 dec 2026 haalt `build_for_customer` de regels van alle bestellingen in één query op (`with_reorder_data` uit `shop/services/reorder.py`, met de cadeaucheck erin) en zet het de al geladen klant op elke bestelling. Daarvoor kostte elke bestelling drie queries: klant, prijscategorie en regels. De test vergelijkt het aantal queries bij veel en bij weinig bestellingen.

## Classificatie-regel

Een order is **actief** als:
1. `status NOT IN {completed, cancelled, refunded, failed}`, EN
2. `effective_fulfilment_date(order) is not None`, EN
3. `effective_fulfilment_date(order) >= today`.

`effective_fulfilment_date` = `pickup_date if pickup_date is not None else delivery_date` (pickup-leidend, akkoord 2026-05-18 ook bij rare data met beide datums ingevuld).

Alles wat geen actief is, is **eerdere**.

Sortering: actief op effective_date oplopend (eerstvolgende bovenaan); eerdere op effective_date aflopend (recentste eerst), None laatst.

## Hoe je het test

```
python manage.py test orders.tests_order_classification orders.tests_account_orders_overview shop.tests_relative_date accounts.tests_bestellingen_groepen accounts.tests_bestellingen_card_inhoud accounts.tests_shop_profile.ShopProfileAccountInfoBlockTests --keepdb -v 0
```

Test-locaties:
- `orders.tests_order_classification` (COMMIT_1) - classificatie en relatief-datum-helpers.
- `shop.tests_relative_date` (COMMIT_1) - relatief-label "vandaag" / "morgen" / "over X dagen".
- `orders.tests_account_orders_overview` (COMMIT_3) - service-niveau overview-bouw, locatie-resolutie, past-verb-mapping, is_editable via mock.
- `accounts.tests_bestellingen_groepen` (COMMIT_3) - groep-splitsing, tenant-isolation, query-budget.
- `accounts.tests_bestellingen_card_inhoud` (COMMIT_3) - knop-tekst dynamisch, "Meer tonen", HTML-fragments variant-B header.
- `accounts.tests_shop_profile.ShopProfileAccountInfoBlockTests` (COMMIT_4) - accountgegevens-blok verhuisd, context-keys + HTML-asserties + email-fallback.
- `accounts.tests_bestellingen.test_account_info_not_in_bestellingen_context` (COMMIT_4) - regressie-vangnet: blok staat niet meer op bestellingen-pagina.

## Wat niet doen

- Geen herontwerp van `gegevens.html` (latere iteratie).
- Geen filter/zoek in eerdere bestellingen.
- Geen URL-pagination; "Meer tonen" via Alpine wrapper-div is de afspraak.
- Geen drie-groepen-variant (pending/failed valt onder actief).
- Geen datum-relatief in past-cards ("3 dagen geleden") - alleen toekomst krijgt een pill.
- Geen aanpassingen aan email-templates, pakbon, backoffice-order-list of order_edit.html.
- Geen Model-method op Order voor classificatie - blijft puur in service-laag (geen tenant-leak-risico).
