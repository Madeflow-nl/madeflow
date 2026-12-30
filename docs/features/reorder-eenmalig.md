# Reorder-eenmalig (Bestel opnieuw)

## Wat het doet
De ingelogde klant ziet op drie plekken een "Bestel opnieuw" knop: op de bevestigingspagina van een net afgeronde order (`/bevestiging/<token>/`), in de orderhistorie (`/account/bestellingen/`), en bij een e-mail-link met `?reorder=<token>` op de assortimentspagina (`/assortiment/`). Eén klik vult de winkelwagen met de regels van de gekozen order en stuurt door naar `/winkelwagen/` (= redirect naar de checkout). Gedeactiveerde of verwijderde producten worden weggelaten; als er regels worden overgeslagen verschijnt een toast ("X regel(s) zijn niet meer beschikbaar") voordat de navigatie 1.5 seconde later plaatsvindt. De winkelwagen wordt volledig vervangen, niet samengevoegd, om consistent gedrag tussen de drie entry-points te garanderen.

## Waarom het bestaat
Vóór dit spoor bestonden er drie subtiel verschillende reorder-implementaties: confirmation had een bug die de cart niet vulde (JSON ingebed in een `x-data` attribuut, quote-escape-conflict), products en bestellingen werkten wel maar met een magere cart-shape die varianten en opties verloor. Drift was onontkoombaar bij toekomstige wijzigingen, en Spoor 2 (auto-herhalende bestellingen) had geen herbruikbaar fundament. Eén service plus één component zet de fundering recht en lost de productie-bug op.

## Waar de code leeft
- `shop/services/reorder.py` - `build_cart_items_from_order(order, *, price_lookup=None)` retourneert `(cart_items, skipped_count)`. Pure functie, geen DB-writes, geen tenant-scoping (caller is verantwoordelijk). Pakt huidige prijs (niet historisch), filtert inactieve en verwijderde producten weg, bewaart varianten en opties in de cart-shape. Optionele `price_lookup` kwarg laat batch-callers (zoals `shop_orders`) N+1 op `resolve_price` vermijden.
- `static/js/webshop/reorder.js` - global `reorderFromOrder(dataElementId, skippedCount)`. Leest JSON uit een `<script type="application/json">` blok via `document.getElementById(...)`, vervangt `localStorage 'cart'`, dispatched `cart-updated`, dispatched `reorder-skipped` bij `skippedCount > 0`, navigeert naar `/winkelwagen/` (met 1.5s vertraging als er een skip was zodat de toast zichtbaar blijft). Safari 14 baseline.
- `shop/views/status.py::confirmation` - bouwt context via de service voor `templates/webshop/confirmation.html`.
- `shop/views/checkout.py::products` - idem voor `templates/webshop/products.html` bij `?reorder=` URL-param.
- `accounts/views/shop_self_service.py::shop_orders` - bouwt een `price_lookup` map via één bulk-iteratie over unieke producten, roept de service per order aan met deze map. Output staat in `orders_data` voor `shop/templates/shop/account/bestellingen.html`.
- Drie templates renderen de payload via `{{ ...|json_script:"..." }}`, de knop callt `reorderFromOrder(...)`, en de Alpine-root listent op `@reorder-skipped.window` om de page-local `showToast(...)` aan te roepen. Confirmation heeft een eigen kleine toast-widget (geen page-local showToast vooraf aanwezig); products en bestellingen hergebruiken hun bestaande toast-methodes.
- `shop/tests_reorder.py` - service-tests (7) en `shop/tests_reorder_views.py` - view-tests per entry-point (5) + query-baseline (1).

## Hoe je het test
```
python manage.py test shop.tests_reorder shop.tests_reorder_views --keepdb -v0
```
Service-tests (COMMIT_1):
- `test_happy_path_two_lines` - twee actieve producten, geen varianten, twee cart-items met de juiste shape.
- `test_skips_deactivated_product` - één inactief + één actief, één cart-item, `skipped_count == 1`.
- `test_skips_deleted_product` - product via `archive()` gesoftdelete, regel valt weg.
- `test_uses_current_price` - prijsmutatie sinds order, cart krijgt huidige prijs.
- `test_includes_variants_and_options` - variant + twee opties, cart-shape bevat `selected_option_ids` en `options_total`.
- `test_empty_order` - order zonder lines, lege lijst, `skipped_count == 0`.
- `test_tenant_isolation_sanity` - service is object-niveau, scoping in caller; geen tenant-leak.

View-tests (COMMIT_2):
- `test_confirmation_view_provides_reorder_context` - confirmation view rendert `reorder_items` + `reorder_skipped_count` in context.
- `test_account_orders_view_provides_per_order_reorder_data` - per order in queryset: `cart_items`, `reorder_skipped_count`, `reorder_element_id`.
- `test_products_view_with_reorder_query` - `/assortiment/?reorder=<token>` rendert context met cart-shape.
- `test_cross_tenant_reorder_blocked` - onbekend/cross-tenant tracking_token geeft 404 (zonder de service te raken).
- `test_unauthenticated_redirects_to_login` - anoniem op `/account/bestellingen/` redirect naar login.
- `test_account_orders_query_budget` - 15 orders x 3 lines, query-count <= 80 (regressie-vangnet).

Browser-validatie op feature-server: knop op alle drie entry-points doortrekken, cart bevat juiste regels, navigatie naar checkout, toast verschijnt bij testorder met 1 inactief product.

## Query-budget op `/account/bestellingen/`

Gemeten op 2026-05-12 met 15 orders x 3 lines op 3 unieke producten: **79 queries**. Vergrendeld op `<= 80` via `assertLessEqual` in `test_account_orders_query_budget` als regressie-vangnet. Belangrijkste optimalisatie: `shop_orders` view bouwt eenmalig een `price_lookup` dict via `resolve_price` per uniek product (3 calls in plaats van 45) en geeft die map mee aan de service. Resterende N: één `select_related`-query per order voor lines+product+vat (15 queries). Een verdere prefetch-laag zou de service-API breder raken zonder substantiele extra winst voor typische klant-volumes (5-20 orders).

Bij grote B2B-klanten (50+ orders per pagina) wordt dit alsnog zwaar. Mocht dat structureel een probleem worden: switch naar lazy AJAX-load per knop-klik (zie plan-Tripwires).

## Toast bij overgeslagen regels

Triggert wanneer `skipped_count > 0` na de reorder-build. Mechaniek:
1. `reorder.js` dispatched `CustomEvent('reorder-skipped', { detail: { count } })` op `window`.
2. De Alpine-root op elke entry-point listent met `@reorder-skipped.window` en roept de page-local `showToast(...)` aan.
3. Navigatie naar `/winkelwagen/` wordt 1.5 seconde vertraagd zodat de toast zichtbaar blijft.

Toast-tekst: `"{count} regel(s) zijn niet meer beschikbaar"`. Per entry-point:
- `templates/webshop/products.html`: hergebruikt `webshop()` component's `showToast(qtyOrMessage, name)`.
- `shop/templates/shop/account/bestellingen.html`: hergebruikt `bestellingen()` component's `showToast(msg)` uit `static/js/account-bestellingen.js`.
- `templates/webshop/confirmation.html`: heeft een eigen kleine inline Alpine `x-data` met `showToast(msg)` plus een `<div class="toast">` widget die de `.toast`/`.toast.show` CSS uit `static/webshop/css/style.css` hergebruikt.

## Wat je hier niet moet doen
- **Geen tenant-scoping in de service**: `build_cart_items_from_order` werkt op een `Order` instance, scoping zit in de caller (bestaande `get_customer_account` + queryset-filter). Anders moet elke caller een tenant doorgeven en lekt object-level testbaarheid weg.
- **Geen wijziging aan `localStorage 'cart'` key, shape, of `cart-updated` event**: de hele webshop hangt aan deze contract-shape (`checkout.js:158, 410, 692, 745`). Wijzig je hier iets, dan moet checkout, sidebar en drawer mee.
- **Geen Form of Serializer toevoegen**: de input is een GET-pageload of click-event, geen userdata. Pad-keuze is "geen", consistent (ADR-0002 regel 1).
- **Geen historische prijs**: cart krijgt altijd de actuele prijs. Klant ziet pas in de checkout-stap dat er iets veranderd is, dat is bewust (geen verrassingen na betaling).
- **Geen MERGE in plaats van REPLACE**: een vorige iteratie in bestellingen deed MERGE; dat is bewust opgeheven omdat de toast in COMMIT_2 ("regels overgeslagen") alleen klopt bij REPLACE-semantiek.
- **Geen nieuwe entry-points**: drie is de scope. Spoor 2 (auto-herhaling) en Spoor 3 (klant wijzigt order) zijn aparte plannen.
- **Geen `|safe` op `reorder_items`**: gebruik `|json_script` met een unieke element-ID per render-context. Inline JSON in HTML-attributen breekt op quotes (dit was de oorspronkelijke bug op confirmation).
- **Geen globale toast.js in webshop introduceren**: de webshop heeft bewust page-local toasts en geen `static/css/main.css`. De `templates/base.html` Alpine-store + `window.showToast` werkt alleen in de backoffice. Reorder gebruikt daarom een custom-event-patroon dat past bij webshop's huidige toast-structuur. Een globale toast-laag zou een aparte refactor zijn met eigen scope.
- **Geen `assertNumQueries(N)` voor query-budget**: gebruik `CaptureQueriesContext` + `assertLessEqual`. `assertNumQueries` test op exact gelijk: bij elke verbetering of regressie faalt het. `assertLessEqual` met buffer is het regressie-vangnet zonder false-positives op verbeteringen.
