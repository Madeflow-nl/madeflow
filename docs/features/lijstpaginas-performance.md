# Lijstpagina's performance

## Wat

De drie backoffice-lijstpagina's (klanten, producten, bestellingen) laden snel,
ook bij een tenant met honderden producten of duizenden orders. Concreet: het
aantal database-queries per paginaweergave is vlak (groeit niet mee met het
aantal producten of orders), en die winst wordt vastgepind in het
query-baseline-systeem zodat hij niet stil kan terugzakken.

Dit doc beschrijft de serie COMMIT_1..4 (plan
`docs/plans/PLAN_LIJSTPAGINAS_PERFORMANCE.md`). **COMMIT_1** (producten-API) is
hieronder uitgewerkt; de volgende commits vullen dit doc aan.

## Waarom (meting 2026-06-12, lokale probe)

| Pagina | 5 prod / 10 orders | 100 prod / ~1.000 orders | zelfde / ~10.000 orders |
|---|---|---|---|
| klanten api | 10 queries, 7 ms | 10 queries, 14 ms | 10 queries, **785 ms** |
| producten api | 24 queries, 9 ms | **214 queries**, 58 ms | 214 queries, 57 ms |
| bestellingen api | 12 queries, 6 ms | 12 queries, 10 ms | 12 queries, 14 ms |

De producten-API deed ~2 queries per product (en ~3 voor producten met een
gewicht). Na COMMIT_1 is dat vlak: **17 queries**, onafhankelijk van het aantal
producten.

## Bewijs op echt Korenschoof-datavolume (2026-06-13)

Gemeten read-only op de prod-database (één tenant met enkele honderden klanten en enkele tientallen actieve
producten), best-of-3. De klanten-lijst is de grote winst; producten telt pas
zwaar bij honderden producten per tenant (deze tenant had er enkele tientallen).

| Endpoint | VOOR (oude code op prod) | NA (nieuwe code) |
|---|---|---|
| klanten-lijst (enkele honderden klanten) | 2 queries, **~1606 ms** (zware kern); volledige endpoint ~2298 ms | pad A: 3 queries, **~38 ms** |
| producten manage (21 producten) | **50 queries**, ~66 ms | ~17 queries (vlak) |

Klanten-lijst dus **~35-42x sneller** op echte Korenschoof-data (wall-clock varieert
~1100-1600 ms -> ~30-40 ms): de zware aggregaties
(order_count/total_spent/`with_balance`) draaiden voor alle klanten i.p.v.
alleen de getoonde 50.

**Correctheid bevestigd op prod**: pad A geeft *identieke* data als de oude
volledige route - 0 verschillen over de eerste 50 echte Korenschoof-klanten (zelfde
ids, zelfde order_count/total_spent/outstanding_amount/overdue_invoice_count).
NB: het NA-getal is gemeten met pad A gereconstrueerd tegen de Korenschoof-data (de
nieuwe code stond bij meting nog niet op prod); herhaal na de prod-deploy ter
volledige bevestiging via de echte view.

## COMMIT_1 — Producten manage-API N+1 weg

Drie per-product query-bronnen weggehaald uit
`api/serializers/product_mgmt.py::ProductManagementSerializer`:

1. **period_limits** (serializer-veld) stond niet in de prefetch → toegevoegd
   aan `ProductViewSet.get_queryset` (`api/views/product_mgmt.py`).
2. **Prijsopbouw** (`get_prices`) viel per ontbrekende prijs terug op
   `resolve_price`, die queryt. De opbouw is verhuisd naar de pricing-laag:
   `pricing/prefetched.py::build_price_list` bouwt de prijslijst volledig vanaf
   geprefetchte data (eigen prijzen, parent-prijzen voor varianten, afgeleide
   categorieen in Python). `get_prices` is nu een dunne aanroep daarvan.
3. **get_price_per_kg** deed `Product.get_default_price()` (een `.filter()` die
   de prefetch negeert) voor elk product met `weight_grams`. Leest nu de
   default-prijs uit de geprefetchte `prices` + de context-categorie.

### Waar de code leeft

- `pricing/prefetched.py` — `build_price_list`. Ontbreekt een eigen prijs, dan
  beslist `resolve_price`, die de prefetch-cache leest (geen queries). De
  eigen kopie `_resolve_price_prefetched` is op 21 nov 2026 weg; zie
  "Kassalijst" onderaan.
- `api/views/product_mgmt.py` — prefetch-lijst (`period_limits`,
  `parent__prices`) + de bestaande serializer-context (`active_categories`,
  `default_category`).
- `api/serializers/product_mgmt.py` — `get_prices` / `get_price_per_kg` dunne
  aanroepen.

### Hoe testen

- `pricing/tests_prefetched.py` — gelijkheid per geval (eigen prijs, afgeleide
  categorie, variant-parent-fallback), 0-query-bewijs, en het
  cross-tenant-fail-closed-misbruikscenario.
- `tests/test_query_baselines.py::ProductManageListFlatnessTests` — flatness
  (20 vs 60 producten gelijk). `ProductManagePriceEqualityTests` — prijs-JSON
  van de endpoint identiek aan de `resolve_price`-route.
- Draaien: `python manage.py test tests.test_query_baselines pricing api.tests
  --keepdb -v0` (vanuit deze worktree met
  `~/bakerybackoffice/.venv/bin/python3`).

### Gedrag zonder prefetch (bewuste keuze)

`build_price_list` leest puur `.all()` op de relaties. Wordt de helper losse
(zonder prefetch) aangeroepen, dan levert `.all()` gewoon een query op — correct
resultaat, alleen niet vlak. Nooit een stil verkeerd resultaat, geen exception.
Dit is hetzelfde graceful-degradation-gedrag dat de serializer al had voor
`active_categories`.

## COMMIT_3 — Zijbalk-tellers: 1-2 aggregates + 60s cache

`get_sidebar_counts` (`orders/services/sidebar_service.py`) draait via een
context processor (`core/context_processors.py`) op elke server-gerenderde
backoffice-pagina (ingelogd, geen API/JSON-response). Het deed 5 aparte
count-queries; nu:

- **Order-counts → 1 aggregate**: `orders_open` en `pin_unconfirmed` in één `aggregate` met
  `Count("id", distinct=True, filter=Q(...))`. `distinct=True` is verplicht
  omdat `failed_payments` op de `payments`-relatie filtert (LEFT JOIN die
  orders met meerdere betalingen dupliceert); distinct telt distinct
  order-ids en heft die vermenigvuldiging op voor álle counts.
- **`admin_tasks` (teller bij Facturen) telt Invoice-rijen, geen orders** (15 dec 2026):
  verlopen verstuurde facturen plus niet-verstuurde facturen, gelijk aan de tabs "Verlopen" en
  "Niet verstuurd" van de factuurlijst; creditfacturen tellen niet mee. Eerder telde dit
  bestellingen op rekening via `Order.invoice_status`, die na betaling "" blijft: de teller liep
  alleen op (Korenschoof: 405 terwijl 8 facturen aandacht vroegen). Kost 1 extra query bij een koude
  cache (baselines +1). Ook inbox, de bestellijst-filter "actie nodig" en het uitstaand bedrag
  in de klantenlijst sluiten orders met een betaalde factuur uit (`~Q(invoice__is_paid=True)`).
- **`cod_overdue`** (de voltooi-herinnering) houdt zijn eigen query
  (`count_for_tenant`, datumvenster `Coalesce(pickup,delivery)`).
- **Cache per tenant**: key `sidebar_counts:<tenant_id>`, TTL **60s**,
  **TTL-only zonder save-invalidatie** (besloten door de productowner 2026-06-12). Eén
  zichtbaar gedragspunt: de badges mogen maximaal ~60 seconden achterlopen.
  Doorklikken tussen pagina's kost geen herberekening.

Resultaat: **5 queries → 2 (koud), 0 (warm binnen 60s)**. Per backoffice-pagina
scheelt dat -3 queries op de eerste (koude) request; daarna nul tot de TTL
verloopt. De geraakte query-baselines (product-list, order-detail,
customer-detail, webshop product-list, webshop checkout) zijn met -3
bijgewerkt; de order-list-API (`/orders/api/list/`) verandert niet (JSON-
response, geen context processor).

### Tests
- `orders/tests_sidebar_service.py`: bestaande counts blijven gelijk; nieuw =
  warme cache-hit (0 queries), multi-payment-geen-dubbeltelling (distinct),
  per-tenant cache-isolatie (`TwoTenantTestCase`).

## COMMIT_4 — Klanten-lijst-API: zware aggregaties alleen voor de pagina

De klanten-lijst-API (`customers/views/api.py::customer_list_api`) berekende de
zware aggregaties (`order_count`, `last_order_date`, `total_spent` over de
orders-join + de `with_balance`-subqueries) voor **alle** klanten, ook al toont
de pagina er 50. Bij 10.000 orders kostte dat ~785 ms. Nu een **twee-paden-
aanpak**:

- **Pad A — lichte sortering** (naam, email, company, created_at,
  price_category, has_account, has_override): filter/sorteer/snijd op de lichte
  queryset (`customer_list_light_queryset`, alleen Exists/Subquery-annotaties),
  haal daarna de zware waarden in **één** query op voor alleen de getoonde
  pagina-ids (`page_heavy_values`) en plak ze in Python aan de rijen. Query-
  count vlak (11), onafhankelijk van het klantenaantal.
- **Pad B — zware sortering** (`order_count`, `last_order_date`, `total_spent`,
  `outstanding_amount`): sorteren op zo'n kolom heeft de waarde voor alle rijen
  nodig, dus dit gebruikt de volledige `_customer_base_queryset` (de oude route,
  byte-identiek). Bewust trager; zeldzame, expliciete gebruikersactie.

De header-counts en de paginatie-total draaien altijd op de lichte queryset
(zelfde getallen). De JSON-structuur is identiek (frontend `list-controller.js`
leest 'm); een gelijkheids-test bewijst pad A == pad B per klant, inclusief
creditnota-deduplicatie in het saldo. Een pagina-id zonder zware-waarden-rij
(race: net verwijderd) valt terug op nullen (geen 500).

### Waar de code leeft
- `customers/views/list_aggregates.py` — `customer_list_light_queryset`,
  `page_heavy_values`, `apply_list_filters`, `HEAVY_SORT_KEYS`.
- `customers/views/api.py` — `customer_list_api` (pad-keuze) +
  `_serialize_list_customer`. `_customer_base_queryset` en `with_balance`
  ongewijzigd.

### Hoe testen
- `customers/tests_api.py::CustomerListTwoPathTests` — pad A == pad B (JSON per
  klant), saldo-deduplicatie, lege klant = nullen, alle sort-keys, search op
  beide paden.
- `tests/test_query_baselines.py::CustomerListApiFlatnessTests` — pad A vlak
  (10 vs 100 klanten). Hot path 9 in `query-baselines.md`.

## Niet doen

- **`resolve_price` / `resolve_price_for_account` (`pricing/services.py`) niet
  verwijderen of de lookup-volgorde wijzigen.** Dit blijft de waarheid voor alle
  callers: webshop-catalogus, kassa (`orders/views/pos_api.py`), order-edit
  (`orders/views/order_api.py`, `orders/services/order_edit.py`), picker,
  recurring/reorder, self-service, payments. Sinds 21 nov 2026 leest hij de
  geprefetchte `prices` (en `parent__prices`) als de caller die heeft opgehaald;
  zonder prefetch queryt hij zoals altijd. Geen tweede kopie van de prijsregel
  ernaast bouwen: die liep eerder uit de pas (zie "Kassalijst" hieronder).
- **`Product.get_default_price` niet aanraken** (8+ callers); alleen de
  serializer leest de default-prijs nu uit de prefetch.
- Geen paginering toevoegen aan de producten-API (apart UX-vraagstuk).
- **Geen cache-invalidatie** voor de zijbalk-tellers bij `Order.save` of
  payment-webhooks (expliciet besloten: TTL-only, badges mogen ~60s
  achterlopen). `count_for_tenant`/`pickup_reminder` blijven ongemoeid
  (de operator-digest gebruikt ze ook).

## Kassalijst: prijzen uit de prefetch (21 nov 2026)

De productkiezer van de kassa (`/orders/api/picker-products/`, opgebouwd in
`orders/services/picker_query.py`) prefetcht `prices` en `parent__prices`, maar
`resolve_price` negeerde die en deed per product per prijscategorie een query.
Bij een grote bakkerij waren dat honderden queries en 11 tot 14 seconden laden; op de iPad
gaf de offline service worker na 6 s op en bleef de kassa leeg.

- `pricing/services.py` — `_prijsregel` en `_prijsregel_hoofdproduct` lezen de
  prefetch-cache als die er is, anders de oude query. Zelfde uitkomst, inclusief
  "variant met uitgezette eigen prijs = geen prijs" en tenant-fail-closed.
- Testen: `pricing/tests_resolve_price.py::ResolvePriceVoorgeladenTests`
  (0 queries, zelfde uitkomst) en
  `orders/tests_picker_api.py::PickerProductsQueryBudgetSchaalTests` (vlak bij
  3 en 23 producten).
- `pricing/prefetched.py` had een eigen kopie van de prijsregel
  (`_resolve_price_prefetched`, ook gebruikt door de mand-quote en de
  verzendquote). Die miste "variant met uitgezette eigen prijs = niet te koop"
  en gaf zo'n variant via een afgeleide categorie toch een prijs. Weggehaald;
  alle drie gebruiken nu `resolve_price`. Test:
  `pricing/tests_prefetched.py::test_variant_met_uitgezette_eigen_bronprijs_geen_afgeleide_rij`.
- De terugval naar een afgeleide categorie (`resolve_price` stap 3) logt op
  DEBUG, niet op WARNING. Een afgeleide categorie met een bewust kleiner
  assortiment (De Proef bij Korenschoof) kwam daar voor elk ander product en vulde
  het log bij elke keer laden. De ontbrekende prijzen opslaan is geen
  oplossing: dat maakt die producten bestelbaar voor die klant.
