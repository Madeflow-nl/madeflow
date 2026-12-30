# Query Baselines

Guardrail tegen stille N+1 regressies in de hot paths van het systeem.
Elke baseline is gepind met `assertNumQueries(N)` in
`tests/test_query_baselines.py`. Verandert de count zonder dat iemand
de test bewust bijwerkt, dan breekt de test.

## Sessiegeneraties, 4 november 2026

De centrale sessiecontrole voegt drie vaste queries toe aan requests van een gewone
medewerker: globale gebruikersgeneratie, staffrelatie en klantrelatie. Aantallen
producten, orders of klanten veranderen deze kosten niet. Een gebonden kassasessie
controleert daarnaast één toestel. Superusers gebruiken alleen de globale grens.

De querydumps op `feature-security-xlsx-sessions` tonen drie vaste extra queries in
de geraakte budgetchecks, behalve de factuurwebhook met een ingelogde testclient: die doet nu ook
de eerder uitgestelde session/User-lookups, samen +5. De gedeelde client in de
webshopbaselines is eveneens ingelogd. Een echte anonieme request zonder sessiecookie
krijgt deze generatiequeries niet. Onderstaande actuele counts volgen de tests;
historische toelichtingen blijven staan als herkomst.

## Wat is een query-budget

Een hot path krijgt een vast aantal queries per request - het
"budget". Refactors die per ongeluk een N+1 introduceren (vaakst
tijdens Form/Service extractie bij Tier 2 werk) stijgen boven dat
budget uit en breken de test direct. Dat dwingt bewuste keuzes: of je
fixt de N+1, of je update de baseline met een uitleg in de commit.

## Bron en werkwijze-regel

Zie `docs/WERKWIJZE.md` Definition of Done: "Bij wijziging van een hot
path (zie `docs/reference/query-baselines.md`): verifieer met
`assertNumQueries(budget)` in een integration test dat geen stille N+1
regressie ontstaat." Tier 2/3 commits die een hot path raken moeten
dus een bijbehorende integration-test meebrengen die de nieuwe count
verifieert (of de baseline update met motivatie).

## De 9 gepinde hot paths

Alle tests gebruiken een gedeelde fixture: 20 producten, 10 orders met
2-3 lines elk, 5 customers, 1 pickup location, 1 shipping-fee product.
Lege state counts verbergen N+1 patronen, daarom wordt realistische
data opgezet in `setUp`.

### 1. Product-list backoffice

- **URL**: `/products/`
- **View**: `products.views.ProductListView`
- **Count**: 21 queries
- **Bevat**: session auth, TenantStaff role check, tenant lookup,
  bakery settings, maintenance state, 1 aggregate met 3 gefilterde
  Counts (active/inactive/archived in één query), categories, pages nav
  lookup, alerts count, orders action-required counts
- **Waarom gepind**: dit is de landingpagina van het product-beheer,
  veel refactors in Tier 2 raken products querysets
- **Geschiedenis**: 23 → 21 (COMMIT_2, 2026-06-12): de 3 losse
  tab-count-queries (`active()/inactive()/archived().count()`) vervangen
  door 1 `aggregate` met gefilterde Counts (zelfde getallen, -2 queries).
  Patroon: `customers/views/api.py`. → 18 (COMMIT_3): de zijbalk-tellers
  (context processor, draait op elke backoffice-pagina) van 5 queries naar 2
  (1 distinct-aggregate + cod-query, daarna 60s-cache); -3 op de koude request.

### 2. Order-list backoffice (API)

- **URL**: `/orders/api/list/`
- **View**: `orders.views.order_list_api.order_list_api`
- **Count**: 18 queries in `tests/test_query_baselines.py` (19 in `orders/tests_order_list_api.py`, andere setup)
- **Bevat**: auth, tenant, filter-info build, counts aggregate, voltooi-herinnering-teller, total
  count, serialized orders met `select_related("customer", "customer__price_category", "pickup_location", "schedule_link__schedule", "split_parent")` + `prefetch_related("lines__product__parent", "split_children", "payments__refunds", heen-zending)`
- **Waarom de API en niet de shell**: `/orders/` rendert alleen een
  wrapper (3 trivial queries), de echte orderlijst wordt client-side
  geladen uit deze API. N+1 risico tijdens Tier 2.8 (orders/models
  split) zit in de serialisatieloop hier, niet in de shell.
- **Waarom 11 goed is**: 11 queries voor 10 orders bewijst dat
  `select_related` + `prefetch_related` werken. Stijgt deze count naar
  20+, dan is het waarschijnlijk een prefetch-break.
- **Geschiedenis**: 9 (oorspronkelijk) → 10 (+ LEFT JOIN
  scheduleorderlink/orderschedule voor herhaling-flag v2.11.0) → 11
  (+ prefetch_related("split_children") voor COMMIT_8c
  split-indicatoren) → 13 (voltooi-herinnering-teller + payments-prefetch)
  → 14 (split_children-prefetch DEEL X/Y) → 15 (heen-zending-prefetch voor de
  verzendstap per rij, verzendflow 7 okt 2026). Filter `per_post` kost +1
  (tellers per stap).

### 3. Order-detail backoffice

- **URL**: `/orders/<id>/`
- **View**: `orders.views.order_detail.order_detail`
- **Count**: SQLite-range {33, 34, 35}, PostgreSQL {33, 34}
- **Bevat**: auth + tenant + order lookup met
  `select_related("customer", "pickup_location", "split_parent")` +
  `prefetch_related("split_children")`, is_seen update, en alles wat
  het template rendert (lines, payments, status_log, invoice,
  branding, settings, addresses)
- **Let op**: de Logs-tab toont sinds 2026-06-06 ook de Wijzigingshistorie
  (`order_audit_logs`, AuditLog) - dat is 1 query erbij (select_related op
  actor_user, cap 50, geen N+1). De budget-tests zijn met +1 opgehoogd.
- **Geschiedenis**: COMMIT_3 (2026-06-12) brengt de zijbalk-tellers (context
  processor) van 5 naar 2 queries (60s-cache), -3 op deze pagina; de gepinde
  test schoof {33,34}→{30,31} (SQLite) / {33}→{30} (PostgreSQL). De doc-count
  hierboven is daarbij herijkt op de gepinde test.
- **Status**: ~30 is onderzoekswaardig maar niet bewezen N+1. Gelogd
  in MadeFlow Tracker als audit-item. Bij optimalisatie: baseline
  naar beneden in dezelfde commit.

### 4. Customer-detail backoffice

- **URL**: `/customers/<id>/`
- **View**: `customers.views.customer_detail`
- **Count**: 32 queries (PostgreSQL en SQLite identiek)
- **Bevat**: auth + tenant + customer lookup + orders voor customer
  met `select_related("pickup_location")` + filter/aggregate + addresses
  + account info + alles wat het template rendert
- **BrandKit pre-warm in setUp**: de baseline is identiek op beide
  backends sinds `setUp()` expliciet `BrandKit.load(self.tenant)`
  aanroept. Zonder die pre-warm deed SQLite 27 queries omdat de eerste
  gemeten request een `BrandKit.get_or_create` INSERT triggerde
  (SAVEPOINT + FK-check + unique-check + INSERT + RELEASE = 6 extra).
  Op productie bestaat de BrandKit altijd, dus prod doet daar alleen
  een SELECT. De pre-warm zorgt dat de testmeting matcht met prod.
- **Geschiedenis**: COMMIT_3 (2026-06-12) brengt de zijbalk-tellers (context
  processor) van 5 naar 2 queries (60s-cache), -3 op deze pagina; de gepinde
  test schoof 32 → 29. De doc-count hierboven is daarbij herijkt op de
  gepinde test (stond verouderd op 21, van vóór de klantprofiel-tabs-herbouw).
- **Status**: 29 is onderzoekswaardig maar niet bewezen N+1. Gelogd
  in MadeFlow Tracker als audit-item. Bij optimalisatie: baseline
  naar beneden in dezelfde commit.

### 5. Webshop product-list

- **URL**: `/assortiment/?browse=1`
- **View**: `shop.views.checkout.products`
- **Count**: 23 queries (gemeten met een ingelogde backoffice-client)
- **Bevat**: tenant, meta-context, shipping product lookup,
  page meta, effective fulfilment mode, price category, upsell
  detection, en alles wat het assortiment-template rendert. Bij een
  ingelogde client draait ook de zijbalk-context-processor mee.
- **Parameter uitleg**: `?browse=1` voorkomt de redirect naar
  `shop-order-landing` als er geen date/browse/reorder/product
  param is
- **Geschiedenis**: COMMIT_3 (2026-06-12) brengt de zijbalk-tellers van 5 naar
  2 queries (60s-cache), -3 op deze pagina; de gepinde test schoof 22 → 19.
  Herroepingsknop (2026-10-08): de footer-link "Bestelling herroepen" kost op een
  koude cache 1 query per tenant (`orders/services/bedenktijd.py:toon_herroepen`,
  daarna een dag gecachet); 19 → 20.
- **Status**: de webshop-list-query zelf is op de grens van verdacht -
  mogelijk 1-query-per-product patroon. Gelogd in MadeFlow Tracker als
  audit-item. Bij optimalisatie: meet eerst opnieuw met 50 en 100
  producten om N+1 te bewijzen, pas dan fixen.

**De deegpot-laag erin** (sep 2026): staat de deegpot-vlag aan, dan kost die laag
een vast aantal queries per POT en niet per product, gepind in
`products/tests/test_services_dough_bulk.py`
(`BulkPoolQueryBudgetTests.test_meer_producten_kosten_niet_meer_queries`, budget 9
bij een koude verdeling). Van 7 naar 9 in sep 2026: de extra-rijen uit de matrix
tellen mee als verbruik (1 query) en ook in de historie van de verdeling (1 query,
achter de dagcache). Twee en vier producten in dezelfde pot kosten hetzelfde; groeit
dit getal met het aantal producten, dan is er een N+1 ingeslopen.

### 6. Webshop checkout

- **URL**: `/bestellen/`
- **View**: `shop.views.checkout.checkout`
- **Count**: SQLite-range {19, 20}, PostgreSQL {18, 19, 20},
  gemeten met een ingelogde backoffice-client
- **Bevat**: tenant, BrandKit, meta-context, anonymous customer
  detection (pre-fill skip), default price category, upsell products,
  fulfilment mode, pages nav, en template-render overhead. Bij een
  ingelogde client draait ook de zijbalk-context-processor mee.
- **Geschiedenis**: COMMIT_3 (2026-06-12) brengt de zijbalk-tellers van 5 naar
  2 queries (60s-cache), -3 op deze pagina; de gepinde range schoof
  {18,19}→{15,16} (SQLite) / {17,18,19}→{14,15,16} (PostgreSQL).
  Herroepingsknop (2026-10-08): +1 voor de footer-link "Bestelling herroepen"
  (koud 1 query per tenant, daarna een dag gecachet); {16,17} / {15,16,17}.

### 7. Webshop product-list API (`/api/products/`)

- **URL**: `/api/products/`
- **View**: `api.views.webshop_catalog.ProductListView`
- **Count**: 21 queries bij 3 producten (`14 + 2N + 1 PCO`; 18 plus drie sessiequeries).
  Optie-prijzen en varianten komen uit de prefetch.
- **Pin-locatie**: bij uitzondering in
  `api/tests/test_webshop_product_list.py`
  (`WebshopOrderingTest.test_query_count_baseline`), niet in
  `tests/test_query_baselines.py` - de vangnet staat bewust naast de
  ordering-test die hem motiveert (COMMIT_2 producten-sorteren).
- **Bevat**: tenant + sessie/account-resolutie, default price
  category, de hoofd-`DISTINCT`-query (met `ORDER BY webshop_order,
  name`), de prefetch van categories/options/variants, en sinds
  COMMIT_4 één tenant-scoped `ProductCategoryOrder`-query voor de
  `category_orders`-materialisatie
- **Status**: per-product N+1 - voor elk product worden price
  category, product price, variants en options opnieuw bevraagd
  (~4 queries/product bovenop ~11 vaste overhead, dus ~`11 + 4N`).
  Dit bestond al vóór COMMIT_2; de toegevoegde `.order_by` voegt geen
  query toe (alleen een `ORDER BY` op de bestaande hoofd-query).
  COMMIT_4 telt er één vaste query bij op (de PCO-materialisatie in
  `get_serializer_context`, onafhankelijk van het productaantal), dus
  de formule wordt `11 + 4N + 1 PCO`. De per-product N+1 zelf is buiten
  scope; bij een latere fix daalt dit getal bewust (de formule blijft
  uitlegbaar).

### 8. Producten manage-API (list)

- **URL**: `/api/products/manage/?tab=active`
- **View**: `api.views.product_mgmt.ProductViewSet` (list-action)
- **Historische count vóór sessiegeneraties**: 17 queries, **vlak** (constant, onafhankelijk van het
  aantal producten)
- **Pin-locatie**: `tests/test_query_baselines.py`
  (`ProductManageListFlatnessTests.test_list_flat_by_product_count`) —
  een flatness-test (20 vs 60 producten gelijk), niet een los gepind
  getal. Robuuster tegen N+1: het getal mag schuiven door
  fixture-wijzigingen, maar 20 en 60 moeten altijd gelijk blijven.
- **Bevat**: auth + tenant + role check, de parents-query met
  `select_related(recipe, parent, vat_category)` +
  `prefetch_related(prices__category, categories, options, period_limits,
  parent__prices, variants__prices__category, variants__vat_category)`, en
  de twee context-queries (`active_categories`, `default_category`)
- **Geschiedenis**: vóór COMMIT_1 ~214 queries bij 100 producten
  (`~2 + N`-patroon). Drie per-product bronnen weggehaald in COMMIT_1:
  (1) `period_limits` was niet geprefetcht (serializer-veld), (2)
  `get_prices` viel per ontbrekende prijs terug op `resolve_price`
  (query), nu prefetch-bewuste opbouw in `pricing/prefetched.py`, (3)
  `get_price_per_kg` deed een `.filter()` via `Product.get_default_price`
  voor elk product met `weight_grams`, nu uit de geprefetchte prijzen.
  `resolve_price` zelf blijft ongewijzigd voor alle andere callers.

### 9. Klanten-lijst-API (pad A)

- **URL**: `/customers/api/list/?sort=name` (lichte sortering)
- **View**: `customers.views.api.customer_list_api`
- **Historische count vóór sessiegeneraties**: 11 queries, **vlak** (constant, onafhankelijk van het
  aantal klanten)
- **Pin-locatie**: `tests/test_query_baselines.py`
  (`CustomerListApiFlatnessTests.test_list_flat_by_customer_count`) — een
  flatness-test (10 vs 100 klanten gelijk), niet een los gepind getal.
- **Bevat**: auth + tenant + role check, header-counts-aggregate +
  archived count (op de lichte queryset), total count, de lichte
  pagina-query, één `page_heavy_values`-query (zware aggregaten voor
  alleen de ≤50 getoonde klant-ids) en de categorie-lijst.
- **Twee paden (COMMIT_4)**: bij een lichte sortering (naam/email/
  created/price_category/has_account/has_override) worden de zware
  aggregaties (`order_count`/`last_order_date`/`total_spent` +
  `with_balance`-subqueries) alleen voor de getoonde pagina berekend →
  vlak. Sorteren op een zware kolom (`order_count`, `last_order_date`,
  `total_spent`, `outstanding_amount`) neemt de volledige route (pad B,
  bewust trager, zeldzame expliciete gebruikersactie) en valt buiten deze
  flatness-pin.
- **Geschiedenis**: vóór COMMIT_4 werden de zware aggregaties voor ALLE
  klanten berekend (gemeten 785 ms bij 10.000 orders); nu alleen voor de
  pagina. `with_balance` zelf ongewijzigd (tweede caller = klant-detail).

### 10. Webshop order-create API (`POST /api/orders/`)

- **URL**: `POST /api/orders/`
- **View**: `api.views.webshop_order.create_order_view` (dunne HTTP-schil;
  de flow zit in `orders/services/webshop_checkout.py::place_webshop_order`)
- **Count**: 38 queries (create-pad van een cod-order)
- **Pin-locatie**: bij uitzondering in
  `api/tests/test_webshop_order_create_basic.py:304` (`assertNumQueries(38)`),
  als characterization-anker voor de gelaagd-refactor
  (PLAN_WEBSHOP_CHECKOUT_GELAAGD), niet in `tests/test_query_baselines.py`.
- **Bevat**: serializer-validatie, prijscategorie-resolutie, klant
  get-or-create, Order + OrderLines + counter, adres-writeback en de
  `pending -> processing`-transitie.
- **Status**: de gelaagd-refactor (view -> service) hield dit getal gelijk;
  het daalde van 39 naar 38 door het samenvouwen van een dubbele
  default-categorie-lookup (COMMIT_4). Het getal is een foto, geen norm.
- **Post zonder klantdag** (docs/features/verzenden-per-post.md): de pin in
  `test_webshop_order_create_basic.py` staat inmiddels op 41 (cod-afhaal). Een
  bezorgorder met dag kost 55, een post-order zonder dag 57 (+1 prijscategorie in
  de serializer, +1 gesloten dagen), vast ongeacht het aantal mandregels. Was
  56/58; -1 sinds `verzendproduct_voor` de btw-categorie meelaadt (COMMIT_11).
  Post-pad 60 sinds COMMIT_13a: +1 orderregels lezen, +1 `shipping_method`
  opslaan, +1 terugval naar het volgende verzendproduct (pakket naar bezorgen). Pins in
  `api/tests/test_webshop_order_create_post.py` (`PostKetenTests`).

### Verkopen per post (geen vaste telling, wel constant)
- `POST /api/verzendquote/`: het aantal queries is gelijk bij 1 en 12 mandregels (`api/tests/test_webshop_verzendquote.py:test_queries_vast_bij_1_en_12_regels`).
- `GET /api/orders/<token>/status/`: een post-order kost twee queries meer dan een gewone order vóór verzending (zending en lopende retouren, `api/tests/test_webshop_status_verzending.py`).
- `bulk_voorraad_delen`: blijft drie queries; de retour-inleg gaat met een `UNION ALL` mee in de inleg-query (`production/tests_services_stock_retour.py:test_query_budget_blijft_drie`).

### Recepten: één rekenweg (`bereken`, ADR-0028)
- `bereken(recept, Standaardbatch())`: 4 (gewoon), 6 (variant), 8 (genest) queries; het rekenblad zelf 7, 9 en 11 (`recipes/tests/test_query_baselines.py:BerekenQueryBaselineTests`). Sinds R5 (op `batch_g`, geen opgeslagen grammen meer ophalen): 2, 4 en 6.
- Werkvelbundel met drie producten (batch, per stuk, variant) in hele batches: 7 queries, gelijk vóór en na COMMIT_R2b.
- Rekenen op een geplande of proefversie zonder te schrijven (COMMIT_R14c, standen in het geheugen in plaats van herstellen en terugdraaien): werkvel met een geplande versie 48 → 22 (`production/tests/test_services_batch_preparation_versies.py`), `gevolgen_van` 65 → 30 (`recipes/tests/test_services_recept_in_gebruik.py`; 32 sinds 9 dec 2026: één query voor de recepten die dit recept gebruiken en één voor een geplande versie die terug naar proef gaat, bakkersproef), `grammen_van_versie` 48 → 17 (`recipes/tests/test_services_recept_versie_grammen.py`). Een deeg dat niet eenduidig is (tot R7c) rekent nog op de oude weg en telt zoals vóór R14c.
- Voorbeeld en rekenblad van een versie zonder te schrijven (COMMIT_R14d): het voorbeeld rekent in het geheugen en het rekenblad van een proef op standen; beide minder query's dan de oude teruggedraaide weg (geborgd met `assertLess` in `recipes/tests/test_services_rekenblad_voorbeeld_geheugen.py` en `recipes/tests/test_services_rekenblad_versie_geheugen.py`). Wat de oude weg nog neemt (nieuw ingrediënt, niet eenduidig, R7c) telt zoals vóór R14d.
- Detail van een versie of proef zonder te schrijven (COMMIT_R14e, `versie_lezen`): proef met kindproef 118 → 51 (`recipes/tests/test_services_versie_lezen.py`, `assertLess`). Een deeg dat niet eenduidig is (tot R7c) leest nog op de oude weg.

### Winkelweergave rijen (alleen bij `Tenant.winkel_weergave = rijen`)
- Baseline 5 en 7 gelden voor de default (raster) en zijn niet veranderd; de rasterwinkel krijgt geen extra query.
- Bij `rijen` doet `/assortiment/` een vast aantal queries meer: populariteit (1, `shop/tests_services_populair.py`), de afhaallocatie (1), het laagste post-tarief bij post zonder dag (enkele, per verzendsoort), en voor een ingelogde klant "eerder besteld" (1, `shop/tests_services_eerder_besteld.py`). Geen van deze groeit met het aantal producten.
- De catalogus-API (`/api/products/`) geeft extra `tip`, `herkomst` en per variant `weight_grams` mee: modelvelden, geen query.
- De 404 bij `rijen`: categorietegels in 2 queries (`shop/tests_services_winkelweergave.py:test_tegels_eigen_winkel_met_foto`).

### Winkelpagina product (`/winkel/<slug>/`)

- View: `shop/views/winkel.py::productpagina`, service `shop/services/productpagina.py`.
- Count: **27** (7 thema-basis, 13 pagina, 2 "Uit hetzelfde schap", 2 verzendbeleid voor de
  markup sinds 3 nov 2026, 1 sterren en 1 verkooppunten sinds 4 nov 2026, 1 deur-check van de
  bestellink sinds 4 nov 2026), vastgepind in `shop/tests_winkelpagina.py::test_querybudget`.
- Rationale: product met leverancier, btw en tenant in één query; prijzen, varianten (met
  btw), categorieen, kenmerken en vragen geprefetcht; daarna zichtbaarheid, standaard-
  prijscategorie, certificaten, feiten, analyses (met waarden) en recepten elk één query;
  verzendproducten met prijzen (`laad_verzendbeleid`) twee.
  Zie `docs/features/winkelpaginas.md`, "Productpagina".

### Winkelpagina recept (`/winkel/<slug>/` van een recept met receptinhoud)

- View: `shop/views/winkel.py::productpagina` (tak `winkel_recept.html`), service
  `shop/services/receptpagina.py`.
- Count: **29**: de productpagina (25) zonder verzendbeleid (2), plus de receptproducten met
  prijzen, varianten, variantprijzen en de standaardcategorie (5), plus de deur-check van de
  bestellink (1). Vastgepind in
  `shop/tests_winkelpagina_recept.py::test_querybudget`.

### Productfeed (`/winkel/feed.xml`)

- Service `shop/services/winkelfeed.py::feed_xml`.
- Count: **13**, gelijk bij meer producten. Vastgepind in
  `shop/tests_services_winkelfeed.py`.

### Winkeloverzicht en categorie (`/winkel/`, `/winkel/<categorie>/`)

- Views: `shop/views/winkel.py::winkel_overzicht` en `winkel_adres`, service
  `shop/services/winkeloverzicht.py`.
- Count: **14** (overzicht) en **15** (categorie, inclusief de telling voor de paginering),
  elk met 7 uit het thema; gelijk bij meer producten. Vastgepind in
  `shop/tests_services_winkeloverzicht.py::test_querybudget`.

## Baseline bewust updaten

Meertaligheid, C21/C21C001: de bestaande ingelogde shopfixture doet één extra lookup
voor de actieve account+customer-taalbinding. Productlijst wordt 24; checkout is op
PostgreSQL gemeten op 21 (range 19/20/21; SQLite-range 20/21). De twee oude budgetten
slagen zonder ProfileLanguageMiddleware in dezelfde opstelling. Alle backofficepins
blijven gelijk dankzij hergebruik van de medewerkerlookup binnen de request.

Als je een legitieme wijziging doet die het budget verandert:

1. Draai `python manage.py test tests.test_query_baselines` - zie
   welke test faalt en wat de nieuwe count is.
2. Update `assertNumQueries(N)` in
   `tests/test_query_baselines.py` naar het nieuwe getal.
3. Commit de test-wijziging samen met de code-wijziging die de
   count veranderde. De git-diff is de audit trail.
4. Als de count stijgt: leg in de commit message uit waarom (nieuwe
   feature, extra data lookup). Als hij daalt: ook uitleggen (N+1
   fix, select_related toegevoegd).

Nooit de baseline updaten als "losstaande cleanup" commit, altijd
in dezelfde commit als de code die de count veranderde. Anders gaat
de audit trail verloren.

## Nieuwe hot path toevoegen

Tier 2/3 commits die een nieuwe view raken die "hot" wordt (vaak
bezocht, veel data, klant-gericht) moeten een nieuwe test toevoegen
aan `tests/test_query_baselines.py`. Het patroon is:

1. Schrijf de test met `assertNumQueries(0)`.
2. Draai hem - faalt met "N queries executed, 0 expected".
3. Zet de count in de test.
4. Voeg de beschrijving toe aan dit doc (URL, view, count, rationale).
5. Commit test + doc + code wijziging samen.

De set van gepinde hot paths groeit zo organisch mee met de code,
niet in één grote meet-sessie.

## Beperkingen

- **Niet alle views gepind**: het systeem heeft ~300 backoffice views
  en tientallen shop views. Pinnen van alles zou weken werk kosten
  en elke feature-PR zou de baseline aanpassen. "Hot path" is bewust
  beperkt tot paden met reele regressie-impact. Settings-pagina's,
  bulk-acties die 1x per maand draaien, en CRUD-forms vallen buiten
  de baseline. Ze worden via code review en dev-observatie bewaakt.
- **Per-test fixture**: counts zijn afhankelijk van de fixture in
  `setUp`. Als je de fixture wijzigt (meer orders, meer producten)
  kunnen counts verschuiven zonder dat er een echte regressie is.
  Wijzig de fixture alleen bewust en herijk baselines in dezelfde
  commit.
- **SQLite vs PostgreSQL**: counts worden gemeten tegen SQLite in
  tests. PostgreSQL productie kan een andere query-plan executen.
  Counts zijn indicatief, niet absoluut - de guardrail is
  "verandert het aantal queries" niet "kloppen de SQL statements
  exact".
