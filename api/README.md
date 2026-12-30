# api

API-laag voor de webshop (publieke endpoints) en het backoffice product-beheer (authenticated CRUD). Multi-tenant via TenantRoutingMiddleware; queries altijd via `for_tenant()`.

## Twee API-vlakken: shop en backoffice

De module hanteert sinds 2026-05 (Tier 3.2 rebuild) een strikte split tussen publieke shop-endpoints en authenticated backoffice-endpoints:

- **Shop API** (`webshop_*` modules): bezoeker hoeft niet ingelogd te zijn, `permission_classes = [AllowAny]` of `@permission_classes([AllowAny])`. Elke route heeft `@ratelimit` per IP. Multi-tenant via host (TenantRoutingMiddleware), tenant uit `request.tenant`. Voorbeelden: productlijst, beschikbare datums, checkout-config, order-creatie, order-status.
- **Backoffice API** (`product_mgmt`, `product_options`): `permission_classes = [IsAuthenticated, RolePermission]` met `required_role = TenantStaff.ROLE_BAKER`. Voor product- en optie-CRUD inclusief prijsbeheer, archivering, en changelog.

Health, demo en analytics-endpoints staan los van beide vlakken (publiek met eigen ratelimit). Architecture-test in `tests/test_architecture.py` + `tests/test_architecture_function_views.py` borgt dat zowel class-based als function-based DRF views expliciete `permission_classes` hebben.

## Waar de code leeft

**URL-configuratie** (`api/urls.py`): bevat router-registrations + losse `path()` entries. Re-exporteert namen uit `api/views/__init__.py`.

**Views** (`api/views/`): per resource gesplitst.
- `health.py` — uptime check
- `webshop_catalog.py` — `ProductListView`, `CategoryListView`, `PickupLocationListView`
- `webshop_dates.py` — `available_dates`, `checkout_config` + datum-helpers
- `webshop_order.py` — `create_order_view` (centrale checkout POST)
- `webshop_order_helpers.py` — `_CsrfExemptSessionAuth`, `_is_pickup_date_available` (apart om webshop_order onder 400r te houden; mock-pad blijft `api.views.webshop_order.*` via re-import)
- `webshop_status.py` — `order_status_view`, `rate_product_view`, `submit_review_feedback_view`
- `product_mgmt.py` — `ProductViewSet` + `ProductPriceToggleView` + `ProductWebshopToggleView`
- `product_options.py` — `ProductOptionViewSet`
- `demo.py` — `demo_send_email` (alleen op `tenant.is_demo=True`)
- `analytics.py` — `analytics_view_noop` (POST-tracking placeholder)

**Serializers** (`api/serializers/`): per resource gesplitst.
- `webshop_catalog.py` — `ProductCategory`, `PickupLocation`, `Product`, `WebshopVariant`, `WebshopOption`
- `webshop_order.py` — `OrderLineInput`, `OrderCreate`, `OrderLineStatus`, `OrderStatus`
- `product_mgmt.py` — `ProductOption`, `ProductPriceManagement`, `VariantSummary`, `ProductManagement`, `ProductChangeLog`

`__init__.py` re-exporteert alle 14 classes voor externe consumers (`core/tests_tenant_audit.py`, `products/tests/__init__.py`).

**Tests** (`api/tests/`): per cluster gesplitst, 26 files.
- `_base.py` — `OrderCreateEndpointTestBase` + `ProductAPITestBase` + `BASE_URL` helper
- `test_health.py`, `test_analytics.py`
- `test_webshop_*.py` — catalog, product_list, product_detail, product_prices, categories, pickup_locations, dates, checkout_config, checkout_config_fulfilment, order_create_basic/payment/address/availability/options, order_status, availability_api
- `test_product_mgmt_*.py` — crud, pricing, changelog, image, availability, derived_prices, nutrition
- `test_product_options.py`

**Cloudflare Turnstile** (`api/turnstile.py`): bot-verificatie helper voor publieke POST-endpoints.

## Hoe je het test

Snelle smoke:

```
python manage.py test api
```

Specifieke buckets:

```
python manage.py test api.tests.test_webshop_order_create_payment   # mollie + on_account
python manage.py test api.tests.test_product_mgmt_pricing           # prijzen + toggle
python manage.py test api.tests.test_webshop_dates                  # available_dates
```

Bredere check (na wijziging die andere apps raakt):

```
python manage.py test api orders products core tests.test_architecture tests.test_architecture_function_views
```

## Wat je hier niet moet doen

- **Geen `request.data.get()` of `request.POST.get()` in views** — gebruik DRF Serializer per ADR-0002 met `serializer.validated_data["field"]`.
- **Geen `@api_view` zonder expliciete `@permission_classes([...])`** — architecture-test in `tests/test_architecture_function_views.py` blokkeert dit. `[AllowAny]` of `permission_classes([])` tellen beide als expliciet.
- **Geen DRF view-class zonder class-level `permission_classes`** — architecture-test in `tests/test_architecture.py` borgt dit voor alle DRF base-classes (APIView, ViewSet, ModelViewSet, ListAPIView, etc.).
- **Geen publieke endpoint zonder `@ratelimit(key="ip", rate=..., method=..., block=True)`** — security-conventie uit CLAUDE.md.
- **Geen externe mock-paden hardcoderen op interne `_underscore_prefixed` helpers** — als orders-tests een api-helper mocken, overweeg of die helper niet in `orders/services/` thuishoort. Open MadeFlow Tracker entry in plaats van re-export in `__init__.py`.
- **Geen `api/views.py` of `api/serializers.py` als monoliet terug** — file-grootte regel uit CLAUDE.md ("Bestandsomvang") is hard, geborgd door `tests/test_architecture.py` `FileSizeBudgetTests`.
- **Geen rename van publieke serializer-classes of view-symbolen zonder consumer-grep** — `grep -rn "from api.serializers import\|from api.views import" --include="*.py"` om externe imports te vinden.

## Sleutel-documenten elders

- PLAN_REBUILD_UITVOERING Tier 3.2 — rebuild-plan met commit-historie
- [ADR-0001](../docs/adr/0001-werkwijze-eerste-bijstelling.md) — 400-regel-budget-regel die de file-grootte van views/serializers/tests in deze module borgt
- [ADR-0002](../docs/adr/0002-drf-serializer-als-form-equivalent.md) — DRF Serializer voor API, Form voor server-rendered views
- CLAUDE.md sectie "API endpoints: expliciete permissions" — bron voor de no-default-permissions regel die `tests/test_architecture*.py` afdwingt
- [tests/test_architecture.py](../tests/test_architecture.py) + [tests/test_architecture_function_views.py](../tests/test_architecture_function_views.py) — meta-tests die deze conventies handhaven
- docs/plans/baselines/tier-3-2-api-split-pre.md — pre-split test-counts voor regressie-vergelijking
