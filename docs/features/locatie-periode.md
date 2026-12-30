# Afhaallocatie met beschikbaarheidsperiode

## Wat het doet
Een bakker geeft een afhaallocatie een optionele periode: "beschikbaar vanaf" en/of "beschikbaar tot". Binnen die periode gelden de gewone open dagen van de locatie; daarbuiten is de locatie niet te kiezen. Voorbeeld: een marktkraam op een conferentie die alleen op zaterdag 19 september bestaat. In de webshop-agenda vallen datums buiten de periode gewoon weg, net als dagen waarop de locatie nooit open is: er verschijnen geen rode sluitdagen.

## Waarom het bestaat
Tijdelijke locaties (een markt, een evenement) kwamen tot nu toe alleen met een omweg in de webshop: een blokkerende mededeling over alle dagen erna, en de locatie handmatig uitzetten na afloop. Dat gaf rode dagen in de agenda en was makkelijk te vergeten.

## Waar de code leeft
- `orders/models/location.py` → velden `available_from`/`available_until`, `is_open_on()` (single source: weekdag plus periode), `is_within_period()`, `is_temporary`, queryset `bookable_on(vandaag)`; model-clean weigert einde vóór begin
- `orders/services/available_dates.py` → `get_available_dates(location=...)` en `is_pickup_date_available` filteren op de periode (fail-closed voor checkout, order wijzigen en herhaling)
- `api/views/webshop_dates.py` → `available_dates` en `checkout_config` per locatie; `_filter_union_period` voor de "alle locaties"-weergave
- `orders/forms.py` → `OrderDetailEditForm._validate_date_open`: backoffice-melding met de periode
- `recurring_orders/services/template_edit.py` → `_validate_open_day` via `is_open_on`
- Kiesbare lijsten via `bookable_on(timezone.localdate())`: `api/views/webshop_catalog.py` (`PickupLocationListView`), `shop/views/order_landing.py`, `shop/services/homepage_service.py`, `shop/views/order_edit.py`, `orders/views/order_create.py` (`_build_context`). Test: `shop/tests_location_period_lists.py`

### Instellen
Instellingen > Afhaallocaties: twee datumvelden "Beschikbaar vanaf" en "Beschikbaar tot en met" bij nieuw en bewerken; de kaart toont "Tijdelijk: dd-mm-jjjj t/m dd-mm-jjjj" en na afloop een badge "Verlopen".
- `orders/forms.py` → `LocatieForm.clean`: einde niet vóór begin; geen periode op een locatie met lopende vaste bestellingen of nog te activeren herhaalwensen (`open_recurring_count`)
- `orders/views_settings.py` → `LocatiesSettingsView._create/_update` zetten de velden; `today` in de context voor de badge
- `templates/settings/_tab_locaties.html`
- Test: `core/tests_settings_locaties_period.py`, `orders/tests_forms_location_period.py`

### Vaste bestelling op een tijdelijke locatie: geweigerd
Een locatie met een periode (`is_temporary`) kan geen vaste bestelling dragen: na de einddatum zou de afspraak nooit meer een afhaaldag vinden. Eén bron voor regel en tekst: `recurring_orders/services/temporary_location.py` (`temporary_location_refusal`).
- Buitendeur: `api/serializers/webshop_order.py` (`_validate_recurring_location`, 400 op `recurring_intent`), `recurring_orders/serializers.py` (`TemplateLocationUpdateSerializer`)
- Vangnet: `save_checkout_intent`, `create_schedule` (`_validate_schedule_inputs`), `update_template_location` (`TemporaryLocationError`)
- Laatste vangnet: `generate_recurring_orders` maakt geen order buiten de periode en logt `generate_recurring_orders_outside_location_period` op ERROR
- UI: de checkout verbergt "Eenmalig of vaste bestelling?" bij een tijdelijke locatie (`checkout-recurring.js` `syncLocation`, `available` wordt false, er gaat geen herhaalwens mee); de locatiekeuze bij "Mijn herhalingen" toont alleen vaste locaties (`shop/views/recurring.py`)
- Test: `recurring_orders/tests_services_temporary_location.py`, `api/tests/test_serializers_checkout_intent_temporary_location.py`

## Hoe je het test
```
python manage.py test orders.tests_pickup_location_period orders.tests_available_dates_period orders.tests_forms_location_period api.tests.test_webshop_dates_location_period
```

Test namen:
- `test_is_open_on_combineert_weekdag_en_periode` - weekdag en periode moeten allebei kloppen
- `test_filtert_verlopen_en_inactieve_locaties` - `bookable_on` houdt toekomstige locaties, laat verlopen weg
- `test_tijdelijke_locatie_geeft_alleen_de_periode` - agenda-API geeft alleen de periode en geen `closed_dates`
- `test_alle_locaties_toont_zaterdag_alleen_binnen_periode` - de "alle locaties"-weergave lekt geen zaterdagen van een tijdelijke locatie
- `test_is_pickup_date_available_weigert_buiten_periode` - fail-closed vangnet
- `test_buiten_periode_ongeldig_met_periode_in_tekst` - backoffice-melding noemt de periode

## Wat je hier niet moet doen
- **Niet** de periode in `announcements.services.blocked_dates_for` stoppen. Die bron voedt de rode dagen, de sluitingsmails en het doorschuiven van vaste bestellingen; een periode is geen sluiting.
- **Niet** los `location.open_days` toetsen op nieuwe plekken. Gebruik `is_open_on()` of de motor, anders lekt de periode.
- **Niet** een verlopen locatie verbergen in instellingen, bestaande orders of rapportages: alleen de kiesbare lijsten (webshop, nieuwe order) gebruiken `bookable_on`.
- Let op: `_resolve_location` in `webshop_dates.py` resolvet een verlopen locatie gewoon; de motor geeft dan nul datums. Dat is bewust fail-closed.

Verwant: één losse extra open dag op een vaste locatie loopt via `docs/features/extra-openingsdag.md`, niet via een tijdelijke locatie.
