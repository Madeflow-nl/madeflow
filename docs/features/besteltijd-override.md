# Besteltijd-override per dimensie

## Wat het doet
Een bakker kan de besteltijd per niveau laten afwijken van de algemene tenant-instelling. De besteltijd bestaat uit twee delen met verschillende reikwijdte. Het tijdstip (`cutoff_time`, bijv. zakelijk 18:00 vs particulier 06:30) is instelbaar op tenant en klantgroep. Het aantal dagen vooraf (`order_cutoff_days`) is instelbaar op tenant, klantgroep en losse klant, en een product kan dat aantal verlengen via een eigen ondergrens. De klantgroep/klant-as is een cascade die de waarde vervangt; de product-as is een ondergrens die de besteltijd alleen verlengt, nooit verkort.

## Waarom het bestaat
Twee concrete klantvragen. Bakkerij De Molen (vraag 6) wil zakelijke klanten een andere deadline geven dan particulieren: zakelijk tot 18:00 bestellen, particulier tot 06:30. De Akkerkeuken (#13) heeft losse producten met een week voorbereidingstijd terwijl de algemene besteltijd 36 uur is; dat ene product moet eerder dicht zonder dat de hele shop verandert.

## Waar de code leeft
- `core/constants.py` → `MAX_ORDER_CUTOFF_DAYS` (7, cascade-as) en `MAX_PRODUCT_LEAD_DAYS` (30, product-ondergrens). Eén bron; de tenant-cap hergebruikt de eerste.
- Modelvelden (additief, migraties products `0049`, accounts `0012`): `products/models/pricing.py` `PriceCategory.cutoff_time` + `order_cutoff_days`; `accounts/models.py` `CustomerAccount.order_cutoff_days_override`; `products/models/product.py` `Product.min_order_cutoff_days` + `effective_min_order_cutoff_days()` (variant erft van parent).
- `pricing/services.py` → `get_effective_cutoff(tenant, price_category, account) -> CutoffResult`, spiegel van `get_effective_thresholds`. `order_cutoff_days` = account → klantgroep → tenant; `cutoff_time` = klantgroep → tenant (geen account-laag).
- `orders/services/cutoff.py` → `is_cutoff_passed(pickup_date, now, cutoff_time, order_cutoff_days)` + `is_pickup_date_too_early(..., product_min_days)`, beide bovenop de gedeelde `_earliest_pickup_date`. `orders/services/available_dates.py` `is_pickup_date_available(...)`. Pure functies; de caller resolvet de cutoff en geeft 'm door (geen directe `tenant.*`-reads meer).
- Product-floor (keuze B): `is_available_on` blijft puur (kalender-dag). De floor wordt gecombineerd in `api/serializers/webshop_catalog.py::get_is_available` (catalog-display) en `orders/services/order_create.py` (fail-closed order-create), allebei **chirurgisch**: alleen producten met een eigen `min_order_cutoff_days`.
- Read-side klantgroep/klant-aware: `api/views/webshop_dates.py` (`available_dates` + `checkout_config`) en `api/views/webshop_catalog.py` (`get_serializer_context` resolvet de cutoff één keer per request).
- Input: `products/forms.py::PriceCategoryForm` (`cutoff_time` + `order_cutoff_days`); `api/serializers/product_mgmt.py::ProductManagementSerializer.min_order_cutoff_days` (product-edit is DRF, niet de Django-admin-form); `accounts/services/overridable.py` `order_cutoff_days`-`FieldSpec` (klant-override) + `modal_help` per veld.
- UI: `templates/backoffice/products/form/_availability_card.html` + `static/js/products-form/` (effectief-preview; esbuild-bundle, na een module-edit herbouwen). `templates/customers/_partials/_override_edit_modal.html` + `_overrides.html` (modal-uitleg + besteltijd-rij + voetnoot); `customers/services/customer_detail.py` levert `modal_help` + `effective_cutoff_time`.

## Hoe je het test
```
python manage.py test pricing orders products accounts customers api shop --keepdb
```

Test-namen per laag:
- `pricing/tests_effective_cutoff.py::GetEffectiveCutoffTests` — cascade-resolutie (beide dieptes, None-fallback, `assertNumQueries(0)`).
- `orders/tests_cutoff.py` — `IsCutoffPassedTests` + `IsPickupDateTooEarlyTests` (pure functies, incl. cutoff_time-shift en `max()`).
- `orders/tests_order_create_cutoff_floor.py` — order-create weigert een te-vroeg lead-time-product; normaal product onaangeroerd; tenant-isolatie.
- `api/tests/test_webshop_availability_api.py::ProductCutoffFloorApiTests` — catalog te-vroeg/later + geen query-per-product.
- `products/tests/test_cutoff_fields.py` — modelvelden + caps + `effective_min_order_cutoff_days` (variant → parent).
- Input-laag: `products/tests_forms.py::PriceCategoryFormCutoffTests`, `api/tests/test_product_mgmt_serializer.py::ProductManagementSerializerCutoffTests`, `accounts/tests_overridable.py` (order_cutoff_days-FieldSpec + modal_help).
- UI-bedrading: `products/tests_views.py::ProductFormCutoffFieldTest`, `customers/tests_views.py::CustomerDetailOverridesCutoffTests`.

## Wat je hier niet moet doen
- **Niet** `max()` over het hele mandje toepassen. De besteltijd resolveert per regel; de datumkiezer schuift het mandje naar de traagste eis via de bestaande availability-aanpak.
- **Niet** een product de besteltijd laten verkorten. `min_order_cutoff_days` is een ondergrens, geen vervanging; effectief = `max(cascade-dagen, product-ondergrens)`.
- **Niet** de floor universeel toepassen. Hij geldt alleen voor producten met een eigen ondergrens; universeel maken wijzigt order-create-gedrag voor normale producten en breekt directe `create_order`-callers.
- **Niet** een `cutoff_time` op product of per losse klant toevoegen. Tijdstip is instelbaar op tenant + klantgroep; per-klant en per-product blijft alleen `order_cutoff_days`.
- Let op: **order-edit** (`orders/services/order_edit.py`) en de **cutoff-tekst in order-mails** (`notifications/context/_helpers.py`) resolven bewust tenant-only, niet klantgroep/klant-aware. Klantgroep-aware order-edit is een aparte keuze (zou gedrag wijzigen).
- Let op: **recurring-generatie** (`recurring_orders/services/generate.py`) loopt via `create_order` en is dus ook onderworpen aan de product-floor; een te-vroeg lead-time-product wordt overgeslagen (cron logt + gaat door). Of recurring de floor moet bypassen + een melding tonen staat als follow-up in de MadeFlow Tracker.
- Besteltijd verschijnt **niet** op pakbon/factuur/CSV (read-side geverifieerd, COMMIT_7).
