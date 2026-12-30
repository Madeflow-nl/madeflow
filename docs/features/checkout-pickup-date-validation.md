# Checkout pickup-date validatie

> Dit gaat over de **server-side** fail-closed datum-check. De **frontend**-overdracht van de gekozen dag naar de checkout (en de "kies opnieuw"-melding) staat in [webshop-dag-overdracht.md](webshop-dag-overdracht.md).

## Wat het doet
Bij het plaatsen van een afhaalbestelling controleert de webshop server-side of de gekozen afhaaldatum daadwerkelijk in de lijst van beschikbare datums voor die tenant en pickup-locatie zit. Een klant die via de browser-console een ongeldige datum doorduwt (bijv. zondag terwijl de bakker dicht is, of een datum in een vakantieperiode) krijgt 400 met "Deze afhaaldatum is niet meer beschikbaar." in plaats van een aangemaakte order.

## Waarom het bestaat
Defense-in-depth voor de checkout. De frontend filtert al op beschikbare datums (via `available_dates` API), maar dat is een UX-laag, geen security-laag. Als die check faalt of omzeild wordt, mag er nooit een order ontstaan voor een datum waarop de bakker niet kan bakken — anders krijg je verloren bestellingen of klantverwachtingen die niet waar te maken zijn.

## Waar de code leeft
- `orders/services/available_dates.py` → `is_pickup_date_available(pickup_date, pickup_location, tenant, cutoff_time, order_cutoff_days)` is de centrale check. De cutoff (`cutoff_time` + `order_cutoff_days`) wordt door de caller geresolved via `pricing.services.get_effective_cutoff(tenant, price_category, account)` en doorgegeven; de functie leest de cutoff niet meer zelf uit de tenant. `tenant` blijft alleen nodig voor de vakantie-range. Combineert die resolved cutoff + locatie open_days + vakantie-range. Twee private helpers `_open_days_for_pickup_location` en `_vacation_range` houden de check leesbaar.
- `orders/services/available_dates.py` → `get_available_dates(...)` is de onderliggende lijst-generator die zowel de webshop-frontend (via `/api/available-dates/`) als de fail-closed check gebruikt — één bron van waarheid.
- `api/views/webshop_order.py` → `create_order_view` roept `is_pickup_date_available` aan vóór `create_order` voor `fulfilment_type == "pickup"` orders.
- `api/views/webshop_dates.py` → exposed `available_dates` endpoint dat de frontend dropdown vult met dezelfde lijst.

## Hoe je het test
```
python manage.py test api.tests.test_webshop_order_create_availability
python manage.py test orders.tests_checkout
```

Test namen:
- `PickupDateValidationTests.test_pickup_date_must_be_available` — verstuur een datum buiten de open_days, verwacht 400.
- `OrderCreationAvailabilityTest.test_order_with_unavailable_product_succeeds_when_date_valid` — happy path met geldige datum.

Mock-pad voor orders-tests die de check willen overslaan: `@patch("api.views.webshop_order.is_pickup_date_available", return_value=True)` (mock op de import-locatie waar de view de symbol opzoekt).

## Wat je hier niet moet doen
- **Niet** de check verzwakken om "edge cases voor de klant beter te maken" — UX-issues los je in de frontend op, niet door de fail-closed gate uit te schakelen.
- **Niet** `is_pickup_date_available` aanroepen vanuit een ander pad zonder de tenant + pickup_location mee te geven die uit de huidige request komen — context-vermenging tussen tenants is een tenant-isolation-bug die deze functie niet uit zichzelf vangt.
- **Niet** de helper terug verhuizen naar `api/views/`. Hij hoort hier in `orders/services/` omdat het orders-domeinkennis is (cutoff/open_days/vakantie); externe orders-tests kunnen hem nu rechtstreeks importeren zonder door de api-laag te mocken.
- Let op: `get_available_dates` werkt met `MAX_LOOKAHEAD = 120` als safety limit. Als een tenant tegelijk een lange vakantie EN very few open_days heeft, kan een datum >120 dagen in de toekomst ontbreken in de output, en daarmee `is_pickup_date_available` `False` retourneren. Voor 99% van de bakkers irrelevant, maar weet dat de constante bestaat.
