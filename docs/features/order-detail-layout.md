# Order-detail page layout

Twee-kolom layout-shell voor order-detail met sticky right-sidebar op desktop, gestapeld op mobiel.

## Wie en wanneer

- **URL**: `/orders/<order_id>/` (backoffice).
- **Permissie**: read voor `staff_level >= 20`, edit voor `staff_level >= 40`.
- **Mobile-keuze**: mobile-first per `docs/reference/DESIGN_SYSTEM.md` sectie 1 Backoffice flow-classificatie ("check snel even"-flows zoals order-detail-view zijn mobile-first). Desktop is de bonus.

## Layout-structuur

```
[breadcrumbs]
[page-title + status-pill]
[subtitle: klantnaam]

[order-detail-layout grid: 1fr 340px]
  [main-col]                        [side-col, sticky]
  - _split_banners.html             - _action_bar.html (status + acties)
  - _split_success_card.html        - _customer_card.html
  - _order_info_card.html           - _pickup_card.html
  - _order_lines.html               - _price_breakdown.html
  - _order_remarks.html (NIEUW)     - _payment_block.html
  - _split_logs.html
```

Op viewport <= 980px stapelt side-col onder main-col (geen sticky meer).

## CSS

- Nieuwe file: `static/css/backoffice/_order_detail_layout.css` (modulair, geladen via `<link>` in `templates/base.html`).
- Bestaande legacy `static/css/backoffice/order-detail.css` (1559 regels) wordt **niet aangeraakt** (ADR-0001).
- Bestaande `static/css/components/_action_bar.css` blijft staan voor de actie-knoppen styling.

## Includes (verplaatsing in R1)

| Bestand | Voor (R0) | Na (R1) |
|---|---|---|
| `_action_bar.html` | bovenaan root | side-col, bovenaan |
| `_customer_card.html` | top-grid 2-kol | side-col |
| `_pickup_card.html` | top-grid 2-kol | side-col |
| `_payment_block.html` | full-width main | side-col, onder prijsopbouw |
| `_price_breakdown.html` | full-width main | side-col, boven betaling |
| `_split_banners.html` | bovenaan root | main-col, eerst |
| `_split_success_card.html` | bovenaan root | main-col, na split-banners |
| `_order_info_card.html` | full-width main | main-col (zonder Opmerkingen) |
| `_order_remarks.html` | nieuw, geextraheerd | main-col, na bestelregels |
| `_order_lines.html` | full-width main | main-col, na info-card |
| `_split_logs.html` | onderaan main | main-col, onderaan |

Modals (`_modal_split_order.html`, `_modal_product_selection.html`, `_modal_cancel_order.html`, `_modal_log_details.html`) blijven als zustertags van de layout-grid binnen `order-detail-root`.

## Opmerkingen-extractie

In `_order_info_card.html` zat een Opmerkingen-blok (regels 196-228) met Alpine bindings voor `remarks`, `remarksSyncError`, `savingRemarks`, `saveRemarks()`. Dit blok is geextraheerd naar `_order_remarks.html` zodat het apart in main-col gerendered kan worden. Alpine-bindings blijven werken via de `order-detail-root` x-data.

De fallback voor lezers (staff_level < 20) blijft in `_order_info_card.html` (alleen-lezen weergave van klant-opmerking).

## Hoe testen

Tests in `orders/tests_order_detail_action_bar.py` (uitgebreid):

- `test_layout_has_main_and_side_columns`: assert `order-detail-main-col` en `order-detail-side-col` class-namen in HTML.
- `test_split_banners_in_main_col`: assert `_split_banners.html` markup bovenaan main-col.
- `test_customer_card_in_side_col`: assert klantkaart-markup in side-col.
- `test_pickup_card_in_side_col`: assert afhaalkaart-markup in side-col.
- `test_payment_block_in_side_col`: assert betaling-markup in side-col.
- `test_price_breakdown_in_side_col`: assert prijsopbouw-markup in side-col.
- `test_action_bar_in_side_col`: assert action-bar in side-col bovenaan.
- `test_opmerkingen_extracted_to_remarks_include`: assert `_order_remarks.html` rendert in main-col en niet meer in info-card.
- `test_split_modal_render_unchanged`: split-modal werkt nog via openSplitModal-button.

Bestaande tests blijven groen.

## Niet doen

- Geen content-merge van `_price_breakdown.html` en `_payment_block.html` in deze commit (keuze "A" uit `r1-payment-option-a-vs-b.html` mockup). Eventueel later in een aparte cleanup-commit.
- Geen status-banner verwijderen uit `_action_bar.html` (dat is COMMIT_R2).
- Geen wijzigingen aan Alpine `orderDetail` x-data shape.
- Geen wijziging aan `static/css/backoffice/order-detail.css` legacy.
- Geen JS-wijziging.

## Status-track (R2)

Verticale tijdlijn bovenaan de sidebar, vier stages: Wacht op betaling → In behandeling → Klaar voor afhaal/verzending → Voltooid. Klikken op een upcoming stap submit een form naar `orders:update_status` voor directe transitie.

### Snapshot vs live state

Twee bronnen worden gemerged in `orders/services/status_track.py::build_status_track`:

| Veld | Bron | Wanneer |
|---|---|---|
| `step.state` (done/current/upcoming/disabled) | `order.status` (live) | Bepaalt huidige stap |
| `step.timestamp` | `order.status_logs[*].created_at` | Geprefetched via view |
| `step.transition_action_url` | `reverse('orders:update_status')` | Alleen op upcoming-stappen |
| `step.is_terminal_red` | rode slotstap uit de statusgeschiedenis | Alleen op de slotstap bij cancelled/refunded/failed |
| `step.reason` | `reason` van de log-regel naar de slotstatus | Grijze regel onder de rode slotstap |

Live state komt altijd uit `order.status`. Historische timestamps uit OrderStatusLog. Bij rollback of replay blijven timestamps consistent met de log; live state altijd actueel.

### Cancelled/refunded/failed visualisatie

Bij cancelled, refunded en failed toont de track alleen de stages die de order volgens `OrderStatusLog` echt bereikt heeft, gevolgd door een rode slotstap ("Geannuleerd", "Betaling mislukt" of "Terugbetaald") met tijdstip en reden uit de log. Zonder enige log valt hij terug op wat de status zeker impliceert: refunded toont de hele route groen, cancelled en failed alleen "Wacht op betaling". Daarvoor kleurde een nooit betaalde, automatisch geannuleerde order ten onrechte "In behandeling" groen (KRS-2026-2351, v2.126.0).

De card-wrapper krijgt `.is-terminal-red` class: lichte rode achtergrond (`rgba(193,122,107,0.04)`) en lichte border-tint (`rgba(193,122,107,0.30)`). Subtiel, niet vol-rood, om visueel verschil te houden met de vol-rode mail-failed-iconen die in R4 in `_mail_log.html` komen. CSS-comment in `_order_detail_layout.css` documenteert dit verschil.

### Progressive enhancement

De form-submit gebruikt `@submit="submittingStep = ..."` zonder `.prevent`. Met JS toont de geklikte stap "Status doorzetten…" tijdens de POST. Zonder JS submit de form gewoon door en page-reload doet de feedback. Geen functionele regressie zonder JS.

### Eind-staat (completed) toont als done

Bij `order.status == completed` (laatste happy-path stage) markeert `_compute_state` die stap als `"done"` ipv `"current"`. Visueel betekent dat een groene dot ipv een accent-gele dot met halo. De track is volbracht; er is geen "huidige actie" meer. Alle 4 stages zijn dan groen.

## Product-picker API (R5a)

Gedeelde API endpoint die rijke product-shape met paginering levert. Server-laag voor de toekomstige UI-extractie in R5b/c. Vooralsnog NIET gebruikt door bestaande callers (order-create blijft `/orders/api/pos-products/` aanroepen, order-detail "+ Product"-modal blijft `/orders/api/products/` aanroepen).

### Endpoint

`GET /orders/api/picker-products/` (`orders/views/picker_api.py::PickerProductsView`)

Query-params (alle optioneel, gevalideerd via `PickerQuerySerializer`):

| Param | Type | Default | Validatie |
|---|---|---|---|
| `search` | string | `""` | max 200 chars; matcht op `name` OR `sku` case-insensitive |
| `page` | int | 1 | min 1 |
| `page_size` | int | 50 | min 1, max 100 |
| `order_id` | int | null | als gezet en bestaand: klant's prijscategorie wordt als availability-filter gebruikt |

### Permissie

`TenantStaff.ROLE_EMPLOYEE` (level 20) of hoger via custom check in de view. Geen DRF global default permission - die zou de publieke webshop-API breken (CLAUDE.md deploy-regel #2).

### Response-shape

```json
{
  "products": [
    {
      "id": 1,
      "name": "Croissant",
      "sku": "CR1",
      "image_url": "/media/.../croissant.webp",
      "categories": ["brood"],
      "prices": {
        "retail": {"excl": "2.00", "incl": "2.18"},
        "b2b":    {"excl": "1.80", "incl": "1.96"}
      },
      "variants": [
        {"id": 12, "name": "Klein", "prices": {...}}
      ],
      "options": [
        {"id": 5, "name": "Met kaas", "price_adjustment": "0.50", "price_adjustment_incl": "0.55"}
      ],
      "available_from": null,
      "available_until": null,
      "available_days": null
    }
  ],
  "page": 1,
  "page_size": 50,
  "total": 87,
  "total_pages": 2,
  "has_more": true
}
```

### Filtering

`orders/services/picker_query.py::get_picker_products_page`:

- Tenant-scoped via `Product.objects.for_tenant(request.tenant)`.
- `active()` + `parents_only()` (geen losse variants als top-level rows).
- `is_shipping_fee=False` (verzendkosten-product uitgesloten).
- Bij `order_id`: filter op `prices__category=customer.price_category, prices__is_available=True`.
- Bij geen `order_id`: tenant-default `PriceCategory`.
- Search: `Q(name__icontains) | Q(sku__icontains)`.
- Order: `name` asc.
- Prefetch: variants, options, prices, categories, vat_category (geen N+1).

### Tests

`orders/tests_picker_api.py` (13 tests):

- Shape: `test_returns_rich_shape`, `test_default_page_size_50`.
- Paginering: `test_paginates`, `test_paginates_last_page_has_more_false`.
- Search: `test_search_by_name`, `test_search_by_sku`.
- Filter: `test_excludes_archived`, `test_excludes_inactive`.
- Auth: `test_requires_login`, `test_requires_employee_level`.
- Validatie: `test_invalid_page_negative`, `test_invalid_page_size_too_large`.
- Order-context: `test_order_id_uses_customer_price_category`.

### Bestaande endpoints (nog niet vervangen)

- `/orders/api/pos-products/` (`pos_api.py::pos_products`) - rijk, geen paginering, ROLE_CASHIER. Wordt nog gebruikt door order-create. Vervanging gepland in R5c-extractie.
- `/orders/api/products/` (`order_api.py::api_products`) - smal, paginated 20/page, ROLE_EMPLOYEE. Wordt nog gebruikt door order-detail "+ Product"-modal. Vervanging gepland in R5b.

### Niet doen

- Geen wijziging aan `pos_products` of `api_products` endpoints in R5a (komt in R5b/c).
- Geen webshop-context (`display_incl_vat` flag, `parent_vat_category`) - dit is een backoffice-API.
- Geen "categorieën"-endpoint apart - dat blijft de bestaande `/orders/api/pos-categories/` voor R5c-overweging.

## Product-picker include + order-detail modal (R5b)

Gedeelde Alpine-component voor het product-kies-UI. In R5b alleen door de order-detail "+ Product"-modal gebruikt; order-create blijft op zijn inline POS-blok tot R5c. Component is volledig modal-agnostisch — werkt overal waar een wrapper met `x-data="productPicker(...)"` wordt geplaatst.

### Bestanden

- `templates/orders/_product_picker.html` (gedeelde include, ~170 r.)
- `static/js/product-picker.js` (Alpine factory `window.productPicker(options)`)
- `templates/orders/detail/_modal_product_selection.html` (vereenvoudigde modal-wrapper die de include mount)

### Mount-patroon

```html
<div x-data="productPicker({ orderId: 42, priceCategory: 'retail' })"
     @product-picker:add="addLine($event.detail)">
  {% include "orders/_product_picker.html" %}
</div>
```

De wrapper-ouder ontvangt het `product-picker:add` event en doet de daadwerkelijke server-call (in `orderDetail.addLine` voor de modal).

### Event-payload

```js
{
  productId: 42,
  qty: 3,
  variantId: 12,   // null als product geen varianten heeft
  optionIds: [5, 7] // lege array als geen opties geselecteerd
}
```

In R5b worden `variantId` en `optionIds` door `/orders/<id>/lines/add/` nog niet verwerkt — dat blijft een R5c/later uitbreiding zodra de API ze accepteert.

### Modal-flow

- Modal blijft open na elke toevoeging (geen auto-sluit). Toast bevestigt "Product toegevoegd".
- Per-product expand+add (zelfde stijl als POS): klik tegel zonder varianten → direct toevoegen; klik tegel met varianten → expand-panel, kies, klik Toevoegen.
- Search met `input.debounce.300ms` herlaadt via `/orders/api/picker-products/?search=...&order_id=...`.
- Categorie-tabs (Alles + per actieve categorie) filteren client-side via `activeCategory`. Categorieën geladen uit `/orders/api/picker-categories/` in `loadCategories()`. Verschil met pos-categories: deze endpoint filtert NIET op `show_in_pos` — de modal is geen kassa-context maar een algemene backoffice product-selectie. Bedrijven die alleen webshop-categorieën hebben (kassa-toggle uit) zien dus toch hun categorieën.

### Factory-state

| Veld | Doel |
|---|---|
| `apiUrl`, `orderId`, `activePriceCategory` | config van caller |
| `products`, `productPage`, `productTotalPages`, `productHasMore`, `productLoading` | server-respons |
| `productSearch` | x-model op zoekinput |
| `expandedProduct`, `selectedVariant`, `selectedOptions`, `qty` | per-product expand-state |
| `useTileView` (getter) | tegels bij ≤20 producten zonder search, anders lijst |

### Tests

`orders/tests_picker_modal.py` (8 tests):

- Render: factory gemount, order-id en price-category doorgegeven, listener op event, script geladen, tegel/lijst markup aanwezig.
- Cleanup: oude `order-detail-product-table` en `product-quantity-input` weg.
- Permissie: modal verborgen voor EMPLOYEE-niveau.

### Order-detail JS cleanup

`static/js/order-detail.js` heeft alle picker-state (productSearch, productPage, productLoading, productQuantities, productsToAdd, etc.) en bijbehorende methodes (getProductQty, setProductQty, confirmAddProduct, loadProducts) verloren. Behouden: `productModalOpen`, `openProductModal`, `closeProductModal`, `addingProduct`. Nieuw: `addLine(detail)` ontvangt het event en doet `/orders/<id>/lines/add/` POST.

### Bestaande endpoint nog actief

`/orders/api/products/` (smal, paginated) wordt door order-detail NIET meer aangeroepen na R5b. De endpoint zelf blijft staan tot een aparte cleanup-commit (geen breaking change voor eventuele andere consumers).

## Order-create migratie naar gedeelde picker (R5c)

`templates/orders/order_create.html` gebruikt nu ook de gedeelde `_product_picker.html` include. De inline POS-block (~200 regels) is verwijderd; `static/js/order-create.js` is sterk ingekort.

### Reactieve price-category via `priceCategoryFn`

Order-create's `activePriceCategory` is een computed property die wisselt op customer-selectie. De factory accepteert nu `priceCategoryFn: () => ...`:

```html
<section class="pos-picker"
         x-data="productPicker({ priceCategoryFn: () => activePriceCategory, pageSize: 500 })"
         @product-picker:add="addToCart($event.detail)">
  {% include "orders/_product_picker.html" %}
</section>
```

De `activePriceCategory` getter in productPicker roept `_priceCategoryFn()` aan bij elke render, dus prijzen in de tegels updaten direct bij klant-wissel. Backward compatible: caller mag nog steeds een statische `priceCategory: 'retail'` string doorgeven (order-detail modal).

### Verrijkte event-payload `product-picker:add`

`_dispatchAdd` in product-picker.js stuurt nu een verrijkte payload zodat callers zonder eigen products-state direct de orderLine kunnen bouwen:

```js
{
  productId, qty,
  variantId, optionIds,
  product,    // full product object
  variant,    // resolved variant object (of null)
  options,    // array van resolved option objects
  unitPrice   // berekend incl BTW + option-adjustments
}
```

Order-create's `addToCart(detail)` gebruikt deze velden om name/price/optionNames te zetten zonder lookup. Order-detail's `addLine(detail)` blijft alleen `productId` + `qty` gebruiken (de bestaande `/lines/add/` API berekent prijzen zelf).

### Cleanup in order-create.js

Verwijderd: `products`, `categories`, `query`, `activeCategory`, `expandedProduct`, `selectedVariant`, `selectedOptions`, `qty`, `loading`, `useTileView`, `filteredProducts (getter)`, `loadProducts`, `selectCategory`, `tileClick`, `toggleExpand`, `toggleOption`, `quickAdd`, `addFromExpanded`, `_isProductAvailable`, `_getProductPrice`, `_getVariantPrice`, `_findProduct`, `_recalculatePrices`, en de standalone `fuzzyMatch` helper. Allemaal verhuisd of vervangen door productPicker.

Behouden: `orderLines`, customer/pickup/payment-state, `activePriceCategory` getter, `_findMatchingLineIndex` (duplicate-check in addToCart), `updateOrderLinesJson` (hidden form sync), `formatPrice` (gebruikt door order-summary in de template).

### Functionele wijziging: geen automatische prijs-herberekening bij klant-wissel

Voorheen: `_recalculatePrices` herberekende ALLE bestaande orderLines bij customer-wissel. Dit is verwijderd in R5c.

Nieuwe gedrag: bestaande orderLines behouden hun stored `unitPrice`. Nieuwe adds via de picker krijgen wel de juiste customer-price via `priceCategoryFn`. Use case waar dit relevant is: medewerker voegt 5 producten toe als 'retail', wijzigt customer naar b2b. Die 5 lines blijven retail-prijs; pas de 6e add krijgt b2b. Workaround: regels verwijderen en opnieuw toevoegen na klant-keuze.

Toekomstige uitbreiding (R5d?): een `recalculatePrices`-event op de picker die orderCreate kan triggeren bij customer-wissel.

## Vervolg

- **COMMIT_R5**: product-picker extractie (eerste).
- **COMMIT_R3**: bestelregels-redesign met product-thumbnails (desktop bo-product-row + mobile checkout-pattern).
- **COMMIT_R4**: mail-correspondentie card in main-col + Email status sub-blok uit `_customer_card.html` weghalen.
