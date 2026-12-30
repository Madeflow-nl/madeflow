# Toeslag kleine bestelling

## Wat het doet
Een bezorgbestelling met minder stuks dan een per klant ingestelde grens krijgt automatisch één extra
regel "Toeslag kleine bestelling" met een vast bedrag, bovenop de bezorgkosten. Voorbeeld (Dorpswinkel,
okt 2026): grens 15, bedrag EUR 5,00. 14 stuks = bezorgkosten 2,50 + toeslag 5,00; 15 stuks = alleen
2,50.

Regels:
- Alleen bij bezorgen. Afhalen en post krijgen nooit een toeslag.
- Stuks = som van de aantallen van alle regels behalve verzendregels (`is_shipping_fee`).
- Precies op de grens = geen toeslag.
- Grens en bedrag moeten allebei ingevuld zijn; anders geen toeslag.
- Het bedrag wordt incl. btw ingevoerd en nooit gekort met klantkorting, ook niet met
  "Korting ook over verzending".
- De toeslag blijft staan als de bezorgkosten door de gratis-verzenddrempel vervallen: hij telt op
  stuks, niet op bedrag.
- Wijzigt de klant achteraf haar bestelling, dan rekent de toeslag opnieuw (erbij of eraf).
- Behalve bij een online betaalde bestelling (Mollie, bitcoin): daar blijft de toeslag zoals hij
  was. Terugbetalen kan niet en een lager totaal wordt geweigerd, dus wie bijbestelt betaalt alleen
  de extra producten en houdt de toeslag; wie minder bestelt, krijgt de gewone weigering.

## Waarom het bestaat
Een bezorgrit kost hetzelfde bij 10 of 20 broden. Een winkel die structureel weinig stuks per keer
bestelt, betaalt via de toeslag mee aan die rit. Gekozen voor een toeslag in plaats van een blokkade
(de klant kan altijd bestellen) en voor stuks in plaats van een eurogrens (die schuift mee met de
prijzen). Voorlopig alleen per klant instelbaar; een klantgroep-laag kan later.

## Waar de code leeft
- `accounts/models.py` → `CustomerAccount.small_order_threshold` (stuks) en `small_order_fee`
  (bedrag incl. btw).
- `products/services/verzendproduct.py` → `ensure_toeslagproduct(tenant)`: het product achter de
  regel (`is_shipping_fee=True`, `shipping_kind="kleine_bestelling"`, btw Laag, geen
  `ProductPrice`). Bewust niet in `VERZENDSOORTEN`, dus buiten de post-quote en de
  verzend-instellingen. Omdat het een verzendregel is, laten productie, picklijst, catalogus en
  nabestellen hem al buiten beschouwing.
- `orders/services/kleine_bestelling.py` → `toeslag_instelling(account)` (grens + bedrag of `None`,
  fail-closed), `tel_stuks(regels)` en `voeg_toeslag_toe(order, account, price_category, bezorgen=)`.
  `create_order` roept die laatste aan direct na de bezorgkostenregel en vóór de totalen en de
  minimumcheck. Vaste bestellingen gaan via `create_order` en krijgen de toeslag dus vanzelf.
- `orders/services/order_line_pricing.py` → `price_toeslag_unit(product, price_category, bedrag_incl)`:
  één eenheid tegen het vaste bedrag, buiten `_price_product_line` om, zodat klantkorting er nooit
  op komt.

- `accounts/services/overridable.py` → `FieldSpec`s `small_order_threshold` (1 tot 999) en
  `small_order_fee` met `is_override=False`: de bakker stelt ze in op het klantdetail, tab
  Instellingen, kaart "Facturatie & betaling", onder "Korting ook over verzending". Leeg = uit.
  Opslaan via de bestaande `update_account_setting`-view en `save_account_setting`.

- Webshop: `api/views/webshop_dates.py::checkout_config` geeft `kleine_bestelling`
  (`{grens, bedrag, vat_rate}` of `null`) via `toeslag_voor_weergave`; alleen voor een account van
  dezelfde bakkerij, bedrag incl/excl zoals de prijscategorie toont.
  `static/js/webshop/checkout-toeslag.js` (mixin op `checkout()`) toont de regel "Toeslag kleine
  bestelling" en de zin "Nog N stuks, dan vervalt de toeslag." en telt hem mee in totaal en
  btw-indicatie. De mobiele balk (`checkout-drawer.js`) krijgt hem via het `fulfilment-changed`-event.
  Puur weergave: de server rekent bij bestellen zelf.

- Klant wijzigt een bestelling: `normaliseer_klantregels(order, new_lines)` zet de verzendregels
  zoals de server ze wil. Ingestuurde verzendregels vallen weg, bestaande bezorgkosten- en postregels
  komen ongewijzigd terug, de toeslag (aantal 1) alleen bij bezorgen onder de grens. Aangeroepen in
  `orders/api/order_edit_views.py::update_lines` (vóór prijsverschil en opslaan) en als vangnet in
  `payments/services_modification.py::create_modification_payment`. Een nieuwe toeslagregel krijgt
  in `customer_line_pricing.price_customer_lines` het accountbedrag via `toeslag_prijs_excl`, nooit
  een klantprijs of korting. Dit dicht ook een oude fout: de klant kon via de wijzigpagina de
  bezorgkostenregel weghalen of ophogen. Op de wijzigpagina (`shop/views/order_edit.py`, vlag
  `vast`) staan verzendregels zonder plus, min of verwijderknop; het nieuwe totaal met of zonder
  toeslag verschijnt na opslaan. De backoffice-wijzigflow van de bakker rekent de toeslag bewust
  niet opnieuw.

- Klaarstaande bestelling van een vaste bestelling: `herreken_toeslag(order)` zet de toeslagregel
  goed (erbij, eraf of ongemoeid) en wordt aangeroepen aan het eind van
  `levering_wijzig.breng_regels_naar_stand` (lade "alleen deze" en "deze en volgende", vaste
  regels wijzigen, "geldt ook voor ...") en in `extra_in_order` bij een eenmalig product erbij of
  eraf. `levering_scope.vaste_deel_snapshot` laat verzendregels weg; anders zag de lade de
  bezorgkosten en toeslag als vast deel en haalde ze bij elke wijziging weg (oude fout, koude blik).

- Lezen: het overzicht van een vaste bestelling (`recurring_orders/services/mandate_overview.py`,
  `_toeslag_regel` via `toeslag_regel_schatting`) toont dezelfde toeslag als de generator straks zet.
  Op de factuur (`invoice_service._build_line_items_snapshot`) is de toeslag een eigen regel met
  naam, niet opgeteld in "Verzendkosten"; het grootboek blijft verzendkosten (8010). De pakbon
  (`packing_slip_context.shipping_label`) toont hem onder de producten met zijn eigen naam, de
  bevestigingsmail noemt hem als regel. Productie, picklijst en nabestellen negeren hem
  (`is_shipping_fee`).

## Hoe je het test
```
python manage.py test products.tests_services_verzendproduct accounts.tests.test_models
python manage.py test orders.tests_services_kleine_bestelling
python manage.py test customers.tests_toeslag_instelling accounts.tests_overridable
python manage.py test api.tests.test_checkout_config_toeslag
python manage.py test orders.tests_services_kleine_bestelling_wijzigen
python manage.py test orders.tests_services_kleine_bestelling_read_side
python manage.py test recurring_orders.tests_services_toeslag_lade
npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-toeslag.spec.js
```
