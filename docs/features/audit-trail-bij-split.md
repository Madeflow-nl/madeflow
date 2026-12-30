# Feature: Audit-trail bij order-split

## Wat

Wanneer een bakker een bestelling splitst in deelorders, verschijnt dat als één
regel in de gewone order-tijdlijn ("Statushistorie") op de order-detailpagina:

> Gesplitst in 2 deelorders: #KRS-2026-0457, #KRS-2026-0458

met de naam van de medewerker en het tijdstip. De parent-order verandert NIET
van status; dit is een audit-marker, geen statusovergang.

## Waarom

De split werd al gelogd in een aparte "Splitslogs"-kaart (`SplitOperationLog`),
maar niet in de chronologische tijdlijn waar alle andere gebeurtenissen op
staan. Met deze marker zie je de volledige geschiedenis van een order, inclusief
de splitsing, in één doorlopende tijdlijn.

## Waar de code leeft

- **Helper**: `orders/services/order_status.py` -> `log_order_split(order, child_orders, actor=None)`.
  Schrijft een `OrderStatusLog` met `via="split"`, `old_status == new_status`
  (de huidige status, want geen overgang), en de reason-tekst. Bewust GEEN
  transitie-validatie, `order.save()` of side-effects (mails); daarvoor is
  `OrderStatusService.transition()` bedoeld.
- **Aanroep**: `orders/services/order_split.py` -> `OrderSplitService.execute_split`,
  net na het markeren van de split als `COMPLETED`, in een eigen `try/except`
  zodat een gefaalde audit-regel de geslaagde split nooit terugdraait.
- **Weergave**: `templates/orders/detail/_status_logs.html`. De `via="split"`-tak
  toont de reason-tekst in plaats van de "oud -> nieuw"-statuspijl.

## Hoe testen

`orders/tests_split_audit.py` (subclass van `SplitDownstreamTestBase`):

- `test_split_writes_status_log_marker` - na een split precies één extra
  `OrderStatusLog` met `via="split"`, juiste actor en reason-tekst met
  deelorder-nummers.
- `test_split_does_not_change_parent_status` - parent-status ongewijzigd,
  marker heeft `old_status == new_status`.
- `test_split_log_scoped_to_tenant` - de marker hangt aan de order van de
  eigen tenant; een tweede tenant krijgt 0 split-logs.
- `test_split_log_renders_in_timeline_without_arrow` - de partial toont
  "Gesplitst in N deelorders" zonder het "->"-pijltje.

Draaien: `python manage.py test orders.tests_split_audit --settings=bakery_backoffice.settings.test --keepdb -v0`

## Niet doen

- `parent.notes` NIET muteren: dat is het klant-zichtbare "Opmerking"-veld dat
  in bevestigingsmails komt (`notifications/context/_helpers.py`).
- `OrderStatusService.transition()` NIET hergebruiken: dat valideert de
  transitie, wijzigt `order.status` en triggert mails.
- `SplitOperationLog` blijft staan als diepere audit; niet vervangen.
