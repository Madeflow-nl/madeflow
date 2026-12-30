# Maximaal aantal per orderregel (checkout)

## Wat het doet
Een klant kan in de webshop-checkout niet een absurd hoog aantal van één product bestellen. Boven een vaste bovengrens (999 per regel) weigert de server de bestelling met een nette foutmelding op het aantal-veld. De frontend stopt al bij 999; deze regel zorgt dat de server dat ook afdwingt, ook als iemand de frontend omzeilt.

## Waarom het bestaat
Zonder server-side bovengrens accepteert de checkout-API elk getal (bijv. 99999), wat leidt tot onzinnige orders, capaciteitsproblemen en mogelijk misbruik. De frontend-limiet alleen is niet genoeg, want een aanvaller of een kapotte client kan rechtstreeks naar de API posten.

## Waar de code leeft
- `core/constants.py` → `MAX_QUANTITY_PER_LINE = 999`. Eén bron van waarheid, spiegelt de frontend-cap in `static/js/webshop/checkout.js`.
- `api/serializers/webshop_order.py` → `OrderLineInputSerializer.quantity = IntegerField(min_value=1, max_value=MAX_QUANTITY_PER_LINE)`. Laag 1: de buitendeur (DRF), geeft een 400 met fout op `quantity`.
- `orders/services/order_create.py` → `_validate_lines()` weigert elke regel boven de cap met een `ValueError`. Laag 2: fail-closed vangnet voor callers die de serializer overslaan (backoffice-kassa, management commands, shell).
- `api/tests/test_webshop_order_create_quantity.py` → serializer-veldtest (valid op de cap, invalid erboven).
- `orders/tests_order_create.py` → `QuantityCapTests`: service weigert `quantity > cap` en slaat niets op.

## Hoe je het test
```
python manage.py test api.tests.test_webshop_order_create_quantity orders.tests_order_create.QuantityCapTests
```

Test namen:
- `test_quantity_at_cap_is_valid` - quantity == 999 is geldig aan de deur.
- `test_quantity_above_cap_is_invalid` - quantity == 1000 wordt geweigerd door de serializer.
- `test_quantity_above_cap_raises_and_saves_nothing` - de service raised en slaat geen Order op.

## Wat je hier niet moet doen
- **Niet** de cap als los getal (999) in serializer of service hardcoderen; gebruik altijd `MAX_QUANTITY_PER_LINE` uit `core/constants.py`.
- **Niet** alleen de serializer aanpassen en de service-check weglaten; de twee-lagen-regel (ADR-0002) eist dat ook directe `create_order`-callers begrensd zijn.
- **Niet** een `Product.max_order_quantity`-veld introduceren voor deze regel; een instelbare per-product-limiet is een bewust uitgestelde aparte feature.
- Let op: de frontend-cap in `static/js/webshop/checkout.js` moet gelijk blijven aan deze constante; ze horen bij elkaar maar leven (bewust) in twee talen/bestanden.

## Maximum aantal regels en opties (audit 23 nov 2026, M-02)

Naast het maximum per regel geldt `MAX_LINES_PER_ORDER = 100` (`core/constants.py`) voor het aantal
regels per bestelling en het aantal gekozen opties per regel: webshop-checkout, zelfbediening
(`api/serializers/selfservice_order.py`) en klantwijziging. Zonder dit maximum hield één anoniem
verzoek met 40.000 regels de enige worker ruim anderhalve minuut bezet.
Test: `api/tests/test_webshop_order_create_quantity.py`.
