# Per-klant korting

## Wat

Een zakelijke klant kan een persoonlijk kortingspercentage krijgen dat bovenop
zijn prijscategorie geldt. Drie velden op `CustomerAccount`:

- `discount_percentage` - percentage (0-100) over de effectieve groepsprijs. Leeg = geen extra korting.
- `discount_includes_options` - toggle: geldt de korting ook over opties (bv. snijden)?
- `discount_includes_shipping` - toggle: geldt de korting ook over verzendkosten?

De korting is multiplicatief op de excl-prijs vóór BTW-conversie (ADR-0006), dus
de klant is altijd goedkoper dan de groep, nooit duurder. De toggles bepalen
alleen de reikwijdte; het percentage is hetzelfde `discount_percentage`.

Mini-voorbeeld: groep "Groothandel" 2,55 excl, klant 5% korting:
- basis: 2,55 - 5% = 2,42 excl.
- optie "gesneden" +0,50: toggle UIT -> 2,42 + 0,50 = 2,92; AAN -> 2,42 + 0,48 = 2,90.
- verzendkosten 4,00: toggle UIT -> 4,00; AAN -> 3,80.

## Waarom

Wens van een bakker: een vaste klant een persoonlijke korting kunnen geven
zonder hem in een aparte prijscategorie te zetten.

## Architectuur

### Data + bewerken (COMMIT_1)
- **Model**: 3 velden op `CustomerAccount` (`accounts/models.py`), migratie
  `accounts/migrations/0013_customeraccount_discount_fields.py`.
- **Registry**: 3 `FieldSpec`-entries in `OVERRIDABLE_FIELDS`
  (`accounts/services/overridable.py`), `is_override=False`, group "facturatie";
  zitten automatisch in `ALLOWED_OVERRIDE_FIELDS`. Validator
  `_validate_discount_percentage` (0-100, niet-negatief).
- **UI**: `templates/customers/_partials/_facturatie.html` (de 2 booleans als
  inline `.toggle`-schakelaar met uitleg-regel, percentage via de bestaande
  edit-modal `_override_edit_modal.html`). Scroll-behoud op klantdetail via
  `customer_detail.html` (PRG, `requestSubmit`).

### Reken-laag (COMMIT_2)
Pure functies in `pricing/services.py` (geen DB):
- `apply_account_discount(amount, account)` - fail-closed clamp 0-100,
  multiplicatief op excl, `quantize(TWO_PLACES)`.
- `resolve_price_for_account(product, price_category, account)` - wrapt het
  ongewijzigde `resolve_price`.
- Veilige accessor `account_for_customer(customer)` in `accounts/utils.py`
  (vangt `CustomerAccount.DoesNotExist`; nooit direct `customer.customeraccount`).

### Toepassen in order-paden (COMMIT_3)
Korting bevriest in `OrderLine.unit_price`:
- `orders/services/order_create.py` (`_get_product_price`,
  `_resolve_selected_options`, `_create_order_line`): basisprijs via de helper;
  optie- en verzend-toeslag voorwaardelijk via de toggles. Optie-korting zit in
  zowel de `selected_options`-snapshot als de som (consistent met de read-side).
- `orders/services/order_edit.py` (`add_order_line`) en
  `payments/services_modification.py` (`_calculate_diff`) via
  `account_for_customer(order.customer)`.
- Caller-wiring: `orders/views/order_create.py` geeft `account` mee voor
  backoffice-getypte orders; webshop-checkout deed dat al. Kassa-afhaal/bezorg
  (`kassa/services/checkout.py::place_order_for_later`) en de automatisch
  gegenereerde herhaalorder (`recurring_orders/services/generate.py`) geven
  `account_for_customer(customer)` mee, zodat een bestaande klant met account
  zijn korting ook daar krijgt. De anonieme toonbankverkoop (counter/pin/QR)
  draait op een synthetische counter-klant en blijft terecht ongekort.

- Klantwijziging (`orders/services/customer_line_pricing.py`): een nieuw product
  krijgt de accountkorting alleen als de bestelling met korting is geplaatst:
  `Order.accountkorting_bij_plaatsen`, voor oudere bestellingen afgelezen aan de
  bestaande regels (26 nov 2026, zie `order-wijziging.md`). Een
  als gast betaalde bestelling op hetzelfde klantrecord krijgt bij wijzigen dus
  geen korting.

### Display (COMMIT_4)
Ingelogde klant ziet de gekorte prijs:
- catalogus-serializer `api/serializers/webshop_catalog.py` (`_get_category_price`
  + variant `get_price` + optie-toeslag via toggle), view zet `ctx["account"]`.
- verzendkosten `api/views/webshop_dates.py` (checkout-config) via de toggle.
- `shop/services/reorder.py`, `shop/views/recurring.py` (`_bulk_resolve_prices`),
  `accounts/views/shop_self_service.py` (current_price).

### Read-side: korting verrekent 1x via `unit_price`
Geen aparte korting-regel; immutable invoices. Deze lezen de bevroren
`unit_price`/`total_price` en korten NIET opnieuw:
- factuur-PDF `orders/pdf/invoice_reportlab*.py` + snapshot
  `orders/services/invoice_service._build_line_items_snapshot`.
- pakbon `orders/pdf/packing_slip_reportlab*.py`.
- order-mail beide routes: `notifications/context/_helpers._build_order_lines`
  (`line.unit_price`); `accounts/services` mail leest ook de order-lines.
- accounting-/revenue-CSV: `orders/services/accounting_csv_export.py` (uit
  `Invoice.line_items`), `orders/views/reports_export.py` (`Sum(total_price)`).

## Helper gebruiken vs. bewust ongekort

| Gebruikt `resolve_price_for_account` | Blijft kaal `resolve_price` (bewust) |
|---|---|
| order_create, order_edit, payments_modification | product-beheer (`api/serializers/product_mgmt.py`) |
| webshop_catalog serializer (+ variant + opties) | picker (`orders/services/picker_query.py`) |
| webshop_dates verzendkosten | POS referentie-tabel (`orders/views/pos_api.py`) |
| reorder, recurring, shop_self_service current_price | retail-vergelijking (`accounts/services/__init__._get_featured_products`, `shop_self_service:99/126`) |

Het architectuur-vangnet `tests/test_architecture.py::AccountDiscountBypassTests`
(AST-scan, `ACCOUNT_PRICE_MODULES`) faalt als een customer-facing module een
nieuwe kale `resolve_price`-call krijgt.

## Hoe getest

- `accounts/tests_forms.py::CustomerAccountSettingsFormTests` - form-validatie (coercion, negatief, >100, toggles).
- `accounts/tests_overridable.py` - registry-set, `attr_name_for`, service-save, tenant-isolatie.
- `accounts/tests_utils.py::AccountForCustomerTests` - accessor met/zonder account.
- `pricing/tests_resolve_price.py` (`ApplyAccountDiscountTests`, `ResolvePriceForAccountTests`) - clamp, 5%-voorbeeld, afgeleide-stapeling.
- `orders/tests_order_create.py::AccountDiscountOrderTests`, `orders/tests_order_edit.py`, `payments/tests_modification_payment.py::CalculateDiffDiscountTests` - korting in order-paden, beide toggles, tenant-isolatie.
- `api/tests/test_webshop_product_prices.py::WebshopAccountDiscountTest` (incl. drift-check catalogus == order), `api/tests/test_webshop_dates.py::CheckoutConfigShippingDiscountTest`, `shop/tests_reorder.py`, `shop/tests_recurring_derived.py::RecurringAccountDiscountTests` (incl. N+1-guard), `accounts/tests_bestellingen.py`.
- `kassa/tests_services_checkout.py::PlaceOrderForLaterAccountDiscountTests`, `recurring_orders/tests_category_pricing.py::test_recurring_applies_account_discount` - korting landt in kassa-afhaal en herhaalorder.
- `orders/tests_korting_readside.py::KortingReadSideTests` - korting 1x in mail + factuur-snapshot.
- `tests/test_architecture.py::AccountDiscountBypassTests` - vangnet tegen kale calls.

## Buiten scope

- Korting op `Customer` zonder account (keuze 1A): een klant zonder webshop-account heeft geen korting-veld. De anonieme kassa-toonbankverkoop (counter/pin/QR) draait op een synthetische counter-klant en is dus altijd ongekort; een kassa-afhaal/bezorg voor een bestaande klant met account wordt wel gekort.
- Per-product/per-categorie percentage: één percentage per klant, reikwijdte via toggles.
- Interactie optieprijs-per-categorie: de optie-basistoeslag wordt eerst per prijscategorie geresolved (`resolve_option_adjustment`), de korting komt daar bovenop wanneer `discount_includes_options` aan staat. Zie `features/optieprijzen-per-categorie.md`.
- Aparte korting-regel op de factuur; tijdgebonden/actie-korting.
- Live herberekenen bestaande orders: korting bevriest in `unit_price`.

## 100% korting: gratis is gratis (15 nov 2026)

Bij `discount_percentage` 100 telt `discount_includes_options` als aan en krijgt ook de
tekst-toeslag korting: `pricing.services.optiekorting_geldt` en `tekst_toeslag` zijn de enige
plek voor die regel (orderregel, tekst-snapshot, overzicht vaste bestelling, catalogus,
boeklink). Verzendkosten volgen `discount_includes_shipping`. Onder 100% ongewijzigd.

Vaste bestelling met een persoonlijke tekst die niet meer mag: `generate._zonder_ongeldige_tekst`
zoekt de producten op per bakkerij (`for_tenant`). De datamigratie-helper
`recurring_orders/_backfill_zonder_betaalweg.py` loopt bewust over alle bakkerijen en is daarom
gemarkeerd met `# tenant-unscoped`.
