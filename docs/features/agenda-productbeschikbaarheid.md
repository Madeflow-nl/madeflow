# Agenda volgt productbeschikbaarheid (#19)

## Wat

De webshop-agenda en de mandje-zijbalk houden rekening met de producten in het
mandje. Bij een gemengde kar (producten met verschillende beschikbare weekdagen)
toont de agenda geen groene dag die bij plaatsen alsnog geweigerd zou worden. Een
dag die niet voor de hele kar werkt wordt rood met de reden (welk product, op
welke dagen het wel kan). Werkt geen enkele dag voor de hele kar, dan een banner
plus een geblokkeerde "Afrekenen"-knop. De mandje-zijbalk markeert daarnaast het
botsende product zelf.

## Waarom

Tot nu toe kon een klant een afhaaldag kiezen die er groen uitzag, maar pas bij
afrekenen een harde foutmelding kreeg ("Niet beschikbaar op ..."). Die verrassing
verplaatsen we naar het moment van dag-kiezen en naar de bron (mandje), zodat de
klant meteen ziet wat kan en waarom iets niet kan.

## Waar de code leeft

- **Backend-berekening (single source)**: `orders/services/available_dates.py`,
  functie `product_availability_for_dates`. Gegeven de mandje-producten en de
  kandidaat-datums geeft die per datum terug welke producten die datum blokkeren,
  de gefilterde lijst datums waarop alle producten kunnen, een `cart_conflict`-vlag
  en per product een `conflicts`-vlag (botst met de rest van de kar).
  De service geeft per blokkerend product de **effectieve** weekdagen terug:
  een variant zonder eigen beschikbaarheid erft die van het hoofdproduct
  (`_effective_available_days`), zodat de reden-tekst ook bij varianten klopt.
- **Endpoints**: `api/views/webshop_dates.py` (`available_dates`,
  `checkout_config`) accepteren een serializer-gevalideerde `products`-param
  (`api/serializers/webshop_dates.py`, `ProductsQuerySerializer`) en leveren in
  dezelfde respons `product_blocks` (per geblokkeerde datum, gestructureerd:
  naam + available_days), een `cart_products`-lijst (per-product `conflicts`-vlag)
  en `cart_conflict`. Zonder `products`-param verder de oude respons (backward
  compatible); `checkout_config` geeft sinds de boekmodus altijd ook
  `cart_is_boeking` mee (zonder mandje `false`, zie `docs/features/boeking-product.md`).
  AllowAny + bestaande `@ratelimit` behouden.
- **Frontend** (`static/js/webshop/`):
  - `cart-availability.js` is de spil-module: leest mandje-ids uit localStorage,
    bouwt de `products`-querystring (`appendProducts`), houdt gedeelde state
    (gepubliceerd via `cart-availability-updated`-event), en levert de gedeelde
    dag-formatter `formatDays` ("&" + volle namen, of "en"-conjunctie voor zinnen).
  - `date-picker.js` + `templates/webshop/products/_date_bar.html`: stuurt de
    mandje-producten mee, kleurt niet-passende dagen rood via het bestaande
    `closed`-pad (reden in de tooltip), conflict-banner bij een onmogelijke kar,
    en een zachte uitleg-hint (wit kadertje) bij een nog-mogelijke kar.
  - `checkout.js` + `templates/webshop/checkout/_form.html`: blokkeert "Afrekenen"
    hard bij `cart_conflict` (echt `disabled` + helptext + `aria-describedby`,
    fail-closed guard in `submitOrder`), her-valideert bij elke mandje-wijziging.
  - `templates/webshop/products/_cart_sidebar.html`: markeert alleen botsende
    mandje-items (border + tint + regeltje "Alleen op ..."), plus een
    waarschuwing bovenaan bij een onmogelijke kar.
  - `products-page.js` + `_content_grid.html`: de "Bestelbaar op"-badge gebruikt
    dezelfde gedeelde `formatDays` (dag-stijl gelijkgetrokken).

De service hergebruikt de bestaande bron-van-waarheid en herimplementeert de
regels niet:
- `Product.is_available_on(date)` (`products/models/product.py`),
- `Product.effective_min_order_cutoff_days()` (idem),
- `is_pickup_date_too_early(...)` (`orders/services/cutoff.py`).

Dit spiegelt exact de fail-closed check in `orders/services/order_create.py`
(rond regel 508-523), die de harde vangrail bij order-creatie blijft.

## Hoe testen

`python manage.py test orders.tests_product_date_availability api.tests.test_webshop_dates --keepdb`

- **Service** (`orders/tests_product_date_availability.py`): single product met
  `available_days`, gemengde kar zonder gemeenschappelijke dag (cart_conflict +
  botst-vlag), kar met gemeenschappelijke dag (geen conflict),
  `min_order_cutoff_days` (te-vroege dagen geblokkeerd), product zonder restrictie
  (blokkeert niets), variant die erft van parent (incl. dat het blok de geerfde
  weekdagen draagt), en tenant-isolatie (de service rekent puur op de meegegeven
  objecten).
- **Endpoints** (`api/tests/test_webshop_dates.py`, o.a. `ProductAwareDatesTests`
  en `ProductsQuerySerializerTests`): `?products=` filtert de datums, de respons
  bevat gestructureerde `product_blocks` + `cart_products` + `cart_conflict`,
  backward-compat zonder param, serializer-validatie, tenant-isolatie en een
  `assertNumQueries`-vangnet (geen N+1).
- **Dag-formatter** (`tests-browser/unit/cart-availability.spec.js`, Playwright):
  `formatDays` met 1/2/3 dagen + de "en"-conjunctie-variant.

## Daglabel op de productkaart

- Korte pill (`availDaysLabel` in `static/js/webshop/products-page.js`): afkortingen
  met " + ", behalve bij precies één dag gelijk aan 7. Dan staat er voluit
  "Alleen op zondag" (13 sep 2026; "zo" las niet als beperking). Alleen de
  ingestelde dagen tellen, nooit de productnaam.
- Pill en badge "Bestelbaar op" sluiten elkaar uit (`_content_grid.html`): is het
  product op de gekozen dag niet te bestellen, dan zegt de badge het al en
  verdwijnt de pill.
- Test: `tests-browser/unit/products-avail-label.spec.js`.

## Wat NIET doen

- Geen herimplementatie van de beschikbaarheidsregels; altijd via
  `is_available_on` / `effective_min_order_cutoff_days` / `is_pickup_date_too_early`.
- Geen migratie of nieuw modelveld; alle velden bestaan al.
- `orders/services/order_create.py` blijft ongemoeid; dat is en blijft de
  fail-closed vangrail.
