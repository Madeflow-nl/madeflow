# Feature: BTW round-trip permanent (6-decimal excl storage)

## Wat het doet

Zorgt dat een prijs die de bakker tikt (incl BTW, 2 decimaal) exact dezelfde waarde toont op de webshop, zonder cent-drift. Een product van €2,00 incl op een 9%-categorie blijft op de webshop €2,00, niet €1,99. Het probleem zit in afronding: bij 2-decimal storage van het excl-bedrag (1,83) verliest je 0,000862 die je niet terugkrijgt bij de display-stap. De fix slaat het excl-bedrag op met 6 decimalen (1,834862), waardoor round-trip exact is.

Dezelfde discipline geldt voor opties (`ProductOption.price_adjustment`), persoonlijke tekst (`Product.custom_text_fee`) en orderregels (`OrderLine.unit_price` + drie incl-snapshots). Bij bestelling worden drie incl-bedragen vastgelegd op de OrderLine: product, optie, custom_text. Zo staat per orderregel keihard wat de klant zag, niet een later-uit-te-rekenen waarde.

## Waarom het bestaat

Bakker tikte €2,00 op een 9%-categorie. Server bewaarde 1,83 (excl). Webshop deed `1,83 * 1,09 = 1,9947` en rondde naar 1,99. Klant zag 1,99. Resultaat: support-melding "ik had 2 euro getikt". Hetzelfde gebeurde voor opties en tekst-fee.

Daarnaast: voor bestaande orderlines werd incl-prijs **berekend** uit de excl-kolom via een property. Bij prijswijziging na bestelling kon de getoonde incl-prijs uit elkaar lopen met wat de klant op het moment van bestellen zag. We willen dat een factuur of pakbon altijd toont wat klant zag.

## Waar de code leeft

- `pricing/utils.py`: drie helpers - `price_excl_to_incl()` (bestaand, 2 decimaal), `incl_to_excl()` (nieuw, 6 decimaal, canon), `quantize_for_display()` (nieuw, single source of truth voor 2-decimal display-rand). Plus `derived_price()` (27 okt 2026): prijs van een afgeleide prijsgroep (bron min kortingspercentage) op 6 decimalen, gebruikt door `pricing/materialization.py` en beide vangnetten in `pricing/services.py` en `pricing/prefetched.py`. Daarvoor rondde een afgeleide groep op centen af, zodat 0% korting op €2,00 incl toch €1,99 werd.
- `products/services/pricing_write.py`: nieuwe service `set_product_price` als single write-pad voor `ProductPrice`. Doet `incl_to_excl()`-conversie op basis van `category.display_incl_vat`. Dual-payload-tolerantie: accepteert zowel `price_incl` (nieuw) als `price_excl` (legacy, voor rolling deploy).
- `api/views/_pricing_processor.py`: parse en dispatch van price-update-payload uit DRF view. Roept de service, schrijft `ProductChangeLog`, triggert derived-price materialization.
- `api/views/product_mgmt.py`: ViewSet roept `process_price_payload`, niet direct `ProductPrice.objects.create()`. View blijft <400 regels door extractie.
- `orders/models/order_line.py`: drie nieuwe kolommen `unit_price_incl`, `custom_text_fee_incl` (2 decimaal, nullable) en `price_incl`-key in bestaande `selected_options` JSON. Plus `unit_price` storage van decimal_places 2 -> 6 voor round-trip precisie. Properties lezen kolom met fallback naar oude formule voor historische orders.
- `orders/migrations/0050_orderline_incl_snapshots.py`: data-migratie vult `unit_price_incl`, `custom_text_fee_incl` en `selected_options[i].price_incl` op basis van bestaande fallback-formule. NULL tax_rate triggert warning + rate 0 fallback.
- `orders/services/invoice_service.py`: `_build_line_items_snapshot` quantize't `unit_price` via `quantize_for_display` zodat factuur-snapshots 2-decimal blijven na schema-precisie-verhoging.
- `orders/utils.py`: `get_option_price_incl(option, tax_rate)` helper voor selected_options-lezers; snapshot wint, fallback voor historische orders zonder `price_incl`-key.
- `orders/services/order_create.py` en `order_edit.py`: `_calculate_line_prices()` en `_build_selected_options_snapshot()` vullen de drie incl-snapshots.
- `static/js/products-form.js`: backoffice product-form stuurt voortaan `price_incl` voor display_incl_vat=True categorieen. B2B-pad ongewijzigd.
- `products/tests_architecture.py`: arch-test bewaakt witte lijst voor service-deur.
- `pricing/tests_round_trip_invariant.py`: CI invariant-tests met drie klassen: `RoundTripHelperTests` (20 known-value cases), `RoundTripDBInvariantTests` (klant-input → DB-storage → display ronde), `PrecisionLockedTests` (8 model-meta-precisie-checks). Runtime <10ms, faalt loud bij regressie.

## Hoe je het test

```
python manage.py test pricing
python manage.py test products.tests_architecture
python manage.py test orders.tests_order_create
python manage.py test orders.tests_order_edit
python manage.py test orders.tests_orderline_snapshot
python manage.py test tests.golden.test_order_total_golden
```

Kernscenario's:

- Bakker tikt €2,00 op 9%-categorie. Backend slaat 1,834862 op. Webshop toont €2,00.
- Bakker tikt €1,50 excl op een B2B-categorie. Backend slaat 1,500000 op. B2B-display toont €1,50.
- Order met optie `extra slagroom €2,50` en custom_text `Gefeliciteerd Piet €1,00`. OrderLine.unit_price_incl, custom_text_fee_incl, en selected_options[0].price_incl zijn alle drie gevuld.
- Historische order zonder snapshot (pre-COMMIT_6). Property valt terug op oude formule, toont identiek aan vroeger.
- Tussenliggende prijswijziging: bakker past prijs aan van €2,00 naar €2,20. Bestaande orders behouden hun originele snapshot (€2,00). Nieuwe orders krijgen €2,20.

## Wat je hier niet moet doen

- **Niet** een vierde prijs-conversie inline schrijven. Altijd `incl_to_excl()` of `quantize_for_display()` gebruiken.
- **Niet** een rauwe 6-decimal Decimal naar de gebruiker tonen. Altijd door `quantize_for_display()` voor het naar UI of JSON gaat.
- **Niet** een ProductPrice direct schrijven (`ProductPrice.objects.create/save`) buiten `products/services/pricing_write.py`. Arch-test blokkeert het.
- **Niet** een snapshot herrekenen na bestelling. De snapshot is keihard.
- **Niet** bestaande migratie 0036 of de schema/data-migraties van deze feature wijzigen na merge.
- **Niet** de B2B-flow aanpassen. Daar tikt de bakker zelf excl, geen round-trip nodig.
- **Niet** de live-preview-formule in `products-form.js` veranderen. Visuele hint blijft visueel, submit gaat via incl.
