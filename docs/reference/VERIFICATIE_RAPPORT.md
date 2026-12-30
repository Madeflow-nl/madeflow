# Verificatierapport Boekhoudketen MadeFlow

**Datum:** 2026-04-01
**Scope:** Volledige keten webshop-bestelling → boekhoudsoftware
**Methode:** Statische code-analyse (geen code gewijzigd)

---

## Inhoudsopgave

1. [Schakel 1: Product prijs en BTW](#schakel-1-product-prijs-en-btw)
2. [Schakel 2: OrderLine aanmaken](#schakel-2-orderline-aanmaken)
3. [Schakel 3: Order totalen](#schakel-3-order-totalen)
4. [Schakel 4: Rapportage](#schakel-4-rapportage)
5. [Schakel 5: DailyRevenue](#schakel-5-dailyrevenue)
6. [Schakel 6: Betaalflow](#schakel-6-betaalflow)
7. [Schakel 7: Annulering/refund](#schakel-7-annuleringrefund)
8. [Schakel 8: Verzendkosten](#schakel-8-verzendkosten)
9. [Schakel 9: Invoice](#schakel-9-invoice)
10. [Schakel 10: Multi-tenant isolatie](#schakel-10-multi-tenant-isolatie)
11. [Schakel 11: CSV Export en API Sync](#schakel-11-csv-export-en-api-sync)
12. [Database queries](#database-queries)
13. [Bevindingen samenvatting](#bevindingen-samenvatting)

---

## Schakel 1: Product prijs en BTW

### Waar staat de prijs?
- **Model:** `ProductPrice` → `products/models.py:705-739`
- **Veld:** `ProductPrice.price` (DecimalField, max_digits=10, decimal_places=2) — altijd **excl BTW**
- **Ophaalmethode:** `pricing/services.py:16-62` → `resolve_price(product, price_category)`

### Hoe wordt de prijs opgehaald?
1. Direct: `ProductPrice.objects.filter(product=product, category=price_category, is_available=True)` (regel 29-31)
2. Variant fallback: lookup op `product.parent` (regel 37-40)
3. Derived category: `source_price * (1 - discount_percentage / 100)` afgerond op 2 decimalen (regel 55-59)
4. None als niks gevonden

### Waar staat het BTW-tarief?
- **Model:** `VatCategory` → `products/models.py:665-703`
- **Veld:** `VatCategory.rate` (DecimalField, max_digits=5, decimal_places=4)
- Voorbeeld: `0.0900` voor 9%, `0.2100` voor 21%
- Gekoppeld via `Product.vat_category` (FK, nullable) → `products/models.py:171-178`

### Oordeel: **KLOPT**

Prijs is altijd excl BTW. BTW-tarief is centraal beheerd. Resolve_price werkt correct met fallbacks.

---

## Schakel 2: OrderLine aanmaken

### Bestand en functies
- `orders/services/order_create.py:40-53` → `_calculate_line_prices()`
- `orders/services/order_create.py:294-324` → `_create_order_line()`

### Formules (regel 40-53)

```python
unit_price_excl = price                                    # regel 50
total_price_excl = (price * quantity).quantize("0.01")     # regel 51
total_tax = (total_price_excl * vat_rate).quantize("0.01") # regel 52
```

### Wordt tax_rate opgeslagen?
**Ja.** `_create_order_line()` slaat `tax_rate=vat_rate` op in OrderLine (regel 322).

### Product opties
`_resolve_selected_options()` (regel 266-291) haalt `price_adjustment` (excl BTW) op van `ProductOption`. De totale optie-prijs wordt **opgeteld bij de productprijs** vóór BTW-berekening:
```python
price=price + options_total  # regel 310
```
De opties worden als snapshot opgeslagen in `selected_options` JSONField.

### Afronding
Alle bedragen worden afgerond op 2 decimalen via `.quantize(Decimal("0.01"))`.

### Validatie
`_get_product()` (regel 127-143) valideert dat `product.vat_category` bestaat. Als die `None` is, wordt er een duidelijke `ValueError` gegooid (regel 138-141).

### Oordeel: **KLOPT**

BTW wordt correct berekend op het excl-totaal (niet per stuk), tax_rate wordt gesnapshot.

---

## Schakel 3: Order totalen

### Bestand en functie
`orders/services/order_create.py:327-335` → `_update_order_totals()`

### Formules (regel 327-335)

```python
order.total = SUM(line.total_price + line.total_tax)    # voor alle lines
order.total_tax = SUM(line.total_tax)                    # voor alle lines
```

Met `or Decimal("0.00")` fallback voor nullable velden.

### Wordt shipping line meegeteld?
**Ja.** Shipping is een gewone OrderLine (aangemaakt via `_create_order_line()` op regel 483). Het wordt meegenomen in de `order.lines.all()` query van `_update_order_totals()`.

### Kan order.total afwijken van de som?
**Nee**, tenzij:
- Lines later worden gewijzigd zonder `_update_order_totals()` opnieuw aan te roepen
- Er is geen automatische herberekening bij line-wijzigingen (geen post_save signal)

### Worden totalen herberekend als lines wijzigen?
**Nee.** `_update_order_totals()` wordt alleen aangeroepen bij order creatie (regel 486). Er is geen trigger bij latere line-wijzigingen (bijv. bij order-splitsing).

### Oordeel: **KLOPT** (met kanttekening)

**HIAAT:** Totalen worden niet automatisch herberekend bij wijziging van lines na creatie. Bij order-splitsing moet dit expliciet worden aangeroepen. Controleer met database query CHECK 3.

---

## Schakel 4: Rapportage

### Bestand en functies
- `orders/views/reports.py:86-92` → `_base_orderline_qs()`
- `orders/views/reports.py:366-490` → `reports_kpi_api()`
- `orders/views/reports.py:594-798` → `reports_export_csv()`

### Base queryset (regel 86-92)
```python
OrderLine.objects.filter(
    order__tenant=tenant,
    order__status__in=REVENUE_STATUSES,
    order__order_date__date__range=(date_from, date_to),
)
```

### Welke orders tellen mee?
- **Status:** `REVENUE_STATUSES` = `(processing, ready_pickup, ready_shipping, completed)` → `core/constants.py:79-84`
- **Datumveld:** `order__order_date__date` (tijdstip van bestelling, niet pickup_date)
- **Tenant:** altijd gefilterd op `request.tenant`

### KPI formules (regel 380-391)
```python
revenue_excl = SUM(orderline.total_price)
total_vat    = SUM(orderline.total_tax)
revenue_incl = revenue_excl + total_vat
order_count  = COUNT(DISTINCT order_id)
avg_order    = revenue_excl / order_count
```

**Let op:** `avg_order_value` is gebaseerd op `revenue_excl` (exclusief BTW), niet op `revenue_incl`. Dit kan verwarrend zijn voor bakkers die incl BTW denken.

### BTW-uitsplitsing (regel 395-426)
Gegroepeerd op `orderline.tax_rate`. Normalisatie via `_normalize_tax_rate()` (regel 813-820) die tarieven > 1 door 100 deelt (voor het geval rate als percentage is opgeslagen).

### Worden filters consistent toegepast?
**Ja.** Alle endpoints (`reports_product_api`, `reports_category_api`, `reports_kpi_api`, `reports_chart_api`, `reports_export_csv`) gebruiken dezelfde `_base_orderline_qs()` en `_apply_filters()`.

### Oordeel: **KLOPT**

**OPMERKING:** avg_order_value is excl BTW — dit is consistent maar kan verwarrend zijn voor de gebruiker.

---

## Schakel 5: DailyRevenue

### Bestand en functies
- `orders/services/daily_revenue.py:28-63` → `generate_daily_revenue()`
- `orders/services/daily_revenue.py:78-190` → `_build_daily_revenue()`

### Welke orders worden opgenomen? (regel 39-46)
```python
Order.objects.filter(
    tenant=tenant,
    status__in=REVENUE_STATUSES,        # processing, ready_pickup, ready_shipping, completed
    order_date__date=target_date,        # datum = order_date (niet pickup_date)
    invoice__isnull=True,                # niet gefactureerd
    payment_method__in=["mollie", "cod"],# niet on_account
    daily_revenue__isnull=True,          # nog niet in dagomzet
)
```

### Datumveld
**`order_date__date`** — het moment van bestellen, niet pickup/afhaaldatum.

### Payment methods
- **Mee:** `mollie` (iDEAL), `cod` (contant/pin)
- **Niet mee:** `on_account` (factuurstroom), `not_paid` (intern/toonbank)
- **"not_paid" wordt NIET meegenomen** — dit is correct want toonbankverkoop zonder betaling hoort niet in dagomzet

### Formules (regel 106-114)
```python
line_excl = line.total_price
line_tax  = line.total_tax
line_incl = line_excl + line_tax
# Opgeteld voor alle lines in alle orders van die dag+locatie
```

### Matcht vat_breakdown?
**Ja.** `vat_breakdown` wordt opgebouwd vanuit `line.tax_rate` per OrderLine (regel 131-139). Gebruikt dezelfde tax_rate snapshot die bij bestelling is opgeslagen.

### Matcht category_breakdown?
`_get_ledger_category()` (regel 193-203):
1. Shipping product → `"8010"`
2. Eerste ProductCategory met `ledger_category` → die waarde
3. Fallback → `"0000"`

**Let op:** Als een product in meerdere categorieën zit, wordt de **eerste** categorie met een ledger_category gebruikt. De volgorde is afhankelijk van DB/queryset ordering.

### Oordeel: **KLOPT**

**OPMERKING:** Bij producten met meerdere categorieën is de ledger_category-bepaling non-deterministisch. In de praktijk hebben de meeste producten 1 categorie, maar dit is een potentieel hiaat.

---

## Schakel 6: Betaalflow

### Bestand en functies
- `payments/services.py:135-236` → `PaymentService.process_webhook()`
- `payments/views.py:83-128` → `webhook_view()`
- `orders/services/order_status.py:46-51` → `INITIAL_STATUS`

### Mollie webhook flow
1. Mollie POST naar `/api/payments/webhook/` met `id` parameter
2. `webhook_view()` zoekt `Payment` op `mollie_payment_id`
3. `process_webhook()` verifieert status via Mollie API (nooit trust webhook data — regel 158)
4. Status mapping: `paid → paid`, `failed → failed`, `canceled → cancelled`, `expired → expired`
5. Bij `paid`: `OrderStatusService.transition(order, "processing")` → triggers side-effects
6. Bij `failed/expired/cancelled`: transition naar `"failed"`

### Status transitie
- Mollie orders starten als `pending` (`INITIAL_STATUS["mollie"] = "pending"`)
- Webhook verwerkt: `pending → processing` bij betaald
- Idempotent: terminal statuses worden niet overschreven (regel 176-185)
- Race condition beschermd via `select_for_update()` (regel 155)

### Wat als webhook niet aankomt?
Er is een management command `check_pending_payments.py` — dit is een safety net. Maar er is **geen automatische retry** in de webhook view zelf (Mollie doet eigen retries).

### Welke statussen in REVENUE_STATUSES?
`(processing, ready_pickup, ready_shipping, completed)` — **pending is UITGESLOTEN**. Dit is correct: pas na betaling telt een order mee voor omzet.

### Oordeel: **KLOPT**

Webhook is idempotent, race-safe, en verifieert altijd met Mollie API.

---

## Schakel 7: Annulering/refund

### Bestand en functies
- `orders/services/order_status.py:178-209` → `_trigger_side_effects()`
- `orders/services/order_status.py:341-353` → `_handle_daily_revenue_correction()`
- `orders/services/daily_revenue.py:222-431` → `handle_order_cancellation_for_daily_revenue()`

### Hook locatie
`OrderStatusService._trigger_side_effects()` op regel 178-209:
- `cancelled` → `_handle_daily_revenue_correction()` op **regel 205**
- `refunded` → `_handle_daily_revenue_correction()` op **regel 209**

### Bij welke transities?
- **cancelled:** vanuit `processing`, `ready_pickup`, `ready_shipping` (zie TRANSITIONS matrix regel 30-43)
- **refunded:** vanuit `completed` (regel 42)

### Wat doet de correctie?
`handle_order_cancellation_for_daily_revenue()` (regel 222-250):
- **Scenario 1:** Dagomzet NIET gesyncet → herbereken (verwijder order uit DR, recalculate)
- **Scenario 2:** Dagomzet WEL gesyncet → maak correctie-DR met negatieve bedragen

### Wat als order niet in een dagomzet zit?
**Graceful:** `_handle_daily_revenue_correction()` checkt `order.daily_revenue` op regel 343:
```python
if not order.daily_revenue:
    return  # geen actie nodig
```
Geen crash, geen foutmelding.

### Error handling
De correctie-hook is gewrapped in `try/except Exception` (regel 346-353). Faalt dus nooit buiten eigen scope — alleen logging.

### Oordeel: **KLOPT**

Beide scenario's (pre-sync en post-sync) zijn afgehandeld. Graceful bij ontbrekende dagomzet.

---

## Schakel 8: Verzendkosten

### Heeft shipping product een VatCategory?
**Gevalideerd bij order creatie.** `_get_shipping_product()` (regel 174-185) checkt:
```python
if not product.vat_category:
    raise ValueError("Het verzendkostenproduct heeft geen BTW-categorie...")
```

### Wordt is_shipping_fee correct gedetecteerd?
In dagomzet: `_get_ledger_category()` (regel 193-196):
```python
if line.product and getattr(line.product, "is_shipping_fee", False):
    return SHIPPING_LEDGER_CATEGORY  # "8010"
```

In Invoice: `_build_line_items_snapshot()` (regel 396):
```python
"is_shipping": ol.product.is_shipping_fee,
```

### Ledger category "8010"
`SHIPPING_LEDGER_CATEGORY = "8010"` → `orders/services/daily_revenue.py:25`
Dit is correct voor SnelStart (omzetrekening voor bijkomende kosten/verzendkosten).

### Oordeel: **KLOPT**

Verzendkosten worden correct geïdentificeerd en apart geboekt.

---

## Schakel 9: Invoice

### Bestand en functies
- `orders/services/invoice_service.py:74-214` → `create_invoice_for_orders()`
- `orders/services/invoice_service.py:355-401` → `_build_line_items_snapshot()`
- `orders/services/invoice_service.py:404-450` → `_build_vat_breakdown()`
- `orders/services/invoice_service.py:453-484` → `_calculate_totals()`

### Formules

**Line items snapshot (regel 355-401):**
- `product_name`, `product_id`, `quantity`, `unit_price`, `tax_rate`, `line_total` (=total_price excl BTW), `line_tax`, `is_shipping`
- **product_id IS aanwezig** (regel 389) — dit was een eerdere bevinding die inmiddels gefixt is

**VAT breakdown (regel 404-450):**
- Groepering per `tax_rate`
- **Shipping BTW wordt UITGESLOTEN** uit breakdown (regel 419) — apart getoond in PDF
- Per-order afronding bij verzamelfacturen (regel 413-436)

**Totalen (regel 453-484):**
```python
total_excl_vat = SUM(line_total)    # per order afgerond, dan opgeteld
total_vat      = SUM(line_tax)      # per order afgerond, dan opgeteld
total_incl_vat = total_excl_vat + total_vat
```

### Per-order rounding
Bij meerdere orders: bedragen worden **per order afgerond** op 2 decimalen, daarna opgeteld. Dit voorkomt afrondingsverschillen bij verzamelfacturen.

### Matchen line_items met OrderLine waarden?
**Ja.** Snapshot wordt direct opgebouwd uit `OrderLine` velden:
- `line_total` = `str(ol.total_price)` (excl BTW)
- `line_tax` = `str(ol.total_tax)`
- `unit_price` = `str(ol.unit_price)`

### Oordeel: **KLOPT**

**OPMERKING:** Shipping BTW zit niet in de vat_breakdown van de factuur. Dit is bewust (apart getoond in PDF), maar boekhouders moeten weten dat de BTW-uitsplitsing op de factuur exclusief shipping BTW is. De _calculate_totals() telt shipping WEL mee in het totaal.

**BUG:** In `_build_vat_breakdown()` wordt shipping uitgesloten (regel 419: `if item.get("is_shipping"): continue`), maar in `_calculate_totals()` wordt shipping WEL meegenomen (geen filter op is_shipping). Dit betekent dat `total_vat` op de factuur INCLUSIEF shipping BTW is, maar de `vat_breakdown` som EXCLUSIEF shipping BTW. **Het verschil = shipping BTW.** Dit is consistent met het ontwerp (shipping apart tonen), maar de vat_breakdown is dan NIET een volledig overzicht. Dit kan verwarring geven bij controle.

---

## Schakel 10: Multi-tenant isolatie

### generate_accounting_export()
`orders/services/accounting_csv_export.py:305-338`:
```python
invoices = Invoice.objects.filter(tenant=tenant, ...)
daily_revenues = DailyRevenue.objects.filter(tenant=tenant, ...)
```
**Tenant-scoped: KLOPT**

### generate_daily_revenue()
`orders/services/daily_revenue.py:39`:
```python
orders = Order.objects.filter(tenant=tenant, ...)
```
**Tenant-scoped: KLOPT**

### URL manipulation
- `reports_page` en alle API views zijn `@login_required` + `@role_required(ROLE_OWNER)`
- Alle queries filteren op `request.tenant` (via TenantRoutingMiddleware)
- `reports_accounting_export` en `reports_sync_to_accounting` idem

### DailyRevenue
UniqueConstraint op `(tenant, date, location)` met `is_correction=False` voorkomt dubbele dagomzet per tenant.

### Oordeel: **KLOPT**

Alle queries zijn tenant-scoped. Geen cross-tenant data leakage mogelijk via URL.

---

## Schakel 11: CSV Export en API Sync

### SnelStart CSV

**Formaat:** `_generate_snelstart_combined_csv()` → `accounting_csv_export.py:341-481`

Per factuur:
- Regel 0: **Debet** debiteuren (totaal incl BTW)
- Regel 1+: **Credit** omzet per line item (excl BTW)
- Laatste: **Credit** BTW per tarief

**Tellen debet/credit op tot nul?**
- Debet = total_incl_vat
- Credit = SUM(line_total) + SUM(vat_amount) = total_excl_vat + total_vat = total_incl_vat
- **KLOPT** (mits geen afrondingsverschillen)

**Encoding:** `iso-8859-1` (regel 481) — correct voor SnelStart.

### Exact CSV

**Formaat:** `_generate_exact_csv()` → `accounting_csv_export.py:484-585`
- Separator: komma (regel 495)
- Encoding: `utf-8` (regel 585)
- Dagboekcode: `VK` voor facturen, `MEM` voor dagomzet

**KLOPT** voor Exact Online import.

### BTW-codes

**SnelStart:** `_VAT_CODE_MAP` in `providers/snelstart.py:23-33`:
- `0.09` / `0.0900` → "2" (Laag)
- `0.21` / `0.2100` → "1" (Hoog)
- `0.00` → "0" (Nultarief)
- Fallback: "1" (Hoog) — **WAARSCHUWING:** onbekend tarief wordt als hoog geboekt

**Moneybird:** Via `tax_rates` mapping in credentials (dynamisch, ingesteld bij koppeling).

**Exact:** Geen expliciete BTW-code mapping. `VATAmountFC` wordt meegestuurd; Exact berekent zelf.

### SnelStart push_booking (API sync)

**BUG gevonden:** In `providers/snelstart.py:87-129` → `push_booking()`:
```python
bedrag = float(line.get("total_incl_vat", line.get("total_price", 0)))
```
De `to_export_dict()` van Invoice levert `line_items` met keys `line_total` (excl) en `line_tax`, maar **NIET** `total_incl_vat` of `total_price`. De fallback chain vindt dus `0`. Dit zou betekenen dat SnelStart API boekingen met bedrag 0 krijgen.

**Nader onderzoek:** De `line_items` snapshot bevat: `product_name`, `product_id`, `quantity`, `unit_price`, `tax_rate`, `line_total` (excl BTW), `line_tax`, `is_shipping`. Er is geen `total_incl_vat` of `total_price` key. De `push_booking()` functie probeert `total_incl_vat` → `total_price` → `0`. **Dit is een BUG** — het bedrag wordt 0 voor elke boekingsregel.

**Impact:** SnelStart API sync van **facturen** boekt alle regelbeträge als €0,00. Dagomzet (`push_daily_revenue`) werkt wèl correct omdat die `category_breakdown` gebruikt met `excl_vat` + `tax`.

### Exact push_invoice (API sync)

**Zelfde BUG:** `providers/exact.py:119-122`:
```python
"AmountFC": str(line.get("total_incl_vat", line.get("total_price", "0"))),
```
Zelfde probleem — keys bestaan niet in de line_items snapshot.

### Moneybird push_invoice (API sync)

`providers/moneybird.py:128-131`:
```python
"price": str(line.get("unit_price_excl_vat", line.get("unit_price", "0"))),
```
Hier wordt `unit_price` gevonden (die bestaat wèl in het snapshot). **Dit werkt correct** voor Moneybird.

### Oordeel: **BUG** (SnelStart + Exact factuur API sync)

---

## Database queries

Kopieer onderstaand script en draai het op de VPS via:
```bash
docker exec -i madeflow-web python manage.py shell < /pad/naar/verificatie_script.py
```

```python
from orders.models import OrderLine, Order, DailyRevenue, Invoice
from django.db.models import Sum, F, Q, Count
from decimal import Decimal
from core.constants import REVENUE_STATUSES

print("=" * 60)
print("VERIFICATIE - Productie database check")
print("=" * 60)

errors = []

# CHECK 1: OrderLines zonder tax_rate
no_rate = OrderLine.objects.filter(tax_rate__isnull=True).count()
if no_rate > 0:
    errors.append(f"FOUT: {no_rate} OrderLines zonder tax_rate")
else:
    print("OK: Alle OrderLines hebben tax_rate")

# CHECK 2: BTW rekenkundig correct (steekproef 5000)
btw_errors = 0
for line in OrderLine.objects.filter(
    total_price__gt=0, tax_rate__gt=0
).select_related("order")[:5000]:
    expected_tax = (line.total_price * line.tax_rate).quantize(Decimal("0.01"))
    diff = abs(line.total_tax - expected_tax)
    if diff > Decimal("0.02"):
        btw_errors += 1
        if btw_errors <= 5:
            errors.append(
                f"FOUT: OrderLine {line.pk} (order {line.order_id}): "
                f"tax={line.total_tax} verwacht={expected_tax} diff={diff}"
            )
if btw_errors == 0:
    print("OK: BTW-berekeningen rekenkundig correct (steekproef 5000)")
elif btw_errors > 5:
    errors.append(f"... en nog {btw_errors - 5} meer")

# CHECK 3: Order totalen consistent met lines
order_errors = 0
for order in Order.objects.filter(
    status__in=REVENUE_STATUSES
).annotate(
    line_total=Sum(F("lines__total_price") + F("lines__total_tax")),
    line_tax=Sum("lines__total_tax"),
)[:2000]:
    if order.line_total and order.total:
        diff = abs(order.total - order.line_total)
        if diff > Decimal("0.02"):
            order_errors += 1
            if order_errors <= 5:
                errors.append(
                    f"FOUT: Order {order.pk}: total={order.total} "
                    f"line_total={order.line_total} diff={diff}"
                )
if order_errors == 0:
    print("OK: Order totalen consistent met lines (steekproef 2000)")

# CHECK 4: Orphan orders
orphans = Order.objects.filter(
    status__in=REVENUE_STATUSES,
    payment_method__in=["mollie", "cod"],
    invoice__isnull=True,
    daily_revenue__isnull=True,
).count()
if orphans > 0:
    errors.append(f"WAARSCHUWING: {orphans} mollie/cod orders niet in dagomzet of factuur")
else:
    print("OK: Geen orphan orders (mollie/cod)")

# CHECK 5: DailyRevenue totalen consistent
dr_errors = 0
for dr in DailyRevenue.objects.filter(is_correction=False):
    linked = Order.objects.filter(daily_revenue=dr)
    count = linked.count()
    if count != dr.order_count:
        dr_errors += 1
        if dr_errors <= 5:
            errors.append(f"FOUT: DR {dr.pk} ({dr.date}): order_count={dr.order_count} werkelijk={count}")

    lines = OrderLine.objects.filter(order__daily_revenue=dr)
    actual_excl = lines.aggregate(s=Sum("total_price"))["s"] or Decimal("0")
    if abs(actual_excl - dr.total_excl_vat) > Decimal("0.02"):
        dr_errors += 1
        if dr_errors <= 5:
            errors.append(f"FOUT: DR {dr.pk} ({dr.date}): excl={dr.total_excl_vat} werkelijk={actual_excl}")

if dr_errors == 0:
    print("OK: DailyRevenue totalen consistent")

# CHECK 6: Dubbele dagomzet
dupes = (
    DailyRevenue.objects.filter(is_correction=False)
    .values("tenant", "date", "location")
    .annotate(c=Count("id"))
    .filter(c__gt=1)
)
if dupes.exists():
    for d in dupes:
        errors.append(f"FOUT: Dubbele DR tenant={d['tenant']} date={d['date']} loc={d['location']}")
else:
    print("OK: Geen dubbele dagomzet records")

# CHECK 7: tax_rate standaard waarden
weird = (
    OrderLine.objects.exclude(
        tax_rate__in=[Decimal("0"), Decimal("0.0000"), Decimal("0.0900"), Decimal("0.2100"), None]
    )
    .values("tax_rate")
    .annotate(c=Count("id"))
)
if weird.exists():
    for r in weird:
        errors.append(f"WAARSCHUWING: {r['c']} OrderLines met tarief {r['tax_rate']}")
else:
    print("OK: Alle tax_rates zijn standaard (0, 0.09, 0.21)")

# CHECK 8: Invoice totalen
inv_errors = 0
for inv in Invoice.objects.all()[:500]:
    items = inv.line_items or []
    calc_excl = sum(Decimal(str(li.get("line_total", 0))) for li in items if not li.get("type") == "order_header")
    calc_tax = sum(Decimal(str(li.get("line_tax", 0))) for li in items if not li.get("type") == "order_header")
    if abs(calc_excl - inv.total_excl_vat) > Decimal("0.05"):
        inv_errors += 1
        if inv_errors <= 3:
            errors.append(f"FOUT: Invoice {inv.invoice_number}: excl={inv.total_excl_vat} berekend={calc_excl}")
if inv_errors == 0:
    print("OK: Invoice totalen consistent (steekproef)")

# CHECK 9: Pending orders
pending = Order.objects.filter(status="pending").count()
if pending > 0:
    errors.append(f"WAARSCHUWING: {pending} orders op status 'pending' (webhook gemist?)")
else:
    print("OK: Geen pending orders")

# CHECK 10: not_paid orders
not_paid = Order.objects.filter(
    status__in=REVENUE_STATUSES,
    payment_method="not_paid",
    invoice__isnull=True,
    daily_revenue__isnull=True,
).count()
if not_paid > 0:
    print(f"INFO: {not_paid} 'not_paid' orders niet in dagomzet of factuur (data, geen fout)")
else:
    print("OK: Geen onverantwoorde not_paid orders")

# CHECK 11: Annulering hook
from orders.services.order_status import OrderStatusService
import inspect
source = inspect.getsource(OrderStatusService._trigger_side_effects)
if "handle_order_cancellation" in source or "_handle_daily_revenue_correction" in source:
    print("OK: Annulering hook aangesloten in OrderStatusService")
else:
    errors.append("FOUT: Annulering hook NIET gevonden in OrderStatusService._trigger_side_effects")

# CHECK 12: Tenant isolatie in DailyRevenue (steekproef)
cross = 0
for dr in DailyRevenue.objects.filter(is_correction=False)[:100]:
    wrong = Order.objects.filter(daily_revenue=dr).exclude(tenant=dr.tenant).count()
    if wrong > 0:
        errors.append(f"KRITIEK: DR {dr.pk} bevat {wrong} orders van andere tenant!")
        cross += 1
if cross == 0:
    print("OK: Tenant isolatie correct (steekproef 100)")

# CHECK 13: Shipping producten hebben VatCategory
from products.models import Product
ship_no_vat = Product.objects.filter(is_shipping_fee=True, vat_category__isnull=True).count()
if ship_no_vat > 0:
    errors.append(f"FOUT: {ship_no_vat} verzendkostenproducten zonder BTW-categorie")
else:
    ship_count = Product.objects.filter(is_shipping_fee=True).count()
    print(f"OK: Alle {ship_count} verzendkostenproducten hebben BTW-categorie")

# CHECK 14: SnelStart API sync — bedragen controleren
# Controleer of facturen via SnelStart API correct bedrag meekrijgen
inv_with_sync = Invoice.objects.filter(
    accounting_sync_status="synced",
    accounting_external_id__gt="",
).first()
if inv_with_sync:
    items = inv_with_sync.line_items or []
    has_total_incl = any("total_incl_vat" in li for li in items if li.get("type") != "order_header")
    has_total_price = any("total_price" in li for li in items if li.get("type") != "order_header")
    if not has_total_incl and not has_total_price:
        errors.append(
            f"WAARSCHUWING: Invoice line_items snapshot mist 'total_incl_vat' en 'total_price' keys. "
            f"SnelStart/Exact API sync boekt €0.00 per regel. "
            f"(gecontroleerd op {inv_with_sync.invoice_number})"
        )
    else:
        print("OK: Invoice line_items snapshot bevat bedrag-keys voor API sync")
else:
    print("INFO: Geen gesyncte facturen gevonden - CHECK 14 overgeslagen")

# SAMENVATTING
print("\n" + "=" * 60)
if errors:
    print(f"RESULTAAT: {len(errors)} PROBLEMEN GEVONDEN")
    for e in errors:
        print(f"  - {e}")
else:
    print("RESULTAAT: ALLES OK")
print("=" * 60)
```

---

## Bevindingen samenvatting

### BUG (kritiek)

| # | Schakel | Beschrijving | Impact | Bestand:regel |
|---|---------|-------------|--------|---------------|
| B1 | 11 | **SnelStart push_booking()** leest `total_incl_vat` → `total_price` uit line_items, maar die keys bestaan niet in Invoice.line_items snapshot (die heeft `line_total` en `line_tax`). Alle regelbeträge worden €0,00. | SnelStart factuur-boekingen via API zijn incorrect (€0) | `providers/snelstart.py:99` |
| B2 | 11 | **Exact push_invoice()** heeft exact hetzelfde probleem: leest `total_incl_vat` → `total_price`. | Exact Online factuur-boekingen via API zijn incorrect (€0) | `providers/exact.py:121` |

### HIAAT (potentieel risico)

| # | Schakel | Beschrijving | Impact | Bestand:regel |
|---|---------|-------------|--------|---------------|
| H1 | 3 | Order totalen worden niet herberekend bij wijziging van lines na creatie (geen post_save trigger) | Bij order splits of line-aanpassingen kan order.total afwijken van SUM(lines) | `order_create.py:327` |
| H2 | 5 | Bij producten met meerdere categorieën is de ledger_category-selectie non-deterministisch (eerste match uit `categories.all()`) | Dagomzet category_breakdown kan inconsistent zijn | `daily_revenue.py:199` |
| H3 | 9 | Invoice vat_breakdown sluit shipping BTW uit, maar total_vat omvat shipping BTW. Het verschil is niet expliciet gedocumenteerd. | Verwarring bij handmatige controle van factuur-BTW | `invoice_service.py:419` |

### OPMERKING (geen bug, wel noemenswaardig)

| # | Schakel | Beschrijving |
|---|---------|-------------|
| O1 | 4 | avg_order_value in KPI is excl BTW — consistent maar mogelijk verwarrend |
| O2 | 5 | `not_paid` orders komen niet in dagomzet en niet in facturen — correct maar moet bewust zijn |
| O3 | 11 | SnelStart BTW-code fallback bij onbekend tarief is "1" (Hoog) — geen crash maar mogelijk incorrect |
| O4 | 11 | Moneybird push_credit_note vereist dat originele factuur al gesyncet is (original_external_id) — dit faalt als de originele sync mislukte |

### Aanbevelingen voor integrity monitor

1. **Fix B1 + B2:** In `push_booking()` en `push_invoice()` de keys aanpassen naar `line_total` + `line_tax` (of `line_total` + `line_tax` optellen voor incl bedrag)
2. **Database check periodic:** Draai CHECK 3 (order totalen vs lines) en CHECK 5 (DR totalen) maandelijks
3. **Monitoring:** Alert bij `accounting_sync_status = "failed"` langer dan 24u
4. **CHECK 14 toevoegen:** Validatie dat Invoice.line_items de juiste keys bevat voor de geconfigureerde provider
