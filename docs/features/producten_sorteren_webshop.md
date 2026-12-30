# Producten sorteren binnen categorie (webshop-volgorde)

## Wat het doet
Een bakker bepaalt zelf in welke volgorde klanten de producten binnen een categorie in de webshop zien, in plaats van de vaste alfabetische volgorde. Elk product heeft een globaal volgnummer `webshop_order` (lager = eerder). De bakker zet die volgorde in de backoffice via een per-categorie sleep-paneel; de webshop toont de producten in dat nummer. Het is een backoffice-ingreep met effect alleen in de webshop: de kassa/POS en de backoffice-productlijst blijven hun eigen sortering houden.

## Waarom het bestaat
Tracker #18: bakkers willen presentatie sturen (seizoensproduct of bestseller bovenaan) in plaats van alleen alfabetisch. Gekozen is één globaal volgnummer per product (keuze 2), ingesteld via een per-categorie reorder-scherm (UI-optie A), met een nieuw veld `webshop_order` (keuze 4). Een onafhankelijke volgorde per categorie (through-model, keuze 2B) is bewust niet gedaan: een globaal getal volstaat voor deze bakkers en het through-model is een meerdaags traject.

## Waar de code leeft
- **Model + seed (COMMIT_1, deze commit)**: `products/models/product.py` → `Product.webshop_order` (`PositiveIntegerField`, default 0, `db_index=True`). Migratie `products/migrations/0051_product_webshop_order.py` voegt het veld additief toe en seedt per tenant een oplopend volgnummer voor top-level producten (`parent__isnull=True`) gesorteerd op naam. Varianten blijven 0. De seed is idempotent (deterministisch op `(name, pk)`) en reversible met noop. Omdat op naam-volgorde wordt geseed verandert er niets zichtbaars in de webshop tot een bakker daadwerkelijk sorteert.
- **Webshop read-side (COMMIT_2, gedaan)**: `api/views/webshop_catalog.py::ProductListView.get_queryset` heeft `.order_by("webshop_order", "name")` (na `.distinct()`). Dit is de **enige** read-side die de webshop-volgorde bepaalt (nagetrokken: `/assortiment/` rendert alleen de Alpine-shell, geen server-side productlijst). `Meta.ordering` blijft `["name"]` zodat kassa/POS niet meelift; de kassa-lijst sorteert los op `("sku", "name")` en de picker op `("display_order", "name")`, allebei onaangeroerd. Producten met gelijke `webshop_order` vallen terug op naam.
- **Backoffice backend (COMMIT_3, gedaan)**: input via `products/serializers.py::ProductReorderSerializer` (`ids`-lijst). Service `products/services/product_sort.py::reorder_products_in_category` doet slot-herverdeling (hergebruikt de bezette `webshop_order`-waarden zodat andere categorieen minimaal verschuiven) en is fail-closed op tenant + categorie (ADR-0002 regel 2). Twee endpoints in `products/views.py`: GET `api/categories/<id>/products/` (lijst voor het paneel, plat geserialiseerd met geprefetchte price-map zodat de `ProductListView`-N+1 niet wordt overgenomen) en POST `api/categories/<id>/products/reorder/` (serializer aan de deur, ownership-check, service). Routes in `products/urls.py`. Beide `@login_required` + `@role_required(ROLE_BAKER)`.
- **Backoffice UI (COMMIT_4, gedaan)**: op de Categorieen-tab in `templates/backoffice/products/list.html` een "Sorteer"-knop per categorie-rij die een slide-over (desktop) / bottom-drawer (mobiel) opent. De generieke pointer-events drag-helper `static/js/products-list/pointer-drag.js` (clone + dropline, geen DOM-moves tijdens drag zodat het niet met Alpine x-for botst; volgorde berekend op pointerup via row-midpoints) en de mixin `static/js/products-list/product-sort.js` (GET-lijst, optimistische reorder + autosave via POST `{ids}`, revert-bij-fout met race-guard) doen het werk. CSS in `static/css/backoffice/products-list.css` (`.sort-*`, hergebruik `.is-dragging`/`.is-dragover`). Mixin geregistreerd in `index.js`; bundle `static/js/products-list.bundle.js` herbouwd met esbuild (Safari 14 target). De helper is bewust generiek zodat COMMIT_5 de categorie-drag erop kan ombouwen.

## Hoe je het test
```
python manage.py test products --keepdb
```
- `products/tests_datamigration.py::SeedWebshopOrderTests` — seed geeft distincte, op naam oplopende waarden per tenant; varianten blijven 0; tenant-isolatie (`TwoTenantTestCase`); idempotentie; lege tenant geeft geen fout.
- `api/tests/test_webshop_product_list.py::WebshopOrderingTest` — `/api/products/` volgt `webshop_order` dan `name`; gelijke `webshop_order` valt terug op naam; `.distinct()` + `.order_by` geeft geen dubbele rijen; `Meta.ordering` ongewijzigd voor de default-queryset (kassa/POS); query-baseline gepind (`/api/products/` = 23 queries bij 3 producten). `WebshopOrderingTenantIsolationTest` — volgorde van de ene tenant lekt niet in de lijst van de andere.
- `products/tests_serializers.py::ProductReorderSerializerTests` — valid (lijst ints, string-coercion) + invalid (leeg, ontbrekend, niet-lijst, niet-int).
- `products/tests_services.py::ReorderProductsInCategoryTests` — slot-herverdeling, product in andere categorie schuift niet mee, idempotentie, fail-closed bij vreemde tenant/categorie-ID.
- `products/tests_views.py::CategoryProductsApiTests` — GET zichtbaarheidsfilter (actief/niet-gearchiveerd/top-level), tenant-404, vast querybudget (10, geen N+1). `CategoryProductsReorderApiTests` — POST happy, 400 bij lege/ongeldige/vreemde IDs, anon-redirect.
- UI: render-check via Playwright tegen de dev-server (desktop 1280px slide-over + 375px drawer); drag end-to-end geverifieerd (zichtbare volgorde == POST-body == server-volgorde na reload). De paneel-prijs volgt `PriceCategory.display_incl_vat` (`_panel_price()` in `products/views.py`): incl-BTW als de standaard-prijscategorie op incl staat (zoals de webshop), anders excl; beide op 2 decimalen. `CategoryProductsApiTests.test_price_follows_display_incl_vat` borgt dit.

(COMMIT_5 bouwt de categorie-drag om op de gedeelde pointer-drag helper.)

## Wat je hier niet moet doen
- **Geen per-categorie-onafhankelijke volgorde.** `webshop_order` is één globaal getal per product. Een product in meerdere categorieen schuift webshop-breed mee; dat is een bewust geaccepteerde trade-off (keuze 2A), geminimaliseerd door slot-herverdeling in de service.
- **`Meta.ordering` niet wijzigen.** Blijft `["name"]`; alleen de webshop-queryset sorteert expliciet op `webshop_order`.
- **`display_order` niet hergebruiken of aanraken.** Dat is de variant-volgorde (`product.py:195`), een andere verantwoordelijkheid.
- **Geen bestaande migratie wijzigen.** De seed is een nieuwe additieve migratie.

## Addendum (2026-05-29): per-categorie volgorde losgekoppeld van Alles

Sinds de feature `volgorde_per_categorie` (zie `docs/features/volgorde_per_categorie.md`)
is de per-categorie volgorde **losgekoppeld** van de Alles-volgorde via het
through-model `ProductCategoryOrder` (PCO). Dit vervangt de hierboven beschreven
keuze 2A:

- **Per-categorie sorteren** schrijft sinds COMMIT_3 naar `ProductCategoryOrder`
  (een eigen reeks 0, 1, 2... per categorie) en raakt `Product.webshop_order`
  **niet** meer. De slot-herverdeling in de service is daarmee vervallen.
- **Alles** volgt nog steeds `Product.webshop_order`.
- De webshop-API geeft sinds COMMIT_4 per product `category_orders`; de
  webshop-frontend sorteert sinds COMMIT_5 een categorie-pagina op dat veld met
  `webshop_order` als fallback. Het #18-querybudget van `/api/products/` is
  daarmee 23 -> 24 (`11 + 4N + 1 PCO`).

De "Geen per-categorie-onafhankelijke volgorde" bullet hierboven is dus
**achterhaald** voor de webshop-leeskant; kassa/POS en variant-`display_order`
blijven ongemoeid.
