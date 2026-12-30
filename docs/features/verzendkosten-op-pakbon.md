# Verzendkosten op de pakbon

## Wat

Op de pakbon wordt de verzendkosten-regel weggelaten wanneer het bedrag 0,00 is, en getoond zodra er wel verzendkosten zijn (bijvoorbeeld 4,95). Verzendkosten is in MadeFlow geen apart veld maar een `Product` met de vlag `is_shipping_fee=True`, dat als gewone `OrderLine` op de order staat.

## Waarom

Een "Verzendkosten 0,00"-regel op een afhaalorder of een gratis bezorging is zinloos en verwarrend voor wie de order inpakt. De factuur deed dit al goed (filtert de verzendkosten-regel en toont een aparte totaalregel alleen bij een bedrag > 0). De pakbon liep achter en toonde de regel altijd. Deze feature trekt de pakbon gelijk met de factuur.

## Waar de code leeft

- `orders/packing_slip_context.py`:
  - `drop_zero_shipping_lines(order_lines)`: pure helper die regels met `is_shipping_fee=True` en regelbedrag 0,00 weglaat (een nieuwe lijst teruggeeft, muteert de input niet).
  - `build_packing_slip_context(...)`: past de filter centraal toe en herleidt daarna `total_quantity` en `total_amount` uit de gefilterde lijst. De meegegeven totaal-parameters worden dus overschreven (alle callers berekenen ze vooraf uit de ongefilterde lijst).

Deze ene plek dekt beide pakbon-renderers (`orders/pdf/packing_slip_reportlab.py` en `_v2.py`, die `order_lines` uit de context lezen) en de vergelijkings-management-command, zonder die call-sites aan te raken.

## Detectie en afronding

- Een regel telt als "verzendkosten 0,00" als `line.product.is_shipping_fee` waar is en `line.display_total_incl_vat == 0`.
- Het totaalbedrag wordt herleid via `OrderLine.display_total_incl_vat` (`stukprijs incl x aantal`), exact de bedragen die de renderer per regel afdrukt, zodat het eindtotaal optelt tot wat er op de regels staat - ook bij split-deelorders, waar de per-tarief BTW-afronding `total_price + total_tax` een cent van `stukprijs x aantal` laat afwijken. De factuur/het ordertotaal blijft leidend voor de boeken en mag door die afronding een cent verschillen; een pakbon klopt met zichzelf.

## Hoe testen

`orders/tests_packing_slip_shipping_filter.py`, klasse `PackingSlipShippingFilterTests` (op `MadeFlowTestCase`; aparte module zodat de worklist-file `tests_packing_slip.py` niet groeit):
- verzendkosten 0,00 -> regel weg uit `order_lines`, `total_quantity` telt de eenheid niet mee;
- verzendkosten > 0 -> regel blijft, totalen tellen mee;
- regulier product à 0,00 (geen `is_shipping_fee`) -> blijft zichtbaar (geen over-filtering);
- totaal-consistentie -> `total_amount` gelijk aan de som van de getoonde regelbedragen (`display_total_incl_vat`);
- split-afronding -> bij een deelregel waar `stukprijs incl x aantal` (5,00) en `total_price + total_tax` (5,01) uiteenlopen, volgt `total_amount` de getoonde 5,00.

`python manage.py test orders.tests_packing_slip_shipping_filter --keepdb -v0`

## Niet doen

- De factuur aanraken (filtert al correct).
- Reguliere 0-bedrag producten verbergen; alleen `is_shipping_fee`-regels.
- De verzendkosten-regel verplaatsen naar een eigen blok op de pakbon. Dat is een aparte, latere feature (bewust buiten scope).
