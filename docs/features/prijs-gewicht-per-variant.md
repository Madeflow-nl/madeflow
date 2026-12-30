# Feature: prijs en gewicht per product-variant

**Status**: afgerond (COMMIT_1 t/m 7, mei 2026). Zie `docs/plans/PLAN_PRIJS_GEWICHT_PER_VARIANT.md` voor de commit-historie en Tripwires.

## Wat

Een variant (Houthakker 400/800/1500 g, halve vs hele taart) kan een eigen
prijs en eigen gewicht hebben.

- **Prijs (optie C, erven/override)**: een variant erft standaard alle prijzen
  van het hoofdproduct. De bakker vult per prijscategorie alleen afwijkingen in
  en kan per categorie wisselen tussen erven en eigen waarde. De variant-prijs
  geldt overal (webshop, backoffice-order, herhaalorders).
- **Gewicht (eigen, geen erven)**: een variant heeft zijn eigen `weight_grams`
  of geen. Leeg = leeg, er is geen terugval naar het hoofdproduct.
- **Volgorde (#8)**: varianten zijn bewerkbaar en herordenbaar na opslaan, via
  het additieve veld `display_order`.

## Waarom

De Akkerkeuken-tickets #9 (prijs per variant), #10 (gewicht per variant) en #8
(varianten niet bewerkbaar/herordenbaar). Zonder dit moet elke gewicht- of
prijsafwijkende variant als los hoofdproduct worden aangemaakt.

## Waar de code leeft

- **Variant = `Product` met self-FK** `parent` (`products/models/product.py`,
  `related_name="variants"`). Geen apart model, geen nieuwe prijskolom.
- **Prijs** in `ProductPrice` per `PriceCategory`. `resolve_price`
  (`pricing/services.py:16`) valt terug van variant op parent. Die terugval is
  **tenant-gescoped** (`product__tenant=product.tenant`, COMMIT_2): een variant
  resolveert nooit naar een parent van een andere tenant (fail-closed).
- **Schrijf-deur prijs**: `products/services/pricing_write.py`
  (`set_product_price`), arch-test afgedwongen (ADR-0006). Na een prijs-write op
  een basis-categorie cascadet de deur zelf naar de afgeleide categorieen voor
  **exact dat product** (`_cascade_derived_prices`, COMMIT_2), zodat een variant
  met eigen basisprijs zijn afgeleide vanaf de variant-basis rekent (niet de
  parent-afgeleide). Werkt voor varianten én hoofdproducten.
- **Terug naar erven (optie C)**: `clear_product_price(product, category)`
  verwijdert de eigen prijs zodat de variant weer op het hoofdproduct terugvalt.
  Basis wissen ruimt de eigen afgeleide familie mee op; een afgeleide wissen
  herberekent vanaf de eigen basis. Aangeroepen via de prijs-PATCH met een entry
  `{"category": id, "inherit": true}` (`_pricing_processor._process_inherit`).
- **Afgeleide prijzen**: `pricing/materialization.py`
  (`materialize_derived_prices`, `reset_derived_prices`) — let op: de default
  queryset filtert `parent__isnull=True` en slaat varianten over; de cascade
  geeft daarom expliciet `products=[variant]` mee.
- **Gewicht** bestaat al als `weight_grams` op Product.
- **Write-laag (DRF)**: een variant wordt geschreven als `Product` via de
  bestaande `ProductViewSet` (`/api/products/manage/{pk}/`).
  `ProductManagementSerializer` (`api/serializers/product_mgmt.py`) schrijft
  `parent`, `variant_name`, `weight_grams`, `display_order`; `validate_parent`
  is de tenant-guard (fail-closed, COMMIT_4). Prijzen lopen via de prijs-payload
  (`_pricing_processor.process_price_payload` -> `set_product_price` -> cascade).
  De read-only `VariantSummarySerializer` staat in
  `api/serializers/variant_mgmt.py` (COMMIT_4 split, ADR-0001).
  N+1-preventie: viewset prefetcht `variants__prices__category` en levert
  `default_category` + `active_categories` via de serializer-context; de
  backoffice product-detail-API is daardoor vlak in variant-aantal.
- **Variant-editor (UI, COMMIT_5)**: `templates/backoffice/products/form/_varianten_card.html`
  (lijst + herorden-pijltjes + gewicht + bewerk) met de partial
  `_variant_price_editor.html` (prijs-per-categorie erven/eigen). JS:
  `static/js/products-form/variants.js` (orchestrator: add/delete/edit/move) +
  `variant-prices.js` (rij-logica, btw-conversie, payload); styling in
  `static/css/backoffice/products-form.css`. "Overnemen van product" stuurt de
  inherit-payload (COMMIT_4b).
- **Reset-keuze C (COMMIT_5)**: checkbox "Ook variant-prijzen meenemen" in
  `templates/settings/_tab_prijscategorieen.html` bij een afgeleide categorie;
  mapt op `PriceCategoryActionForm.include_variants` ->
  `reset_derived_prices(..., include_variants=True)` (COMMIT_3).
- **Volgorde**: `Product.display_order` (PositiveIntegerField, default 0,
  db_index; migratie `products/migrations/0049_product_display_order.py`).
  `Meta.ordering` blijft `["name"]`; de backoffice-editor sorteert varianten
  client-side op `display_order` (COMMIT_5).

## Variant-prijs geldt overal (COMMIT_6 — verify/fix-lijst)

De variant-prijs komt via `resolve_price` (variant -> parent -> afgeleid,
tenant-gescoped). Per call-site, geverifieerd in code:

**Al correct (verify, code ongemoeid):**
- `orders/services/order_create.py` `_get_product_price` -> `resolve_price` (backoffice + webshop order).
- `shop/services/reorder.py` `build_cart_items_from_order` -> `resolve_price` (herhaalorder).
- `payments/services_modification.py` `_calculate_diff` -> `resolve_price` (bijbetaling).
- POS-picker (`orders/views/pos_api.py`, `orders/services/picker_query.py`): `parents_only()`, variant komt hier niet voor.
- `shop/views/recurring.py` `_bulk_resolve_prices`: doet variant->parent fallback mét `is_available` (bulk, N+1-vrij) en valt voor **misses** terug op `resolve_price` (vangt een afgeleide categorie zonder gematerialiseerde prijs; bron-berekening + variant-vanaf-eigen-basis). Geen tweede prijs-pad; de resolve-fallback is begrensd tot het aantal misses (normaal 0).

**Geen fix nodig (queryset eist eigen default-prijs, dus `get_default_price`/directe `pp.price` is daar al correct; ervende varianten verschijnen er niet):**
- `shop/services/homepage_service.py` (featured), `shop/views/homepage.py` (OG-detail), `shop/views/checkout.py` (upsell), `shop/views/errors.py` (404-featured). Allen filteren `prices__category=<default>, is_available=True`.

**Gefixt (queryset eist GEEN eigen prijs -> ervende variant toonde geen prijs):**
- `accounts/services/__init__.py` `_get_featured_products` (reminder-email): `get_default_price` -> `resolve_price(p, default_cat)`.
- `accounts/views/shop_self_service.py` (nieuw + upsell): `get_retail_price` -> `resolve_price(p, default_cat)` (zelfde default-categorie, nu variant-aware).

## Hoe testen

`python manage.py test products pricing api orders --keepdb`. Gerichte tests:
- tenant-isolatie in `resolve_price`:
  `pricing.tests_resolve_price.ResolvePriceVariantTests.test_variant_parent_in_other_tenant_returns_none`.
- cascade vanaf variant-basisprijs:
  `pricing.tests_materialization.VariantCascadeViaWriteTests`.
- round-trip-invariant variant-prijs (ADR-0006):
  `pricing.tests_round_trip_invariant.RoundTripDBInvariantTests.test_db_invariant_variant_own_price_round_trips`.
- variant write-laag (serializer-validatie, dual-payload, parent tenant-guard,
  fail-closed service, inherit-payload): `api.tests.test_variant_mgmt`.
- terug-naar-erven service: `products.tests_pricing_write.ClearProductPriceTests`.
- N+1-vangnet backoffice product-detail-API (vlak in variant-aantal):
  `tests.test_query_baselines.VariantQueryFlatnessTests`.
- variant-prijs in order-create + herhaalorder (verify):
  `pricing.tests_resolve_price.OrderCreatePriceVariantTests`,
  `shop.tests_reorder.BuildCartItemsFromOrderTests.test_variant_*`.
- variant-prijs in reminder-featured (fix): `accounts.tests_variant_prices`.
- herhaalorder afgeleide/variant via resolve-fallback:
  `shop.tests_recurring_derived.RecurringDerivedFallbackTests`.

Bekende beperking: de **webshop** variant-prijs is niet vlak in variant-aantal;
`WebshopVariantSerializer.get_price` roept `resolve_price` aan dat per variant
een `ProductPrice`-query doet. COMMIT_4 haalt de redundante per-variant
categorie-lookup weg (context), maar volledig vlak maken vereist een
prefetch-bewuste prijs-resolutie (losse follow-up, niet hier om geen tweede
prijs-pad te introduceren).

## Bekende valkuilen (zie Tripwires in het plan)

1. **Variant is geen apart model.** Een variant is een `Product` met self-FK
   `parent`; prijs zit in `ProductPrice`, gewicht in `weight_grams`. Verzin geen
   `ProductVariant`-model en geen nieuwe prijskolom.
2. **`materialize_derived_prices`/`reset_derived_prices` slaan varianten over.**
   Hun default-queryset filtert `parent__isnull=True`. Wie een variant wil
   meenemen geeft expliciet `products=[variant]` (cascade) of
   `include_variants=True` (reset) mee.
3. **`resolve_price`-parent-fallback moet tenant-gescoped blijven.** De fallback
   filtert `product__tenant=product.tenant` (COMMIT_2); ook `validate_parent`
   in de serializer checkt de tenant. Anders lekt een corrupte cross-tenant
   `parent_id` een prijs van een andere bakkerij.

## Wat NIET doen

- Geen nieuw `ProductVariant`-model en geen nieuwe prijskolom — variant is een
  `Product`, prijs hergebruikt `ProductPrice`.
- Geen gewicht-erven naar het hoofdproduct (geen `resolve_weight`-helper).
- Productie-overzicht, proceskaart, baklijst en recepturen-exports niet
  aanraken: variant is al een product, groepering werkt op basisdeeg en
  productie gebruikt het eigen gewicht.
