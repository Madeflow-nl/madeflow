# Positie van de "Alles"-tab (webshop)

## Wat

De bakker bepaalt in de backoffice waar de **"Alles"-tab** tussen de
categorie-tabs in de webshop staat. In de categorie-tabel (Producten >
Categorieën) verschijnt een rustige rij "Alle producten" bovenin die zich als de
andere rijen gedraagt: sleepbaar (bepaalt de Alles-positie) en met een eigen
Sorteer-knop (opent het bestaande globale product-sorteerpaneel). De losse knop
"Sorteer alle producten" + helptekst-balk verdwijnen.

In de webshop verschijnt de "Alles"-tab daarna op de door de bakker gekozen plek
tussen de categorie-tabbladen in plaats van altijd vooraan.

## Waarom

Vervolg op "volgorde per categorie": de bakker beheert volgorde van categorieën
al in één tabel, maar de Alles-tab stond hardcoded vooraan en de Alles-sortering
zat in een losse knop erboven. Dit brengt beide samen in één consistente lijst en
geeft controle over de tab-positie van Alles.

## Waar de code (komt te) leeft

- **Datamodel (COMMIT_1, deze commit)**: `Tenant.webshop_alles_order`
  (`core/models/tenant.py`), een `PositiveIntegerField` met default 0. Ligt op
  dezelfde volgorde-schaal als `ProductCategory.display_order` zodat de webshop ze
  samen kan sorteren. Migratie `core/migrations/0052_tenant_webshop_alles_order.py`
  (additief, geen data-migratie: default 0 = Alles eerst = huidig gedrag).
- **Backoffice-endpoint (COMMIT_2)**: de categorie-reorder verhuist naar
  `products/views_sort.py` en gaat over op het DRF-serializer-patroon; de payload
  accepteert een "all"-token op een positie en schrijft die naar
  `webshop_alles_order`. `category_list_api` geeft de huidige Alles-positie terug.
- **Backoffice-frontend (COMMIT_3)**: de "Alle producten"-rij in
  `templates/backoffice/products/list.html` + drag in
  `static/js/products-list/categories.js` + stijl in
  `static/css/backoffice/products-list.css`.
- **Webshop (COMMIT_4)**: `ProductCategorySerializer`
  (`api/serializers/webshop_catalog.py`) exposeert `display_order`;
  `CategoryListView` geeft een envelope `{"categories": [...], "alles_order": N}`
  (positie uit de in-memory `request.tenant`, geen extra query/`annotate`).
  `templates/webshop/products/_content_grid.html` rendert de tabs via
  `tabItems()` in `static/js/webshop/products-page.js`: categorieën + de
  Alles-pseudo-tab gesorteerd op `display_order`, Alles-eerst bij gelijke waarde.
  De tweede consumer van `/api/categories/`
  (`static/js/webshop/_add_product_mixin.js`) leest de envelope tolerant.
  `products-page.js` wordt direct geladen (geen esbuild-bundle).

## Hoe testen

- Model: `python manage.py test core.tests_tenant_webshop_alles_order --keepdb` —
  default 0 + roundtrip.
- Backoffice-reorder + envelope: `python manage.py test
  products.tests.test_category_api products.tests_serializers --keepdb` —
  serializer valid/invalid, all-token roundtrip, geen-token-geen-reset,
  tenant-isolatie, service fail-closed, query-budget N-onafhankelijk.
- Webshop: `python manage.py test api.tests.test_webshop_categories --keepdb` —
  envelope-shape, `display_order` aanwezig, `alles_order` correct + default-0
  backward-compat, `assertNumQueries`-vangnet (N-onafhankelijk), render-guard op
  `_content_grid.html`.

## Niet doen

- Geen herimplementatie van de categorie-drag: de bestaande
  `pointer-drag.js`/`categories.js`-machinerie wordt hergebruikt, niet herschreven.
- Het globale product-sorteren zelf (`reorder_products_global` + paneel) blijft
  ongemoeid; de Alles-rij hangt er alleen de bestaande knop aan.
- Migratie is additief: geen bestaande kolommen of migraties wijzigen.
- "Alles" wordt alleen verplaatst, niet verborgen of uitgeschakeld (aparte wens).
