# Volgorde per categorie (webshop)

## Wat

Twee onafhankelijke sorteringen voor de webshop:

- **"Alles"** (de pagina met alle producten): volgorde via `Product.webshop_order`
  (een globaal volgnummer per product).
- **Per categorie** (bijv. de pagina "Taarten"): volgorde via het through-model
  `ProductCategoryOrder` — één rij per (product, categorie) met een eigen
  `order`-volgnummer.

Sorteren in de ene tool raakt de andere niet: taart A kan bovenaan staan in
"Alles" terwijl taart B bovenaan staat in "Taarten".

## Waarom

Het oorspronkelijke #18-plan koos bewust één globaal getal per product (Alles en
per-categorie deelden dezelfde volgorde). De bakker wil ze echt onafhankelijk.
`ProductCategoryOrder` ontkoppelt de per-categorie volgorde van Alles, zonder
`webshop_order` te verwijderen (dat blijft de Alles-volgorde aansturen).

## Waar de code leeft

- Model: `products/models/product_category_order.py` (`ProductCategoryOrder`,
  directe `tenant`-FK + `TenantQuerySet.as_manager()` voor `.for_tenant()`).
- Seed-migratie: `products/migrations/0052_product_category_order.py`.
- Per-categorie sort-service: `products/services/product_sort.py`
  (`reorder_products_in_category` schrijft sinds COMMIT_3 naar
  `ProductCategoryOrder` via `update_or_create`, niet meer naar
  `Product.webshop_order`). GET-lijst + POST-endpoint in
  `products/views_sort.py`; de GET sorteert op de PCO-`order` met
  `webshop_order` als fallback voor producten zonder rij.
- Webshop-API: sinds COMMIT_4 geeft `ProductSerializer`
  (`api/serializers/webshop_catalog.py`) per product `category_orders`, plus
  `webshop_order` (nodig zodat de frontend-fallback werkt: een product zonder
  PCO-rij in een categorie valt anders naar de bodem i.p.v. op zijn
  `webshop_order`-plek).
- Webshop-frontend: sinds COMMIT_5 sorteert `static/js/webshop/products-page.js`
  (`filteredProducts`) een categorie-pagina op `category_orders[catId]` met
  `webshop_order` als fallback. **De read-side is hiermee actief**: per-categorie
  sorteren is nu klant-zichtbaar en raakt de Alles-pagina niet.
- "Alles"-sorteertool (sinds COMMIT_6): service `reorder_products_global`
  (`products/services/product_sort.py`) schrijft naar `Product.webshop_order` en
  raakt PCO NIET. Endpoints in `products/views_sort.py`:
  `products_webshop_order_api` (GET, alle webshop-zichtbare top-level producten in
  `webshop_order` - zelfde set als de Alles-pagina) en
  `products_webshop_order_reorder_api` (POST). Routes:
  `products:products-webshop-order` en `...-reorder` onder
  `api/products/webshop-order/`.

## Twee sorteertools in de backoffice (Categorieen-tab)

- **"Sorteer alle producten"** (knop bovenaan de cat-tabel): stuurt wat de klant
  op de **Alles**-pagina ziet (`webshop_order`).
- **"Sorteer"** (knop per categorie-rij, met tooltip "Sorteer voor de pagina
  <cat> in de webshop"): stuurt wat de klant op **die** categorie-pagina ziet
  (`ProductCategoryOrder`).

Beide gebruiken hetzelfde sleep-paneel (`static/js/products-list/product-sort.js`).
De mode-flag is `sortCatId === null` (Alles) versus een categorie-id: dat bepaalt
de paneel-titel, de hint-tekst en de fetch-/POST-URL. Er is geen apart
state-veld en geen tweede paneel-HTML.

## Lazy PCO-aanmaak

Een product zonder `ProductCategoryOrder`-rij voor een categorie valt voor de
volgorde terug op `Product.webshop_order`. De rij wordt pas aangemaakt zodra de
bakker die categorie voor het eerst apart sorteert. Een net aan een categorie
gekoppeld product is daardoor voor de klant zichtbaar niet anders gepositioneerd
tot de bakker sorteert. Er is bewust geen `m2m_changed`-signal die rijen
proactief aanmaakt (lazy is simpeler en de fallback is onzichtbaar).

## Concurrency

De save-tijd race tussen twee tabbladen is in de frontend gedempt met een
`_sortSeq`-teller (een latere save met een ouder volgnummer wordt genegeerd in de
UI). De server is **last-write-wins**: de laatste upsert overschrijft de
`order`-waarden. Dat is acceptabel voor een single-bakker tenant; een
merge-strategie is buiten scope.

## Hoe testen

- Seed + model: `python manage.py test products.tests_datamigration --keepdb`
  (class `SeedProductCategoryOrderTests`).
- De seed-test heeft een `assertNumQueries`-bovenbudget: het querybudget blijft
  constant in het aantal product-categorie-koppelingen (geen N+1). Een refactor
  naar per-rij-INSERT maakt die test rood.

## Niet doen

- `Product.webshop_order` niet wijzigen of verwijderen — het blijft de
  Alles-volgorde.
- `Meta.ordering` op `Product` niet wijzigen.
- Geen per-categorie volgorde op andere read-sides (kassa/POS, pakbon, factuur,
  CSV/PDF). `ProductCategoryOrder` is webshop-only.
- Geen variant-volgorde via PCO — varianten sorteren via `display_order`; PCO
  geldt alleen op top-level producten.

## Kruisverwijzing

De #18-feature-doc (`docs/features/producten_sorteren_webshop.md`) krijgt in
COMMIT_5 een addendum-paragraaf die naar deze feature verwijst.
