# Fix: BTW-afronding ordertotaal matcht webshop-prijs

## Wat het doet
Zorgt dat het ordertotaal in de database exact overeenkomt met wat de klant in de webshop ziet. Voor B2C (display_incl_vat=True) wordt BTW nu per-stuk afgerond voordat vermenigvuldigd wordt met de hoeveelheid. Eén gedeelde helper (`pricing.utils.price_excl_to_incl`) wordt gebruikt door zowel de serializers als de order service, zodat er per definitie maar één werkelijkheid is.

## Waarom het bestaat
De webshop-API toonde per-stuk afgeronde incl-prijzen, maar de order service berekende BTW over het excl-regeltotaal (qty * unit_excl). Door de andere afrondingsvolgorde ontstond een verschil van 1+ cent per regel. Voorbeeld: product €5,50 excl, 9% BTW, 2 stuks - webshop toont €12,00, order sloeg €11,99 op. Dit bedrag ging door naar Mollie en facturen.

De formule stond op 7 losse plekken gekopieerd. Als iemand er één wijzigde maar de rest niet, was de bug terug.

## Waar de code leeft
- `pricing/utils.py` - `price_excl_to_incl()`: single source of truth voor excl→incl conversie
- `orders/services/order_create.py` - `_calculate_line_prices()` gebruikt de helper, kent `display_incl_vat` parameter
- `orders/services/order_line_writer.py` - `_create_order_line()` geeft `price_category.display_incl_vat` door
- `orders/services/order_edit.py` - `add_order_line()` gebruikt `_calculate_line_prices` (was eigen berekening)
- `api/serializers/webshop_catalog.py` + `api/serializers/product_mgmt.py` - 6 plekken gerefactored naar `price_excl_to_incl()` (was inline formule); padslocaties gewijzigd na Tier 3.2.2 serializers split

## Hoe je het test
```
python manage.py test pricing.tests_utils
python manage.py test orders.tests_order_create.VatCalculationB2CTests
python manage.py test orders.tests_order_create.VatCalculationTests
python manage.py test tests.golden.test_order_total_golden
```

Kernscenario's:
- B2C 9% BTW, qty=1: geen verschil (afronding is per-stuk)
- B2C 9% BTW, qty=2: €5,50 excl -> unit_incl €6,00 -> total €12,00 (was €11,99)
- B2C Masteluin qty=12: 4,59 excl -> 5,00 incl -> total €60,00 (was €60,04)
- B2C Liberté qty=14: 4,13 excl -> 4,50 incl -> total €63,00 (was €63,02)
- B2B (display_incl_vat=False): ongewijzigd gedrag (BTW over excl-totaal)
- End-to-end via create_order: order.total matcht webshop subtotal

## Wat je hier niet moet doen
- **Niet** de incl-formule inline schrijven. Altijd `price_excl_to_incl()` gebruiken.
- **Niet** de B2B-flow veranderen. Daar klopt de excl-first berekening.
- **Niet** de JS checkout-berekening aanraken. Het probleem zat server-side.
- **Niet** `recalculate_totals()` wijzigen. Die somt alleen lines op, de fout zat in de line-berekening.

## Verwante doc
Voor het round-trip-probleem aan de **input**-kant (€2,00 tikken levert €1,99 op webshop) en de 6-decimal storage-canon zie `docs/features/btw-round-trip-permanent.md` en `docs/adr/0006-prijs-storage-6-decimal-excl.md`.
