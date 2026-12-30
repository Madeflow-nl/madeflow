# Order Split — Invarianten & Gedragsregels

## Wat is een split?

Een order-split verdeelt één bestelling in meerdere deelbestellingen (kinderen).
De oorspronkelijke bestelling (parent) blijft bestaan als audit trail.

## Datamodel na split

```
Parent order
├── is_split_parent = True
├── total, total_tax = originele bedragen (NIET bijgewerkt)
├── lines = originele orderregels (NIET verwijderd)
├── status = ongewijzigd
├── statushistorie = krijgt een audit-marker (OrderStatusLog, via="split",
│                    old_status == new_status, geen statusovergang)
│
├── Child 1 (split_parent → parent)
│   ├── lines = proportioneel verdeeld
│   └── total = proportioneel deel van parent (rest-correctie op laatste child)
│
└── Child 2 (split_parent → parent)
    ├── lines = proportioneel verdeeld
    └── total = proportioneel deel van parent (rest-correctie op laatste child)
```

## Invarianten

### 1. Split parents zijn DOOD voor de business logic

Na een split is de parent ALLEEN nog een audit trail. De parent:

- Wordt NIET meegeteld in omzet (dashboard, dagomzet, boekhouding) — **behalve de
  revenue-carve-out hieronder**
- Wordt NIET meegeteld in productie
- Kan NIET gefactureerd worden
- Kan NIET bewerkt worden (geen regels toevoegen/wijzigen)
- Kan NIET opnieuw gesplitst worden
- Verschijnt NIET in orderlijsten

#### Revenue-carve-out: een BETAALDE split-parent blijft de omzet-drager

De regel "niet meegeteld in omzet" kent één uitzondering, en alléén voor de **dagomzet**
(`generate_daily_revenue` + de integrity-mirror). Wanneer een **betaalde** bestelling
gesplitst wordt, erven de kinderen de betaalwerkelijkheid van de moeder en krijgen ze
`paid_via_split_parent=True` (zie `docs/features/split-child-betaald-status.md`). De kinderen
dragen de omzet dan **bewust NIET**. Om de echte betaling precies één keer te boeken:

- De **betaalde split-parent blijft de omzet-drager** — hij houdt de echte betaling
  (`mollie`/`contant`/`pin`) en matcht het bestaande dagomzet-pad al. Door het
  `daily_revenue__isnull`-filter telt hij gegarandeerd **precies 1×, timing-onafhankelijk**
  (split vóór óf ná de nachtrun maakt niet uit).
- De dagomzet sluit voortaan de **`paid_via_split_parent`-kinderen** uit, i.p.v. de betaalde
  parent. Zo telt de €10 nooit dubbel en valt een same-day-split niet meer in een omzet-gat.

Dit is een **smalle** uitzondering: het geldt enkel voor de dagomzet en enkel voor de
**betaalde** parent met zijn `paid_via_split_parent`-kinderen. Een onbetaalde split-parent
blijft volledig dood; alle andere invarianten hieronder (orphan-check, total-mismatch,
edit-block, factuur-guard, productie, lijst-verbergen) blijven ongewijzigd. Niet álle
split-parents tellen weer mee — alleen de betaalde, met de kinderen-carve-out.

> ⚠️ **Operator-waarschuwing — 3 legacy Korenschoof-datums NIET blind herberekenen.**
> De carve-out leunt erop dat betaalde split-kinderen de vlag `paid_via_split_parent=True`
> dragen. Drie Korenschoof-splits zijn vóór die vlag bestond met óudere code gemaakt; hun kinderen
> hebben `payment_method="mollie"` **zonder** de vlag. Een dagomzet-**herberekening** van die
> datums zou ná deze wijziging zowel de parent (nu drager) als de vlag-loze kinderen selecteren
> → **dubbeltelling**. Empirisch vastgesteld op prod (2026-06-14, read-only):
>
> | Parent | Datum | €X nu geboekt op |
> |---|---|---|
> | KRS-2026-0086 (kinderen 0128/0129) | 2026-04-27 | parent (DR 565) |
> | KRS-2026-0198 (kinderen 0209/0210) | 2026-05-13 | parent (DR 588) |
> | KRS-2026-0236 (kinderen 0237/0238) | 2026-05-17 | kinderen (DR 593) |
>
> Vooruit treedt dit niet op (de split-service zet de vlag, COMMIT_5). Vóór élke
> dagomzet-herberekening van een Korenschoof-datum **vóór 2026-06-08** eerst de vlag op de betreffende
> kinderen zetten (handmatig, met de hand goedzetten — bewust geen backfill-script). De andere
> splits (cod-splits 0011/0185 en het vlag-correcte 0382) zijn veilig.
>
> **Status 2026-06-27:** de vlag is gezet op de kinderen van **0086** (0128/0129) en **0198**
> (0209/0210) - die datums zijn nu veilig te herberekenen. **0236** is het omgekeerde geval
> (kinderen 0237/0238 dragen de dagomzet, parent niet); daar is niets gewijzigd. De
> orphan-check sluit dat inverse-geval voortaan uit, dus het kleurt het integriteits-rapport
> niet meer rood. Een herberekening van 17-05 blijft riskant (parent zou dan meetellen) - niet
> doen zonder eerst de omzet handmatig naar de parent te verleggen.

### 2. Kinderen zijn zelfstandige orders

Na een split zijn de kinderen volledig onafhankelijk:

- Eigen status-lifecycle (onafhankelijk van parent en siblings)
- Eigen totalen: bij de split een proportioneel deel van het parent-totaal (`sum(children) == parent`, rest-correctie op de laatste child); daarna onafhankelijk bewerkbaar
- Kunnen WEL bewerkt worden (regels toevoegen/wijzigen)
- Worden WEL meegeteld in omzet, productie, etc.
- Kunnen WEL gefactureerd worden

### 3. Parent total ≠ sum(children) is acceptabel

Na het toevoegen van producten aan een child klopt de som niet meer.
Dat is by design: de parent is bevroren op het moment van de split.

## Queryset-regels

Elke queryset die orders telt, somt, of verwerkt MOET split parents uitsluiten:

```python
.exclude(is_split_parent=True)
```

Dit geldt voor:

- **Omzetberekeningen** — dagomzet, dashboard, rapportages
- **Productieplanning** — orderhoeveelheden
- **Facturatie** — factuur aanmaken
- **Integriteitscontroles** — orphan check, total mismatch
- **Exports** — CSV, boekhoudkoppelingen (Snelstart, Moneybird, Exact)

De ENIGE uitzondering is de order-detail view (voor audit trail navigatie).

### Downstream veiligheid

De boekhoudkoppelingen (Snelstart, Moneybird, Exact, CSV) zijn downstream van
dagomzet en facturatie. Als die bronnen correct filteren, is de rest automatisch veilig:

```
generate_daily_revenue()  ──→  sync_daily_revenue()  ──→  Snelstart/Moneybird/Exact
                                                      ──→  CSV export
create_invoice_for_orders() ──→  sync_invoice()       ──→  Snelstart/Moneybird/Exact
```

## Wanneer mag gesplitst worden?

Alleen orders met status `pending` of `processing`.
Orders die al geleverd, geannuleerd, of terugbetaald zijn kunnen niet gesplitst worden.

## Notificaties

Split-kinderen krijgen dezelfde status als de parent op moment van split.
Ze doorlopen NIET opnieuw de `pending → processing` transitie,
dus er worden geen dubbele bevestigingsmails verstuurd.

## Waar zijn de excludes geïmplementeerd?

| Bestand | Functie | Reden |
|---------|---------|-------|
| `production/services/_production.py` | `get_order_quantities()` | Voorkom dubbele productie |
| `products/services/capacity_counting.py` | `_sum_quantity()`, `aggregate_ordered_per_root()`, `aggregate_ordered_per_root_per_date()` | Voorkom dubbele telling in de dag-, week- en periodeplafonds (filter `order__is_split_parent=False`) |
| `products/services/dough_layer.py` | `_consumed_grams()`, `_bulk_consumed_grams()` | Voorkom dubbel deegverbruik uit de deegpot |
| `products/services/dough_allocation.py` | `_sold_per_product()` | Voorkom een dubbel vak in de verdelingshistorie van de pot |
| `orders/views/dashboard.py` | `_get_revenue_for_week()` | Voorkom dubbele omzet in KPI |
| `orders/views/dashboard.py` | `_get_order_count_for_week()` | Voorkom dubbele telling in KPI |
| `orders/views/dashboard.py` | `_get_product_count()` | Voorkom dubbele productentelling |
| `orders/services/daily_revenue.py` | `generate_daily_revenue()` | Voorkom dubbele dagomzet → boekhouding. **Revenue-carve-out**: een *betaalde* split-parent blijft de drager (niet uitgesloten); de `paid_via_split_parent`-kinderen worden uitgesloten. |
| `orders/services/invoice_service.py` | `create_invoice_for_orders()` via `_reject_split_orders()` | Guard: weiger split parents, en weiger een kind dat via de moeder is betaald (`paid_via_split_parent`): de moeder draagt de omzet al, een eigen factuur zou die dubbel tellen. Geldt voor elke weg naar een factuur (knop, klantscherm, verzamelfactuur, retour, automatische factuur); de kassa had deze weigering al |
| `orders/services/integrity.py` | `_check_orphan_order()` | Split parents zijn geen orphans |
| `orders/services/integrity.py` | `_check_order_total_mismatch()` | Split parents hebben stale totals |
| `orders/views/order_api.py` | `api_add_order_line()` | Blokkeer bewerken van parent |
| `orders/views/order_api.py` | `api_update_order_lines()` | Blokkeer bewerken van parent |
| `orders/services/order_query_service.py` | `_apply_split_parent_filter()` | Verberg parent uit lijsten |
| `orders/services/order_split.py` | `validate_split_allocation()` | Alleen pending/processing |
| `orders/services/order_edit.py` | `can_edit()`, `can_edit_lines()` | Weiger bewerken van een parent; anders geeft de eigen-bijdrage-aftrek ruimte terug die de tellingen al weglieten (fail-open op dag-, week-, periode- en deegpot-limiet) |
| `orders/api/order_edit_serializers.py` | `_weiger_split_parent()` | Buitendeur van het klant-pad, nette 400 |

### Integrity-mirror van de revenue-carve-out

De dagomzet-selectie heeft een spiegel in `orders/services/integrity.py`. Twee functies dáár
volgen dezelfde geld-binnen-dag-logica en moeten dus dezelfde carve-out kennen (geregeld in
COMMIT_4 van het split-betaald-plan):

- `_check_orphan_order()` mirrort de dagomzet-query (dezelfde `mollie`/`cod`/`contant`/`pin`-
  paden + `daily_revenue__isnull`). Omdat een **betaalde** split-parent voortaan wél een
  `DailyRevenue` hoort te hebben, mag deze check hem niet langer blind als "geen orphan"
  wegfilteren; de carve-out spiegelt de drager-keuze uit `generate_daily_revenue()`.
- `_check_not_paid_orphan()` telt een `paid_via_split_parent`-kind **niet** als onbetaald —
  het kind is via de moeder afgerekend en heeft bewust geen eigen Payment-record.

De overige excludes in deze tabel gaan **niet** over omzet en blijven ongewijzigd: de
total-mismatch-check (`_check_order_total_mismatch`, stale totals), de edit-blocks
(`api_add_order_line`/`api_update_order_lines`) en de lijst-/productie-/factuur-excludes.
