# Feature: optieprijzen per prijscategorie

Een `ProductOption` (bijv. "Gesneden", "Cadeauverpakking") krijgt een eigen meerprijs PER prijscategorie, net zoals gewone productprijzen al per categorie worden ingevuld. Plus een beschikbaar-toggle per categorie. Een lege categorie valt terug op het bestaande ene `price_adjustment`-bedrag.

> Sinds ADR-0025 hoort elke optie bij een keuzelijst (`ProductOption.lijst`); de eigen opties van een
> product staan in zijn lijst "Opties". De prijs per categorie werkt ongewijzigd. Zie
> [[keuzelijsten]] (`docs/features/keuzelijsten.md`).

## Wat

- Per optie, per prijscategorie: een meerprijs (excl BTW) en een actief/niet-actief-toggle.
- Snijden kan zo gratis zijn voor particulier en EUR 0,40 voor zakelijk, of elk ander patroon dat de bakker wil.
- De excl-prijs is de bron van waarheid; incl wordt afgeleid uit de BTW-categorie van het product, zodat een BTW-wijziging centraal meeschaalt zonder dubbele opslag.

## Waarom

De trigger was "snijkosten alleen voor zakelijk" (snijden gratis voor particulier, betaald voor zakelijk). In plaats van een smalle zakelijk-vlag is dit generiek opgelost: een optieprijs per prijscategorie, in dezelfde flow waarin de bakker nu al gewone prijzen per categorie invult. Er is geen aparte zakelijk-vlag nodig - "zakelijk" loopt al via de prijscategorie.

## Vastgelegde besluiten

- **A2 - toggle per categorie**: een optie kan per prijscategorie aan/uit. Uit = de optie wordt voor die klantgroep niet aangeboden (webshop verbergt 'm, checkout + order weigeren 'm fail-closed).
- **B1 - terugval op het flat-bedrag**: een categorie zonder eigen `ProductOptionPrice`-rij valt terug op `ProductOption.price_adjustment` (het ene oude bedrag). Zo hoeven bestaande producten niet herinvuld te worden. In de backoffice-UI wordt dat standaardbedrag zichtbaar in elke categorie voorgevuld (geen verborgen 0).
- **Excl = bron, incl afgeleid**: incl wordt nooit opgeslagen, altijd berekend uit `product.vat_category` via `price_excl_to_incl`. Een BTW-wijziging schaalt centraal mee; een al geplaatste order houdt zijn bevroren incl-snapshot.
- **Recurring beweegt mee**: herhaalorders her-resolven de optieprijs bij elke generatie (geen bevriezing op sjabloon). De recurring-fix gaf bovendien de klant-prijscategorie door aan `create_order` (was eerder altijd "retail").
- **Kassa-rauwe input via het service-vangnet**: de kassa-parsing (`orders/views/order_create.py::_parse_lines`) is niet omgebouwd; de fail-closed check in `order_create` vangt onbeschikbare opties af.

## Waar de code leeft

- **Model**: `products/models/option.py::ProductOptionPrice` (FK `option`, FK `category`, `price_adjustment` excl 6 decimalen, `is_available`; `unique_together(option, category)`). Spiegelt `ProductPrice`. Additieve migratie `products/migrations/0053_productoptionprice.py`.
- **Resolve-helper (de enige waarheid)**: `pricing/services.py::resolve_option_adjustment(option, price_category)`. Rij + `is_available=True` -> rij-prijs; geen rij -> B1-terugval op `option.price_adjustment`; rij + `is_available=False` -> `None` (optie geldt niet voor die categorie). Itereert over `option.category_prices.all()` (prefetch-vriendelijk), geeft de rauwe excl-Decimal terug (afronding/incl downstream).
- **Order-aanmaak (read-side + fail-closed)**: `orders/services/order_create.py::_resolve_selected_options` resolved per prijscategorie via de helper en weigert (`ValueError`, transactie rolt terug) een optie die voor de klant-categorie uit staat. Recurring loopt hier doorheen via `recurring_orders/services/generate.py` (geeft `customer.effective_price_category_slug` door).
- **Webshop**: `api/serializers/webshop_catalog.py` (`WebshopOptionSerializer.get_price_adjustment` + `ProductSerializer.get_options` filtert onbeschikbare opties, prefetch `options__category_prices` in `api/views/webshop_catalog.py`) en `api/serializers/webshop_order.py` (checkout-buitendeur: `OrderCreateSerializer._validate_option_availability`, categorie server-side afgeleid).
- **Backoffice-API**: `api/serializers/product_option_price.py` (read-matrix + write per categorie) + `api/views/product_options.py::OptionCategoryPriceView` (GET/PUT), route `products/manage/<product_pk>/options/<option_pk>/category-prices/` in `api/urls.py`.
- **Backoffice-UI**: `templates/backoffice/products/form/_opties_card.html` + `static/js/products-form/options.js` (per-categorie tabel: incl/excl-duo die synct + actief-toggle). Onderdeel van het samengevoegde "Prijzen"-blok (product/varianten/opties in één kaart); zie ook `_prijzen_card.html`, `_varianten_card.html`, `_variant_price_editor.html` en `static/js/products-form/{variant-prices,reorder-drag,btw,init,state}.js`. Sleep-herorden hergebruikt `static/js/products-list/pointer-drag.js`.
- **POS/picker**: `orders/services/picker_query.py::_build_options` (resolved voor de klant-categorie uit `_resolve_availability_category`, verbergt onbeschikbare) en `orders/views/pos_api.py::_build_option_adjustments` (per-categorie meerprijs-matrix).

## Hoe testen

`python manage.py test products.tests_option_price pricing.tests_option_adjustment orders.tests_option_category_price recurring_orders.tests_category_pricing api.tests.test_webshop_option_category api.tests.test_option_category_price_api orders.tests_pos_option_category`

- `products/tests_option_price.py` - model: unique_together, default `is_available`, tenant-isolatie.
- `pricing/tests_option_adjustment.py` - helper: per-categorie hit, B1-terugval, A2-None, tenant-isolatie.
- `orders/tests_option_category_price.py` - order_create: zakelijk betaalt, retail gratis, fail-closed reject, account-korting, recurring her-resolved.
- `recurring_orders/tests_category_pricing.py` - herhaalorder gebruikt de klant-prijscategorie.
- `api/tests/test_webshop_option_category.py` - webshop: juist bedrag per categorie, onbeschikbare verborgen, incl-afleiding, checkout-buitendeur (400), `assertNumQueries`-vangnet.
- `api/tests/test_option_category_price_api.py` - backoffice read-matrix + write valid/invalid + tenant-isolatie + auth + dedicated serializer-tests.
- `orders/tests_pos_option_category.py` - picker resolved per categorie + verbergt onbeschikbare; pos_products meerprijs-matrix; N+1-vangnet.

## Niet doen (scope-grenzen)

- Geen afgeleide-categorie-berekening voor opties (`source_category` + `discount_percentage`). Een niet-ingevulde categorie valt simpel terug op B1; afleiden kan later.
- `ProductOption.price_adjustment` niet verwijderen of wijzigen - blijft als B1-terugval en migratie-vangnet.
- Geen bulk-edit van optieprijzen over meerdere producten.
- `discount_includes_options` blijft werken zoals nu (korting bovenop het per-categorie-bedrag).
