# Bezorgadres op een order

## Wat het doet
Bouwt de adres-dict die `create_order` nodig heeft om een bezorgorder te vullen, uit de klantkaart
of uit de adres-snapshot van een vaste bestelling. Is er nergens een bruikbaar adres, dan gooit hij
`MissingShippingAddressError` in plaats van een lege dict terug te geven.

## Waarom het bestaat
Er zijn drie adresvormen in deze codebase, en ze lijken genoeg op elkaar om ze te verwisselen:

1. `Order.get_effective_shipping_address()` levert sleutels zonder voorvoegsel (`company`,
   `address_1`, `city`). Bedoeld voor lezen en tonen.
2. `orders/services/address_resolver.py` (`resolve_packbon_address`) beantwoordt een andere vraag:
   wat druk ik af op de pakbon.
3. `create_order(shipping_address=...)` leest sleutels met voorvoegsel (`shipping_address_1`,
   `billing_name`), via `_apply_shipping_address`.

Alleen vorm 3 kan een order vullen. `_apply_shipping_address` doet overal `.get(..., "")` en
`_validate_delivery` kijkt alleen of de dict niet leeg is. Geef je vorm 1 mee, dan krijg je een
bezorgorder zonder adres en geen enkele foutmelding. Bij een vaste bestelling zou dat elke week
opnieuw gebeuren. Daarom is er nu één plek waar vorm 3 ontstaat, met de sleutelset in een test die
bij naam wordt genoemd.

Het geeft geen `None` terug maar gooit, want een ontbrekend adres is een uitkomst die je moet
afhandelen en niet een waarde die je per ongeluk kunt doorgeven.

## Waar de code leeft
- `orders/services/shipping_address.py` → `build_shipping_address_for_customer(customer)` en
  `build_shipping_address_for_template(template)`, plus `MissingShippingAddressError`.
- `orders/views/order_create.py` → de backoffice-bestelling roept de service aan en toont de
  melding als hij gooit.
- `orders/services/order_create.py` → `_apply_shipping_address` (de consument van de sleutelset) en
  `_apply_billing_defaults`, dat direct daarna de billing-adresregels uit het factuuradres vult.
  Die regels zitten daarom bewust niet in de dict.

## De regel bij een vaste bestelling
Droeg de bronbestelling een afwijkend adres, dan staat dat in de snapshot op het sjabloon en wint
dat. Bleef de snapshot leeg, dan wint het live adres van de klantkaart, zodat een verhuizing vanzelf
meeloopt. Dat is dezelfde regel als `Order.get_effective_shipping_address()`, bewust niet een tweede.

## Hoe je het test
```
python manage.py test orders.tests_services_shipping_address
```

- De sleutelset staat met naam in `VERWACHTE_SLEUTELS`. Hernoemt iemand een sleutel in
  `create_order`, dan valt die test om in plaats van dat er stil een adresloze order ontstaat.
- De laatste test is de bewijsstap: hij maakt via `create_order` een echte bezorgorder en
  controleert dat `shipping_address_1` gevuld is.

## Wat je hier niet moet doen
- **Niet** samenvoegen met `resolve_packbon_address`. Dat is een andere vraag met een andere vorm.
- **Niet** een tweede bouwer maken naast deze. De hele reden dat deze module bestaat is dat er maar
  één plek mag zijn waar de vorm met voorvoegsels ontstaat.
- **Niet** teruggaan naar `None` bij een ontbrekend adres.
