# Kassa: afhaal-order-regels wijzigen aan de balie

## Wat

Een klant staat aan de balie voor een klaarstaande afhaal-order en wil toch iets
anders: een brood minder, een ander aantal, of een regel eraf. De kassamedewerker
corrigeert de regels van die order ter plekke (aantal omhoog/omlaag, regel
verwijderen) zonder de backoffice te openen. Een regel erbij loopt via de
bestaande "+ Extra artikelen"-upsell. De geld-afhandeling (bijbetalen of contant
terug) is een aparte stap (COMMIT_4); deze laag muteert alleen de regels.

## Waarom

Vervolg op het read-only inhoud-lijstje (COMMIT_2, de "bekijken"-vraag van de productowner).
Aan de balie wil je een laatste correctie kunnen doen als de klant van gedachten
verandert. De klant-zelf-edit-flow kan dit niet: die is `IsOrderOwner`-gated en
dwingt de bestel-cutoff af, terwijl een afhaal-order vandaag opgehaald wordt
(cutoff allang verstreken). De balie heeft een eigen, cutoff-vrij pad nodig.

## Waar leeft de code

**Code-compleet** (COMMIT_1 t/m 6): backend (payload + edit + contant terug +
dagomzet-correctie) + frontend (bewerkbaar lijstje) + docs. Open = deploy-test +
E2E (Alpine-interactie) + merge naar main.

### Hergebruik, geen nieuwe engine

De regel-mutatie loopt via de BESTAANDE `OrderEditService.update_order_lines`
(`orders/services/order_edit.py`). Die methode:

- werkt met `{line_id, quantity, price}` en vervangt de complete set: regels die
  niet in de lijst staan worden verwijderd (= "regel eraf" door weglaten);
- gebruikt `can_edit_lines` (NIET `can_edit`), en dat predicate is **cutoff-vrij
  van ontwerp** (balie-pad): `processing`/`ready_pickup`/`pending` blijven
  bewerkbaar na de cutoff; geblokkeerd blijven `delivered`/`cancelled`/`refunded`,
  een lopende Mollie-bijbetaling, en `completed` (tenzij on_account zonder
  factuur);
- schrijft de audit (`log_order_line_quantity_changed` / `log_order_line_removed`)
  en herberekent het ordertotaal (`recalculate_totals`, gepersisteerd).

We worden een TWEEDE consumer van die service; de klant-`OrderEditViewSet` en
`update_order_lines_for_customer` blijven ongemoeid.

### Buitendeur (input-laag)

- `kassa/serializers.py::PickupEditLinesSerializer` - `{order_id, lines:[{line_id,
  quantity>=1}]}`, `allow_empty=False` (lege-order-blok). `validate_order_id`
  scope't tenant + `fulfilment_type="pickup"` en eist `can_edit_lines`. GEEN
  price-veld (de balie wijzigt aantal/verwijdert, niet de prijs).

### Service-wrapper

- `kassa/services/afhaal_edit.py::update_pickup_order_lines` - fail-closed
  vangnet (ADR-0002 regel 2): tenant-scoped afhaal-order, minstens 1 regel, elke
  `line_id` hoort bij de order. Bouwt de `updates` met de stored
  `unit_price_incl_vat` per behouden regel en roept `update_order_lines`
  (`actor_type=ActorType.STAFF`). Returnt het kaart-refresh-contract:
  `{order_id, new_total, openstaand_saldo, lines:[...]}` (regel-shape gelijk aan
  de `order_list_api`-payload uit COMMIT_1). `AfhaalEditError` voor
  staat-conflicten.

### View + mount

- `kassa/views_afhaal_edit.py::pickup_edit_lines` - cashier-gated
  (`@login_required` + `@role_required(ROLE_CASHIER)`, NIET `IsOrderOwner`),
  POST, bindt de serializer (geen `request.data.get()`). Staat-conflict
  (`AfhaalEditError`/`OrderEditNotAllowed`) -> 409, ongeldige invoer -> 400.
- Mount: `kassa/urls.py` -> `path("api/pickup/edit-lines/", ...)`.

### Geld: netto eindafrekening (COMMIT_4a)

Na een verlaging is `saldo = nieuw_totaal - betaald`. Positief = bijbetalen
(bestaand settle-pad), nul = niets, **negatief = contant terug** (nieuw). De
negatieve kant ontstaat alleen bij een **vooruitbetaalde (Mollie)** order die
onder het betaalde bedrag verlaagd wordt (cod/onbetaald komt nooit negatief).

- Saldo-bron (server-leidend, additief, lezen alleen): `Order.amount_refunded`
  (som van voltooide `Refund`-records) + `Order.refund_due`
  (`max(0, (betaald - teruggestort of onderweg) - totaal)`). Sinds 23 nov 2026 telt
  `refund_due` ook een terugstorting mee die nog loopt (`Order.amount_refund_reserved`:
  alles behalve mislukt en geannuleerd). Een Mollie-terugstorting staat uren tot dagen op
  "in behandeling"; tot dan bood de kassa hetzelfde bedrag nog eens contant aan. Sinds 22 nov 2026 rekent ook
  `Order.payment_difference` (pakbon- en statustekst) een contant-terug mee via
  `Order.verschil_teruggegeven`, zodat "terug te geven" verdwijnt na de contante terugbetaling. De bestaande
  `amount_paid`/`outstanding_balance` blijven onaangeroerd. `order_list_api`
  levert het veld `terug_saldo` (geprefetcht via `payments__refunds`, geen N+1).
- Buitendeur: `kassa/serializers.py::PickupRefundSerializer`
  (`{order_id, expected_refund, idempotency_key}`) - cross-field fail-closed:
  `expected_refund == server refund_due` (nooit een client-bedrag vertrouwen).
- Service: `kassa/services/afhaal_edit.py::record_pickup_cash_refund` - onder
  `select_for_update`, idempotent (`idempotency_key` in `Refund.metadata`), legt
  het bedrag vast als `Refund`-record op de betaalde Payment
  (`mollie_refund_id=None`, status refunded) - **contant uit de la, geen
  Mollie-call**. Audit via `log_kassa_cash_refund`. Saldo zakt naar 0. De verse
  order-re-fetch aan het eind is `for_tenant`-gescoped (defense-in-depth, geen
  unscoped `Order.objects.get` - bewaakt door de tenant-scoping-gate).
- Endpoint: `kassa/views_afhaal_edit.py::pickup_refund` ->
  `POST /api/pickup/refund/` (cashier-gated). Mismatch -> 400, staat-conflict
  (`refund_due <= 0`, al verrekend) -> 409.
### Dagomzet-correctie bij een verlaging (COMMIT_4b)

`update_pickup_order_lines` snapshot de regels vóór de mutatie en boekt, in
dezelfde transactie, het **netto regel-verschil** in de dagomzet. Hergebruikt de
bestaande, teken-agnostische delta-correctie via de alias
`orders/services/daily_revenue_correction.py::handle_order_lines_changed_for_daily_revenue`
(= `handle_order_lines_added_for_daily_revenue`): `_create_upsell_correction`
rekent `delta_excl = should - booked` (negatief bij een verlaging) en boekt een
negatieve correctie-`DailyRevenue`; voor een nog-niet-gesyncte dagomzet
herberekent `_recalculate_daily_revenue_with_orders` puur uit de huidige stand.
Idempotent via de `correction_order`-guard. `_line_deltas` (in `afhaal_edit.py`)
bouwt signed delta-`OrderLine`-kopieën, inclusief verwijderde regels (negatief).

- Order niet in een dagomzet (cod / nog niet voltooid) -> no-op (de cron boekt de
  al-verlaagde regels vanzelf).
- Gesynct vooruitbetaald -> negatieve correctie; geen dubbeltelling.

### Frontend (COMMIT_5)

`templates/kassa/afhalen.html` + `static/js/kassa/afhalen.js` + `cluster_b.css`.
Het inhoud-lijstje is bewerkbaar: per regel een stepper (`incLine`/`decLine`) +
verwijder (`removeLine`) die optimistisch lokaal muteren en gedebounced (350ms)
naar `/api/pickup/edit-lines/` POSTen - de respons is leidend (ververst regels,
totaal, `openstaand_saldo`, `terug_saldo`). Live "Nieuw totaal" met het oude
bedrag doorgestreept (`_origTotal`). Bij `terug_saldo > 0` een "Contant terug"-
paneel -> `confirmRefund` POST `/api/pickup/refund/`. De `lines`-payload draagt
`id` (zodat de stepper `line_id` kan terugsturen) en `image_url`
(`line.product.image.url`, leeg zonder foto) zodat het lijstje de product-thumbnail
toont net als het mandje (`<img>` met placeholder-fallback). `afhalen.js` target
Safari 14 (handmatige UUID, geen `crypto.randomUUID`).

### Read-side (COMMIT_6)

Geen aparte read-side-code nodig: bon/receipt (`orders/services/receipt.py`),
pakbon (`orders/pdf/packing_slip_reportlab.py`) en factuur
(`orders/services/invoice_service.py`) lezen allemaal uit `order.lines` + het
herberekende ordertotaal - de enige bron die `update_order_lines` muteert
(`recalculate_totals`, gepersisteerd). De dagomzet corrigeert via 4b. Editen is
geblokkeerd zodra de order terminal/gefactureerd is (`can_edit_lines`), dus een
al-verstuurde factuur kan niet stilletjes uiteenlopen. Inherent consistent.

## Hoe testen

- `kassa/tests_afhaal_edit.py` - service-wrapper (verlagen/verwijderen/verhogen,
  lege-order-blok, onbekende regel, niet-bewerkbare status), tenant-isolatie
  (TwoTenantTestCase), endpoint (happy + cutoff-exempt vandaag, lege-order -> 400,
  niet-bewerkbaar -> 400, niet-cashier -> 403).
- `kassa/tests_serializers.py::PickupEditLinesSerializerTests` (+ tenant) -
  buitendeur-validatie.
- `kassa/tests_services_afhaal_edit.py::PickupCashRefundServiceTests` +
  `PickupRefundSerializerTests` - contant terug: refund_due-property, vastleggen +
  saldo naar 0, dubbel-tik idempotent, mismatch/niets-terug geblokkeerd, onbetaald
  geen terug-kant. Endpoint-happy + mismatch in `PickupEditViewTests`.
- Draai: `python manage.py test kassa orders payments --keepdb -v0`.

## Niet doen

- Geen Mollie-refund of creditnota (v1 = contant terug aan de balie).
- De `amount_paid`/`outstanding_balance`-properties NIET wijzigen voor de
  terug-kant - de nieuwe `amount_refunded`/`refund_due` staan ernaast.
- De klant-edit-flow (`OrderEditViewSet`, `update_order_lines_for_customer`) of de
  `OrderLineUpdateSerializer` raken - die zijn product_id-gebaseerd en
  cutoff-bewaakt en horen bij de klant.
- Een eigen regel-delete/update-logica schrijven - `update_order_lines` is de bron.
- Lege order toestaan (minstens 1 regel; annuleren is een aparte actie).
- `IsOrderOwner` gebruiken (de cashier is niet de eigenaar) - rol + tenant-scope.
