# Kassa: productfilter op geselecteerde klant

## Wat

In de kassa (order-create, `/orders/create/`) toont de productenlijst de
producten die beschikbaar zijn voor de prijscategorie van de geselecteerde
klant, inclusief de bijbehorende prijsafspraken. Zonder geselecteerde klant
blijft de retail-lijst (tenant-default categorie) de standaard.

## Waarom

Regressie na de R5-refactor (mei 2026). De product-picker-API
(`/orders/api/picker-products/`) leidde de prijscategorie uitsluitend af uit
`order_id`. De create-flow (nieuwe bestelling) heeft nog geen order en stuurt
dus geen `order_id` mee, waardoor de kassa altijd terugviel op de
retail-default - ook als er een zakelijke klant was geselecteerd.

Variant A gekozen: de API accepteert een `price_category`-slug los van
`order_id`, zodat de create-flow de klant-categorie direct kan meegeven.
(Variant B "alles tonen ongeacht categorie" en variant C "show_in_pos-vlag"
zijn afgewezen, zie het plan.)

## Waar de code leeft

- **Input**: `orders/serializers_picker.py` - `PickerQuerySerializer` valideert
  het nieuwe `price_category`-veld (alleen vorm: lengte, blank toegestaan).
- **Service (single source)**: `orders/services/picker_query.py` -
  `_resolve_availability_category(tenant, order_id, price_category_slug)`
  bepaalt de categorie met prioriteit **slug > order_id > tenant-default**.
  Tenant-scoped via `PriceCategory.objects.for_tenant(...)`.
- **View**: `orders/views/picker_api.py` - geeft de gevalideerde param door
  aan de service. Geen tenant-resolutie in de view of serializer.
- **Frontend**: `static/js/product-picker.js` - `loadProducts` stuurt
  `price_category` mee als er geen `orderId` is (kassa-create-flow); met
  `orderId` (order-detail modal) blijft het `order_id`-pad ongewijzigd. De
  `init` van het component zet een Alpine `$watch` op `activePriceCategory`
  die de lijst herlaadt zodra een andere klant wordt gekozen of de klant
  wordt gewist. De klant-categorie komt cross-scope binnen via
  `priceCategoryFn: () => activePriceCategory` in
  `templates/orders/order_create.html`, met de getter in
  `static/js/order-create.js` (`customer.price_category_slug`, val terug op
  `retail`).

## Hoe testen

`python manage.py test orders.tests_picker_api`

Kern-asserties (`PickerProductsPriceCategoryTests`):
- `test_price_category_shows_category_only_product` - `?price_category=<groothandel-slug>`
  zonder `order_id` toont een product dat alleen in die categorie beschikbaar is.
- `test_without_param_falls_back_to_retail_default` - zonder param valt het terug
  op retail-default.
- `test_price_category_wins_over_order_id` - slug wint van `order_id`.
- `test_unknown_slug_falls_back_to_default` en
  `test_cross_tenant_slug_does_not_resolve` - fail-safe terugval, geen crash,
  geen cross-tenant lek.
- `test_query_budget_with_price_category` - vergelijkend vangnet: de slug-resolutie
  verhoogt het query-budget niet t.o.v. de no-param default.

Validatie via de view (`PickerProductsValidationTests`):
`test_valid_price_category_slug`, `test_missing_price_category_defaults_to_blank`,
`test_price_category_too_long` (>50 tekens -> 400).

Frontend: render-check in de kassa (zakelijke klant selecteren -> lijst
herlaadt; klant wissen -> retail terug). Browser-regressietest in
`tests-browser/` bewust buiten scope.

## Wat NIET doen

- Prijzen van al toegevoegde winkelwagen-regels niet herberekenen bij
  klant-wissel; die behouden hun opgeslagen prijs (bestaand gedrag).
- `show_in_pos`-filter valt buiten scope (aparte verandering, tegengesteld
  effect).
- Order-detail "+ Product"-modal blijft op het `order_id`-pad, ongewijzigd.
