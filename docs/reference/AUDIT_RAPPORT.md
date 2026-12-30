# AUDIT RAPPORT: Boekhoudkoppeling, Facturatie, Rapportage & Export

**Datum:** 1 april 2026
**Scope:** Volledige trace van facturatie, rapportage, dagomzet, boekhoudkoppeling en export functionaliteit
**Branch:** platform
**Status:** READ-ONLY audit — geen code gewijzigd

---

## Sectie 1: Dataflow Rapportagepagina

### 1.1 Welke orders telt de rapportagepagina mee?

**Bestand:** `orders/views/reports.py` — `_base_orderline_qs()` (regels 85-91)

```python
def _base_orderline_qs(tenant, date_from, date_to):
    return OrderLine.objects.filter(
        order__tenant=tenant,
        order__status__in=REVENUE_STATUSES,
        order__order_date__date__range=(date_from, date_to),
    )
```

| Filter | Waarde | Oordeel |
|--------|--------|---------|
| Tenant | `order__tenant=tenant` | KLOPT |
| Status | `order__status__in=REVENUE_STATUSES` | KLOPT |
| Datumveld | `order__order_date__date` | KLOPT — `order_date` (aanmaakdatum order) |
| Datumrange | `range=(date_from, date_to)` — inclusief | KLOPT |

**REVENUE_STATUSES** (`core/constants.py`, regels 79-84):
- `"processing"`, `"ready_pickup"`, `"ready_shipping"`, `"completed"`

Geannuleerde (`cancelled`), terugbetaalde (`refunded`) en mislukte (`failed`) orders worden **correct uitgesloten**.

**Oordeel: KLOPT**

### 1.2 KPI Berekening

**Bestand:** `orders/views/reports.py` — `reports_kpi_api()` (regels 366-490)

| KPI | Berekening | Veld | Oordeel |
|-----|-----------|------|---------|
| Omzet excl BTW | `Sum("total_price")` | OrderLine.total_price | KLOPT |
| BTW | `Sum("total_tax")` | OrderLine.total_tax | KLOPT |
| Omzet incl BTW | total_price + total_tax | Berekend | KLOPT |
| Order count | `qs.values("order").distinct().count()` | Unieke orders | KLOPT |
| Gem. orderwaarde | revenue_excl / order_count | Berekend | KLOPT |
| BTW-uitsplitsing | `qs.values("tax_rate").annotate(base=Sum("total_price"), amount=Sum("total_tax"))` | Per tarief | KLOPT |

**Trend berekening** (regels 428-456):
- Vergelijkt met vorige periode via `_get_date_range(period, offset - 1)`
- Percentage: `((huidig - vorig) / vorig) * 100`
- Direction: "up" / "down" / "flat"

**Oordeel: KLOPT**

### 1.3 Product/Categorie Tabellen

**Product** (`reports_product_api()`, regels 156-207):
- Groepering: `product__id`, `product__name`
- Totaal voor percentage: apart berekend zonder grouping ("avoids M2M issues", regel 179)
- **Oordeel: KLOPT**

**Categorie** (`reports_category_api()`, regels 212-266):
- Groepering: `product__categories__id`, `product__categories__name` (M2M)
- Docstring regel 213: "M2M duplication is expected" — producten in meerdere categorieen tellen in elke categorie
- Percentage denominotar: apart berekend zonder category-grouping
- **Oordeel: KLOPT** — M2M duplication is bewust en gedocumenteerd

### 1.4 Debiteuren

**Bestand:** `reports_debtors_api()` (regels 271-361)

| Aspect | Waarde | Oordeel |
|--------|--------|---------|
| Filter | `is_paid=False, is_credit_note=False` | KLOPT |
| Periode/filters | Niet toegepast (docstring regel 272) | KLOPT |
| Aging buckets | 0-30d, 31-60d, 61-90d, 90+ op `invoice_date` | KLOPT |
| Bedrag | `total_incl_vat` (incl BTW) | KLOPT |

**Oordeel: KLOPT**

### 1.5 Filters

**Bestand:** `_apply_filters()` (regels 94-105)

| Filter | Veld | Oordeel |
|--------|------|---------|
| Locatie | `order__pickup_location_id` | KLOPT |
| Betaalwijze | `order__payment_method` | KLOPT |
| Kanaal | `order__fulfilment_type` | KLOPT |

**Consistentie check:**

| Endpoint | Filters toegepast? | Oordeel |
|----------|-------------------|---------|
| reports_product_api (regel 164) | Ja | KLOPT |
| reports_category_api (regel 220) | Ja | KLOPT |
| reports_kpi_api (regel 378) | Ja | KLOPT |
| reports_chart_api (regel 549) | Ja | KLOPT |
| reports_debtors_api | Nee (bewust) | KLOPT |
| reports_export_csv | Ja (via dezelfde qs) | KLOPT |

**Oordeel: KLOPT — filters zijn consistent**

---

## Sectie 2: Facturatie Systeem

### 2.1 Invoice Model

**Bestand:** `orders/models.py` — Invoice class (regels 1004-1302)

**Snapshot velden (onveranderlijk na creatie):**

| Veld | Type | Format |
|------|------|--------|
| `line_items` (regel 1075) | JSONField | `[{product_name, quantity, unit_price, tax_rate, line_total, line_tax, is_shipping, order_reference?}]` |
| `vat_breakdown` (regel 1082) | JSONField | `[{rate, rate_display, base, amount}]` |
| `recipient_snapshot` (regel 1091) | JSONField | `{company, person, email, phone, address_lines, vat_id, kvk_number}` |

**Totalen (onveranderlijk):**
- `total_excl_vat` (regel 1058): DecimalField
- `total_vat` (regel 1063): DecimalField
- `total_incl_vat` (regel 1068): DecimalField

**Sync velden:**
- `accounting_sync_status` (regel 1161): skipped/pending/synced/failed/failed_permanent
- `accounting_synced_at` (regel 1167): DateTimeField, nullable
- `accounting_external_id` (regel 1172): CharField
- `accounting_sync_attempts` (regel 1178): PositiveIntegerField (>=5 = failed_permanent)

**Status property** (regels 1216-1234):
```
is_paid → "paid"
is_credit_note + sent_at → "sent"
is_credit_note → "final"
is_overdue → "overdue"
sent_at → "sent"
has_pdf → "final"
else → "draft"
```

**Oordeel: KLOPT — model is compleet en goed gestructureerd**

### 2.2 Factuur Aanmaken

**Bestand:** `orders/services/invoice_service.py` — `create_invoice_for_orders()` (regels 74-214)

**Flow:**
1. Validatie: non-empty orders, zelfde klant, zelfde tenant, tenant heeft kvk/btw/iban
2. `transaction.atomic()` met `select_for_update()`:
   - Check: geen bestaande invoice op orders, orders hebben regels
   - Bouw snapshots: `_build_line_items_snapshot()` → `_build_vat_breakdown()` → `_calculate_totals()` → `_build_recipient_snapshot()`
   - Genereer factuurnummer (race-safe met F())
   - Bereken dates: `invoice_date = today`, `due_date = invoice_date + payment_term_days`
   - Maak Invoice aan, link orders

**Line items opbouw** (`_build_line_items_snapshot()`, regels 355-400):
- Per order → per OrderLine: product_name, quantity, unit_price, tax_rate, line_total, line_tax
- Multi-order: voegt "order_header" entries toe + `order_reference` per regel
- Tax rate via `_resolve_tax_rate()`: OrderLine.tax_rate → product.vat_category.rate → error

**VAT breakdown** (`_build_vat_breakdown()`, regels 403-449):
- Per-order rounding, dan aggregatie over orders
- Skipt order_headers en shipping
- Output: `[{rate, rate_display, base, amount}]`

**Totalen** (`_calculate_totals()`, regels 452-483):
- Per-order rounding, dan aggregatie
- `total_incl = total_excl + total_vat`

**Oordeel: KLOPT — robuust, atomic, met per-order rounding**

### 2.3 Factuur Generatie (Cron)

**Bestand:** `orders/management/commands/generate_invoices.py` (regels 44-196)

| Aspect | Waarde | Oordeel |
|--------|--------|---------|
| Klant selectie | `invoice_frequency in [weekly, biweekly, monthly]` + `next_invoice_date <= today` | KLOPT |
| Order selectie | `status="completed"`, `payment_method="on_account"`, `invoice__isnull=True` | KLOPT |
| Datumveld voor periode | **`pickup_date__gte=period_start`** | ZIE 3.4 |
| Auto-send | Als `tenant.auto_send_invoices`: direct versturen + betaallink | KLOPT |
| Anders | Concept aanmaken | KLOPT |

**Oordeel: KLOPT** (maar let op datumveld inconsistentie, zie sectie 3.4)

### 2.4 to_export_dict()

**Bestand:** `orders/models.py` — Invoice.to_export_dict() (regels 1277-1302)

Output:
```python
{
    "invoice_number", "invoice_date" (ISO), "due_date" (ISO),
    "is_credit_note", "credit_for_number",
    "recipient": {snapshot dict},
    "line_items": [{...}],
    "vat_breakdown": [{rate, rate_display, base, amount}],
    "total_excl_vat", "total_vat", "total_incl_vat" (strings),
    "status", "is_paid", "paid_at",
    "tenant_name", "currency": "EUR",
    "payment_term_days",
    "order_numbers": [list]
}
```

**Oordeel: KLOPT — compleet voor alle providers**

---

## Sectie 3: Dagomzet Systeem

### 3.1 DailyRevenue Model

**Bestand:** `orders/models.py` (regels 1673-1821)

| Veld | Type | Beschrijving |
|------|------|-------------|
| `date` | DateField | Datum van omzet |
| `location` | FK PickupLocation, nullable | Per locatie |
| `is_correction` | BooleanField | True bij annulering/refund na sync |
| `correction_order` | FK Order, nullable | Order die correctie triggerde |
| `order_count` | IntegerField | Aantal orders |
| `total_excl_vat` | DecimalField(10,2) | Totaal excl BTW |
| `total_vat` | DecimalField(10,2) | BTW bedrag |
| `total_incl_vat` | DecimalField(10,2) | Totaal incl BTW |
| `category_breakdown` | JSONField | `[{ledger_category, category_name, excl_vat, tax}]` |
| `vat_breakdown` | JSONField | `[{rate, base, amount}]` |
| `payment_breakdown` | JSONField | `[{method, amount}]` |
| `accounting_sync_status` | CharField | pending/synced/failed/failed_permanent |

**Unique constraint:** `(tenant, date, location)` alleen voor `is_correction=False`

**to_export_dict()** (regels 1801-1821): date, description, location, category/vat/payment breakdowns, totals

**Oordeel: KLOPT**

### 3.2 Dagomzet Generatie

**Bestand:** `orders/services/daily_revenue.py` — `generate_daily_revenue()` (regels 28-63)

```python
Order.objects.filter(
    tenant=tenant,
    status__in=REVENUE_STATUSES,
    order_date__date=target_date,        # ← order_date
    invoice__isnull=True,                 # ← niet gefactureerd
    payment_method__in=["mollie", "cod"], # ← alleen mollie en cod
    daily_revenue__isnull=True,           # ← nog niet verwerkt
)
```

| Filter | Waarde | Oordeel |
|--------|--------|---------|
| Datumveld | `order_date__date` | KLOPT (na fix in commit 266f028a) |
| Status | REVENUE_STATUSES | KLOPT |
| Payment methods | `["mollie", "cod"]` | KLOPT — `not_paid` en `on_account` bewust uitgesloten |
| Geen invoice | `invoice__isnull=True` | KLOPT — voorkomt overlap met factuuratstroom |
| Nog niet verwerkt | `daily_revenue__isnull=True` | KLOPT — idempotent |

**Groepering per locatie** (regels 51-55):
- `defaultdict(list)` op `pickup_location_id`
- Eén DailyRevenue per locatie per datum

**Category breakdown** (`_build_daily_revenue()`, regels 119-128):
- `_get_ledger_category(line)` (regels 193-203):
  1. `is_shipping_fee` → `"8010"`
  2. Eerste ProductCategory met non-empty `ledger_category`
  3. Fallback: `"0000"` ("Overig")
- Output: `{ledger_category, category_name, excl_vat, tax}`

**VAT breakdown** (regels 130-139, 167-174):
- Gegroepeerd op `str(tax_rate)` (bijv. `"0.2100"`)
- Output: `{rate, base, amount}`

**Oordeel: KLOPT**

### 3.3 Correctie-boekingen

**Hook locatie:** `orders/services/order_status.py` — `_handle_daily_revenue_correction()` (regels 341-353)

**Getriggerd bij:**
- `status → "cancelled"` (regel 203)
- `status → "refunded"` (regel 208)

**Scenario 1: Nog niet gesyncet** (sync_status niet in `["synced", "failed_permanent"]`):
- Unlink order, herbereken DailyRevenue in-place
- Als geen orders over → verwijder DailyRevenue record

**Scenario 2: Al gesyncet:**
- Maak nieuw DailyRevenue met `is_correction=True`
- **Negatieve bedragen** voor tegenboeking
- `accounting_sync_status="pending"` → wordt meegenomen in volgende sync

**Error handling:** try/except, logt exceptie maar faalt nooit (regel 345-353)

**Oordeel: KLOPT — robuust twee-scenario model**

### 3.4 Datumveld Vergelijking

| Systeem | Datumveld | Bestand + Regel |
|---------|-----------|-----------------|
| Rapportagepagina | `order__order_date__date` | reports.py:89 |
| Dagomzet generatie | `order_date__date` | daily_revenue.py:42 |
| Factuur generatie | `pickup_date__gte` | generate_invoices.py:135 |

**Oordeel: HIAAT — Factuur generatie gebruikt `pickup_date`, terwijl rapportage en dagomzet `order_date` gebruiken.**

Dit is bewust: factuurperiodes zijn gebaseerd op wanneer een bestelling wordt opgehaald (pickup_date), niet wanneer die werd geplaatst (order_date). Dit is correct voor B2B facturatie (je factureert wat je hebt geleverd), maar het betekent wel dat er een mismatch kan zijn tussen rapportage-omzet en gefactureerde bedragen in dezelfde periode. Dit is acceptabel maar moet gedocumenteerd worden.

---

## Sectie 4: Boekhoudkoppeling

### 4.1 AccountingConfig Model

**Bestand:** `orders/models.py` (regels 1571-1623)

| Veld | Type | Beschrijving |
|------|------|-------------|
| `tenant` | OneToOneField | PROTECT |
| `provider` | CharField | moneybird/exact/snelstart |
| `is_active` | BooleanField | Bakker-gate |
| `credentials` | JSONField | OAuth tokens / API keys |
| `sync_frequency` | CharField | per_invoice/daily/weekly/monthly/off |
| `last_sync_at` | DateTimeField | Nullable |
| `last_error` | TextField | Laatste foutmelding |

**Dubbele gate:** `tenant.accounting_enabled` (MadeFlow admin) + `config.is_active` (bakker)

**Tenant velden** (`core/models.py`, regels 442-457):
- `accounting_enabled`: BooleanField, default False
- `accounting_export_format`: CharField, choices: snelstart/exact/moneybird, blank allowed

**Oordeel: KLOPT**

### 4.2 Sync Dispatcher

**Bestand:** `orders/services/accounting_sync.py` (regels 1-185)

**sync_invoice()** (regels 41-92):
1. Gate check: `tenant.accounting_enabled` + `config.is_active`
2. Idempotency: skip als `accounting_external_id` al gezet
3. Dispatch: moneybird→`push_invoice()`, exact→`push_invoice()`, snelstart→`push_booking()`
4. Success: `invoice.mark_synced(ext_id)` + AccountingSyncLog
5. Error: `mark_sync_failed()` + AccountingSyncLog met error_message

**sync_daily_revenue()** (regels 94-159):
- Zelfde patroon als sync_invoice
- Dispatch: alle providers → `push_daily_revenue()`

**retry_failed_syncs()** (regels 161-185):
- Alleen `accounting_sync_status="failed"` (niet failed_permanent)
- Telt retried/succeeded/failed

**Oordeel: KLOPT**

### 4.3 SnelStart Provider

**Bestand:** `orders/services/providers/snelstart.py` (regels 1-199)

**Auth:**
- `Ocp-Apim-Subscription-Key` + `Authorization: Bearer {token}`
- Bearer token auto-fetched via `/v2/token` met client_key
- Opgeslagen in `credentials`: `primary_key`, `bearer_token`, `client_key`

**push_booking()** (regels 87-130) — POST `/v2/verkoopboekingen`:
```json
{
    "datum": "YYYY-MM-DD",
    "omschrijving": "Factuur {invoice_number}",
    "boekingsregels": [{
        "omschrijving": "{product_name} ({invoice_number})",
        "bedrag": total_incl_vat,
        "btwBedrag": total_tax,
        "btwSoort": "0"/"1"/"2"
    }]
}
```

**BTW codes** (regels 23-33):
- `"0"` = Nultarief (0%)
- `"1"` = Hoog (21%)
- `"2"` = Laag (9%)

**push_daily_revenue()** (regels 132-184) — zelfde endpoint:
- Per categorie een boeking met bedrag (excl_vat + tax) en btwBedrag
- BTW soort berekend via ratio: <1% → "0", <15% → "2", anders → "1"

**Ontbrekend:**
- Geen `push_credit_note()` functie

**Vergelijking met SnelStart API verwachtingen:**

| Vereist | MadeFlow | Oordeel |
|---------|----------|---------|
| POST /v2/verkoopboekingen | Ja | KLOPT |
| datum (YYYY-MM-DD) | Ja | KLOPT |
| omschrijving | Ja | KLOPT |
| boekingsregels.bedrag | Ja (incl BTW) | KLOPT |
| boekingsregels.btwBedrag | Ja | KLOPT |
| boekingsregels.btwSoort (0/1/2) | Ja | KLOPT |
| Negatieve bedragen voor correcties | Ja (via correction DailyRevenue met negatieve waarden) | KLOPT |
| Credit notes | Nee — geen push_credit_note() | HIAAT |

**Oordeel: KLOPT voor boekingen, HIAAT voor credit notes**

### 4.4 Moneybird Provider

**Bestand:** `orders/services/providers/moneybird.py` (regels 1-313)

**Auth:** OAuth2 via `get_valid_token()`, base URL met `administration_id`

**push_contact()** (regels 84-112):
- Lookup op email, auto-create indien niet gevonden
- Vereist email (error als ontbreekt)

**push_invoice()** (regels 115-154) — POST `/sales_invoices.json`:
```json
{
    "sales_invoice": {
        "contact_id": "...",
        "reference": invoice_number,
        "invoice_date": "...",
        "due_date": "...",
        "currency": "EUR",
        "details_attributes": [{
            "description": product_name,
            "amount": quantity,
            "price": unit_price_excl_vat,
            "tax_rate_id": "..."
        }]
    }
}
```

**push_credit_note()** (regels 157-195): Ja, met `original_sales_invoice_id`

**push_daily_revenue()** (regels 198-299) — POST `/documents/general_journal_documents.json`:
- Vereist `credentials["ledger_accounts_mapping"]`
- Debit: totaal incl BTW op kas/debiteurenrekening
- Credit: per categorie excl BTW op omzetrekening
- Credit/Debit: BTW bedragen op BTW-rekening

**Vergelijking met Moneybird API verwachtingen:**

| Vereist | MadeFlow | Oordeel |
|---------|----------|---------|
| contact_id | Ja (auto-create) | KLOPT |
| Facturen via sales_invoices.json | Ja | KLOPT |
| Dagomzet via general_journal_documents.json | Ja | KLOPT |
| ledger_account_id per regel | Ja, via credentials mapping | KLOPT |
| Debit/credit entries | Ja (aparte kolommen) | KLOPT |
| tax_rate_id mapping | Ja, in credentials["tax_rates"] | KLOPT |

**HIAAT:** `credentials["tax_rates"]` en `credentials["ledger_accounts_mapping"]` moeten handmatig ingesteld worden — geen validatie bij sync-time of het aanwezig is.

**Oordeel: KLOPT, met voorwaarde dat credentials correct zijn ingesteld**

### 4.5 Exact Online Provider

**Bestand:** `orders/services/providers/exact.py` (regels 1-247)

**Auth:** OAuth2, base URL met `division`

**push_contact()** (regels 83-107): Lookup op email, auto-create

**push_invoice()** (regels 110-144) — POST `/salesentry/SalesEntries`:
```json
{
    "Customer": account_id,
    "YourRef": invoice_number,
    "InvoiceDate": "...",
    "DueDate": "...",
    "Currency": "EUR",
    "SalesEntryLines": [{
        "Description": product_name,
        "AmountFC": total_incl_vat,
        "VATAmountFC": total_tax
    }]
}
```

**push_credit_note()** (regels 147-153): Roept `push_invoice()` aan (Exact handelt negatie automatisch af)

**push_daily_revenue()** (regels 156-234) — POST `/generaljournalentry/GeneralJournalEntries`:
- Vereist `credentials["ledger_accounts_mapping"]`
- JournalCode: "90"
- AmountFC: positief = debit, negatief = credit
- Structuur: kas-debit + omzet-credits per categorie + BTW entries

**Vergelijking met Exact API verwachtingen:**

| Vereist | MadeFlow | Oordeel |
|---------|----------|---------|
| Customer GUID | Ja (via push_contact) | KLOPT |
| SalesEntries endpoint | Ja | KLOPT |
| GeneralJournalEntries endpoint | Ja | KLOPT |
| GLAccount GUID per regel | Ja, via credentials mapping | KLOPT |
| AmountFC signed amounts | Ja | KLOPT |
| JournalCode | Ja ("90") | KLOPT |

**Oordeel: KLOPT, met zelfde voorwaarde als Moneybird (credentials mapping)**

### 4.6 OAuth Token Refresh

**Bestand:** `orders/services/accounting_oauth.py` (regels 1-44)

**`get_valid_token()`** (regels 12-20): Checkt `expires_at - 60s`, retourneert cached of refreshed token.

**`refresh_token()`** (regels 23-28): **STUB — raises NotImplementedError**

**Oordeel: HIAAT — OAuth refresh niet geimplementeerd in accounting_oauth.py.** De implementatie zit vermoedelijk in provider-specifieke code of OAuth views, maar de centrale refresh functie is een stub. Dit kan token-expiratie crashes veroorzaken.

---

## Sectie 5: CSV Export

### 5.1 Rapportage CSV

**Bestand:** `orders/views/reports.py` — `reports_export_csv()` (regels 594-798)

**Header** (regels 605-611):
```
Rapportage MadeFlow
Bakkerij: {tenant.name}
Periode: {date_from} - {date_to}
Gegenereerd: {datetime}
```

**Kolommen per tab:**

| Tab | Kolommen |
|-----|---------|
| Product | Product, Aantal, Gem. prijs, Omzet excl BTW, Omzet incl BTW, % van totaal |
| Categorie | Productgroep, Aantal, Omzet excl BTW, Omzet incl BTW, % van totaal |
| Debiteuren | Klant, Totaal openstaand, 0-30d, 31-60d, 61-90d, 90+ |

**Totaalrij:** Ja, onderaan (regels 764-768)

**BTW-samenvatting:** Ja, apart blok na totaalrij (regels 770-792):
```
BTW-overzicht
Tarief | Omzet excl BTW | BTW bedrag
Laag (9%) | ... | ...
Hoog (21%) | ... | ...
Totaal | ... | ...
```

**BTW label conversie** (`_vat_label()`, regels 823-832):
```python
r == Decimal("0") → "Nultarief"
Decimal("0.08") <= r <= Decimal("0.10") → "Laag (9%)"
Decimal("0.20") <= r <= Decimal("0.22") → "Hoog (21%)"
else → f"{rate}"
```

Via `_normalize_tax_rate()` (regels 813-820) die rate naar fractie normaliseert (bijv. 9 → 0.09, 0.2100 → 0.21).

**Encoding:** UTF-8 met BOM (`b"\xef\xbb\xbf"`, regel 589)

**Oordeel: KLOPT** — BTW labeling bug uit commit 266f028a is gefixt (normalisatie handelt zowel 9/21 als 0.09/0.21 formaten af)

### 5.2 Boekhoudexport CSV

**Bestand:** `orders/services/accounting_csv_export.py` (regels 1-630)

**`generate_accounting_export()`** (regels 286-319):
1. On-the-fly dagomzet generatie: `generate_daily_revenue_range(tenant, date_from, date_to)`
2. Factuur filter: `sent_at__isnull=False` — **alleen verzonden facturen**
3. DailyRevenue filter: alle voor de periode
4. Dispatch: snelstart → `_generate_snelstart_combined_csv()`, exact → `_generate_exact_csv()`
5. **Moneybird: raises ValueError** ("geen CSV import mogelijk")

**SnelStart formaat** (`_generate_snelstart_combined_csv()`, regels 322-462):

| Kolom | Beschrijving | MadeFlow |
|-------|-------------|----------|
| Dagboek | Default "1300" | Ja |
| Boekingcode | Factuurnr of "DO{YYYYMMDD}-{loc_id}" | Ja |
| Volgnummer | Regelnummer (0+) | Ja |
| Datum | " d-mm-yyyy" (space voor 1-cijferige dag) | Ja |
| Boekstuk | Altijd leeg | Ja |
| Omschrijving | "{factuurnr} - {klantnaam}" | Ja |
| Grootboeknummer | Ledger account | Ja |
| Relatienummer | Klant ID of "0" voor dagomzet | Ja |
| Factuurnummer | Factuurnr of leeg | Ja |
| Debet | Bedrag of leeg | Ja |
| Credit | Bedrag of leeg | Ja |

**Encoding:** ISO-8859-1 (regel 462)
**Separator:** Puntkomma (regel 334)

**Vergelijking met Compad formaat van De Akkerkeuken:**
```
Dagboek;Boekingcode;Volgnummer;Datum;Boekstuk;Omschrijving;Grootboeknummer;Relatienummer;Factuurnummer;Debet;Credit
1300;202600139;0; 5-03-2026;;202600139 - En Famille;1300;3;202600139;180.00;;
```

| Aspect | Compad referentie | MadeFlow | Oordeel |
|--------|-------------------|----------|---------|
| Kolommen | 11 (zie boven) | 11 (identiek) | KLOPT |
| Separator | `;` | `;` | KLOPT |
| Datumformaat | " 5-03-2026" (space voor 1-cijferig) | " d-mm-yyyy" | KLOPT |
| Encoding | ISO-8859-1 | ISO-8859-1 | KLOPT |
| Structuur | Debet-regel + Credit-regels | Idem | KLOPT |

**Exact formaat** (`_generate_exact_csv()`, regels 465-566):
- Kolommen: Dagboekcode, Datum, Regelnummer, Grootboeknummer, Omschrijving, Debet, Credit, BTWCode
- Encoding: UTF-8
- Separator: Komma
- Dagboekcode: "VK" (facturen), "MEM" (dagomzet)
- Datumformaat: ISO (YYYY-MM-DD)

**Oordeel: KLOPT**

**Ledger account lookup** (`_get_ledger_for_line()`, regels 87-104):
- Zoekt Product op naam, dan eerste ProductCategory met ledger_category
- Fallback naar default
- **RISICO:** Product naam als lookup key is fragiel — hernoeming breekt mapping

### 5.3 Export Zonder API

**`accounting_export_format` op Tenant:** Ja, bestaat (core/models.py, regels 451-457)
- CharField, choices: snelstart/exact/moneybird, blank allowed
- **Onafhankelijk van AccountingConfig** — geen API credentials nodig

**Export flow** (`reports_accounting_export()`, reports.py regels 924-951):
1. Kijkt eerst naar `tenant.accounting_export_format`
2. Fallback: `AccountingConfig.provider` als `config.is_active`
3. Als geen format: error "Geen boekhoudpakket gekozen"
4. Als Moneybird: error "Moneybird ondersteunt geen CSV-import"
5. Anders: genereer en download CSV

**Wat ziet de bakker zonder API maar met format?**
- CSV export werkt gewoon — download knop functioneert
- Boekhoudkoppeling sectie (API) is verborgen als `accounting_enabled=False`
- Export sectie is altijd zichtbaar als format gekozen is

**Oordeel: KLOPT — CSV export en API koppeling zijn correct ontkoppeld**

---

## Sectie 6: Vergelijking met Documentatie

### 6.1 FEATURES.md

**Bestand:** `docs/reference/FEATURES.md`

| Feature | In docs? | Klopt met code? | Oordeel |
|---------|----------|-----------------|---------|
| Verzamelfactuur | Ja (regels 338-508) | Ja | KLOPT |
| Invoice scheduling (weekly/biweekly/monthly) | Ja | Ja | KLOPT |
| Credit notes | Ja | Ja | KLOPT |
| Rapportage 3 tabs | Ja (regels 511-535) | Ja | KLOPT |
| KPI tiles | Ja | Ja | KLOPT |
| Debiteuren aging | Ja | Ja | KLOPT |
| 3 providers (MB/Exact/SS) | Ja (regels 538-572) | Ja | KLOPT |
| Dubbele gate | Ja | Ja | KLOPT |
| Fire-and-forget sync | Ja | Ja | KLOPT |
| DailyRevenue per dag/locatie | Ja (regels 574-593) | Ja | KLOPT |
| Correctie-boekingen | Ja | Ja | KLOPT |
| CSV export per provider | Ja (regels 597-623) | Ja | KLOPT |
| Moneybird geen CSV | Ja | Ja (error bij poging) | KLOPT |

**Hiaat in docs:**
- ProductCategory.ledger_category staat als "voorbereiding" maar is functioneel in gebruik → **docs update nodig**

### 6.2 SYSTEM.md

**Bestand:** `docs/reference/SYSTEM.md`

| Aspect | In docs? | Klopt? | Oordeel |
|--------|----------|--------|---------|
| Invoice model | Ja | Ja | KLOPT |
| AccountingConfig model | Ja | Ja | KLOPT |
| AccountingSyncLog model | Ja (als FK Invoice) | Code heeft FK Invoice + FK DailyRevenue | HIAAT (docs onvolledig) |
| DailyRevenue model | Ja | Ja | KLOPT |
| Services | Ja | Ja | KLOPT |
| URLs | Ja | Ja | KLOPT |

### 6.3 OPERATIONS.md

**Bestand:** `docs/reference/OPERATIONS.md`

| Cron | Docs | Code | Oordeel |
|------|------|------|---------|
| `generate_invoices` 06:00 | Ja | Ja | KLOPT |
| `retry_accounting_syncs` 22:00 | Ja | Ja | KLOPT |
| `generate_daily_revenue` 22:30 | Ja | Ja | KLOPT |

Management commands gedocumenteerd met `--dry-run`, `--tenant`, `--date` flags.

**Oordeel: KLOPT**

---

## Sectie 7: Bekende Bugs en Hiaten

| # | Type | Locatie | Beschrijving | Ernst |
|---|------|---------|-------------|-------|
| 1 | HIAAT | `accounting_oauth.py:23-28` | `refresh_token()` is een stub (raises NotImplementedError). OAuth token refresh voor Moneybird/Exact niet centraal geïmplementeerd. | HOOG |
| 2 | HIAAT | `snelstart.py` | Geen `push_credit_note()` functie. Credit notes worden niet naar SnelStart gesyncet. Alleen boekingen. | MIDDEL |
| 3 | HIAAT | `accounting_sync.py:51-52` | `sync_invoice()` checkt niet op `sent_at` — kan draft facturen syncen als direct aangeroepen (in praktijk wordt sync alleen getriggerd door email send, dus risico is laag). | LAAG |
| 4 | HIAAT | `moneybird.py:205-210` / `exact.py:163-168` | `ledger_accounts_mapping` in credentials wordt niet gevalideerd bij sync-time. Ontbrekende mapping crasht de sync. | MIDDEL |
| 5 | HIAAT | `accounting_csv_export.py:87-104` | Ledger account lookup via product naam (string match). Product hernoemen breekt de mapping in CSV export. | MIDDEL |
| 6 | INFO | `generate_invoices.py:135` vs `reports.py:89` | Factuur generatie filtert op `pickup_date`, rapportage op `order_date`. Bewust verschil (leverdatum vs besteldatum) maar niet gedocumenteerd. | LAAG |
| 7 | HIAAT | `docs/reference/SYSTEM.md` | AccountingSyncLog gedocumenteerd als FK Invoice only, maar code heeft ook FK DailyRevenue. | LAAG |
| 8 | HIAAT | `docs/reference/FEATURES.md` | ProductCategory.ledger_category staat als "voorbereiding" maar is actief in gebruik door dagomzet en CSV export. | LAAG |
| 9 | HIAAT | `templates/settings/_tab_facturatie.html` | Moneybird staat als optie in `accounting_export_format` dropdown, maar CSV export geeft error. UX verwarrend. | LAAG |
| 10 | HIAAT | `accounting_sync.py:90-91` | Generic Exception wordt gelogd maar maakt GEEN AccountingSyncLog entry aan (alleen AccountingSyncError wel). | LAAG |

---

## Sectie 8: Database Queries (uit te voeren door de productowner)

Voer deze queries uit in de Django shell (`python manage.py shell`) om de audit te verifiëren tegen productiedata:

```python
# === 1. OrderLine.tax_rate waarden ===
from orders.models import OrderLine
print("tax_rate waarden:", list(
    OrderLine.objects.filter(order__tenant_id=6)
    .values_list('tax_rate', flat=True).distinct()
))

# === 2. Order.payment_method verdeling ===
from orders.models import Order
from django.db.models import Count
for r in Order.objects.filter(tenant_id=6).values('payment_method').annotate(c=Count('id')):
    print(f"  payment_method {r['payment_method']}: {r['c']}")

# === 3. ProductCategory.ledger_category waarden ===
from products.models import ProductCategory
for pc in ProductCategory.objects.filter(tenant_id=6):
    print(f"  Category '{pc.name}': ledger_category='{pc.ledger_category}'")

# === 4. DailyRevenue records ===
from orders.models import DailyRevenue
for dr in DailyRevenue.objects.filter(tenant_id=6):
    print(f"  DR {dr.date} loc={dr.location} orders={dr.order_count} total={dr.total_incl_vat} sync={dr.accounting_sync_status}")
    print(f"    category_breakdown: {dr.category_breakdown}")
    print(f"    vat_breakdown: {dr.vat_breakdown}")

# === 5. Invoice records (eerste 5) ===
from orders.models import Invoice
for inv in Invoice.objects.filter(tenant_id=6)[:5]:
    print(f"  Invoice {inv.invoice_number} date={inv.invoice_date} sent={inv.sent_at} sync={inv.accounting_sync_status} total={inv.total_incl_vat}")

# === 6. AccountingConfig ===
from orders.models import AccountingConfig
from core.models import Tenant
try:
    t = Tenant.objects.get(pk=6)
    config = t.accounting_config
    print(f"  Provider: {config.provider}")
    print(f"  Active: {config.is_active}")
    print(f"  Sync freq: {config.sync_frequency}")
    print(f"  Credentials keys: {list((config.credentials or {}).keys())}")
except Exception as e:
    print(f"  Geen config: {e}")

# === 7. Tenant accounting velden ===
print(f"  accounting_enabled: {t.accounting_enabled}")
print(f"  accounting_export_format: {getattr(t, 'accounting_export_format', 'VELD BESTAAT NIET')}")
```

---

## Samenvatting

### Top 5 Issues (gerangschikt op ernst)

1. **HOOG — OAuth refresh_token() stub** (`accounting_oauth.py:23`): Token expiratie crasht Moneybird/Exact sync. Risico: na ~1 uur stopt sync. Waarschijnlijk opgelost in provider-specifieke code of OAuth views, maar centrale functie mist.

2. **MIDDEL — SnelStart credit notes niet gesyncet** (`snelstart.py`): Factuurcorrecties (credit notes) worden niet naar SnelStart gestuurd. Dagomzet correcties werken wel (via negatieve boekingsregels).

3. **MIDDEL — Ledger mapping niet gevalideerd** (`moneybird.py:205`, `exact.py:163`): Ontbrekende `ledger_accounts_mapping` in credentials crasht de sync zonder duidelijke foutmelding vooraf. Zou bij connect-time gevalideerd moeten worden.

4. **MIDDEL — CSV ledger lookup via productnaam** (`accounting_csv_export.py:87`): Product hernoemen breekt de grootboek-toewijzing in CSV export. Zou via product ID moeten lopen.

5. **LAAG — Documentatie achterloopt** (FEATURES.md, SYSTEM.md): ProductCategory.ledger_category als "voorbereiding" terwijl het functioneel is; AccountingSyncLog FK beschrijving onvolledig.

### Ontbrekende Functionaliteit

- SnelStart: credit note sync
- Centrale OAuth token refresh implementatie
- Ledger mapping validatie bij connect
- CSV export: ledger lookup via ID i.p.v. productnaam
- Moneybird uit `accounting_export_format` dropdown verwijderen (of disabled tonen)

### Aanbevelingen voor Volgende Stap

1. **Verifieer OAuth flow**: Check of token refresh elders geïmplementeerd is (OAuth callback views). Als niet: implementeer refresh voor Moneybird en Exact.
2. **SnelStart credit notes**: Implementeer `push_credit_note()` of documenteer dat correcties via negatieve dagomzet-boekingen lopen.
3. **Productiedata check**: Draai de queries uit sectie 8 om te verifiëren dat ledger_category waarden correct zijn ingesteld en DailyRevenue records kloppen.
4. **Docs update**: Werk FEATURES.md en SYSTEM.md bij met actuele status.
5. **Moneybird UX**: Verwijder Moneybird uit export format dropdown of toon uitleg waarom het niet werkt.
