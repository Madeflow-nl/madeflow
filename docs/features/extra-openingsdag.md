# Extra openingsdag per afhaallocatie

## Wat het doet
Een bakker geeft een afhaallocatie losse datums waarop de locatie extra open is, met eigen tijden. Voorbeeld: een bakkerij die donderdag t/m zondag open is en rond kerst ook op woensdag 23 december. De klant kiest die dag gewoon bij de bestaande locatie; er is geen aparte tijdelijke locatie meer nodig.

Regels:
- Een extra dag telt alleen op een dag waarop de locatie anders dicht is; binnen de beschikbaarheidsperiode van een tijdelijke locatie.
- Een sluiting (mededeling die bestellen blokkeert) op dezelfde dag wint.
- Hooguit 30 komende extra dagen per locatie.

## Waarom het bestaat
Een extra dag kon alleen met een omweg: een tweede, tijdelijke locatie voor één datum. Dat gaf klanten twee afhaalpunten voor hetzelfde adres en zette de bestellingen van die dag op een aparte locatie.

## Waar de code leeft
- `orders/models/location.py` → veld `extra_open_days` (`{"2026-12-23": {"from": "08:00", "until": "13:00"}}`), validator `validate_extra_open_days`, `is_open_on()` (single source: gewone weekdag of extra dag, en binnen de periode), `is_regular_open_day()`, `is_extra_open_on()`, `extra_days_between()`, `upcoming_extra_days()`, `opening_hours_on()` (tijden van de extra dag, anders de weektekst); model-clean herhaalt de validator als vangnet
- `orders/services/available_dates.py` → `get_available_dates(location=...)` voegt via `_with_extra_open_days` de extra dagen van de locatie in (na de cutoff, vóór sluitingen en periode-filter); `is_pickup_date_available` volgt vanzelf. Daardoor kennen checkout, order wijzigen door de klant, de eerstvolgende besteldag van de winkelpot (`production/services/vandaag_te_koop.py`) en het wijzigformulier van vaste bestellingen de extra dag zonder eigen code
- `api/views/webshop_dates.py` → `available_dates` (object-vorm) en `checkout_config` geven `extra_open_dates: [{date, from, until}]` mee, alleen voor extra dagen die ook kiesbaar zijn; de "alle locaties"-weergave telt de extra dagen van elke actieve locatie mee (`_union_extra_days`, dezelfde motor per locatie). Bestaande velden zijn ongewijzigd
- `orders/services/winkel_open.py` → `winkel_status`: op een extra dag is de winkel open met de tijden van die dag (venster "vandaag nog te koop", automatische dagafsluiting en winkelscherm lezen deze status)
- `templates/orders/detail/_pickup_card.html` → de afhaalkaart toetst de open dag ook in de browser (`checkOpenDay`, Opslaan wordt grijs); elke locatie-optie draagt `data-extra-days`, zodat de kaart de extra dag doorlaat
- `orders/forms.py` → `OrderDetailEditForm._validate_date_open` (backoffice, order naar een andere dag): de weekdagtoets laat een extra open dag door; periode en sluiting blijven gelden. Het vangnet in de service (`orders/services/order_slot_edit.py`, `orders/services/order_edit.py`) liep al via `is_open_on`
- `forecasting/services/openday.py` → `is_open` en `closed_dates` tellen de extra dag als open dag (`_extra_open_dates`), zodat de prognose die dag niet op nul zet
- `production/services/oven_screen.py` → bewust ongewijzigd. Het ovenscherm kent exact vier vaste kaarten per week (`_regular_cards` op de gewone weekdagen); een extra dag wordt geen vijfde kaart. Werk voor die dag verschijnt als waarschuwing `work_outside_planning`
- Migratie: `orders/migrations/0100_pickuplocation_extra_open_days.py` (additief, default leeg)

### In de webshop-agenda
De extra dag is een lichtgroen vak met een groen randje, het label "extra" en de tijden als title ("Extra open: 08:00-13:00"). Gekozen houdt hij de gewone accentvulling met het groene randje; een sluiting of "vol" wint. Een gewone open dag heeft een heel licht randje in de accenttint (`--color-accent-border`), zodat hij duidelijker afsteekt tegen een dag waarop niets kan; vandaag, gekozen, gesloten en extra houden hun eigen rand.
- `api/views/webshop_dates.py` → `_date_items`: het datum-item van een extra dag draagt `extra_open: {from, until}`
- `static/js/webshop/calendar-utils.js` → `buildCalendarMonth` leest `extra_open` van het item en zet `isExtra` en `extraTitle`; aanroepers hoeven niets door te geven
- Templates met class `extra`, label en title: `templates/webshop/checkout/_calendar.html`, `templates/webshop/products/_date_bar.html`, `templates/webshop/order_landing.html`, `shop/templates/shop/account/order_edit.html`
- `static/webshop/css/components/_calendar-extra.css` (geladen in `templates/webshop/base.html`); vaste semantische tinten, los van het brandkit-accent. Bewust niet in `pages/_checkout.css` (bevroren worklist, ADR-0007)
- Checkout: `static/js/webshop/checkout-recurring.js` `syncExtraDay` verbergt "Eenmalig of vaste bestelling?" als de gekozen dag een extra dag is; `static/js/webshop/recurring_edit.js` biedt de extra dag niet aan bij het verzetten van een vaste bestelling
- Render-check 15 nov 2026 (lokaal, bestelpagina, 390px): achtergrond `rgb(226, 239, 224)`, rand `rgb(46, 125, 79)` 2px inset, label "extra", title met tijden

### In de mails
Het afhaalblok (`templates/emails/components/_pickup_block.html`, gedeeld door bevestiging, op-rekening, klaar-voor-afhalen en datum-gewijzigd) toont bij een order op een extra dag de tijden van die dag ("Wo 23 dec 08:00-13:00") in plaats van de weektekst.
- `notifications/context/_helpers.py` → `_opening_hours_for(order)` via `PickupLocation.opening_hours_on`; de template is ongewijzigd
- Test: `notifications/tests_emails_extra_open_day.py`

### Instellen
Instellingen > Afhaallocaties, bij nieuw en bewerken: per extra dag een rij met datum, van en tot.
- `orders/services/extra_open_days.py` → `parse_extra_open_days` (pure parser): weigert een datum in het verleden, een gewone open dag ("Op vrijdag is deze locatie al open."), een dubbele datum, begintijd niet vóór eindtijd, een dag buiten de periode en meer dan 30 dagen. Extra dagen uit de laatste 60 dagen blijven bewaard (mails over recente orders), oudere vervallen; het formulier toont en verstuurt verleden dagen niet en ze tellen niet mee voor het maximum van 30 komende dagen
- `orders/forms.py` → `LocatieForm`: rijvelden `extra_date` / `extra_from` / `extra_until` (`_RowsField`), `clean` zet `cleaned_data["extra_open_days"]`; de open dagen volgen het ingestuurde weekschema
- `orders/views_settings.py` → `LocatiesSettingsView._create/_update` schrijven het veld; model-`full_clean` is het vangnet
- `templates/settings/_locatie_extra_dagen.html` → het blok "Extra open dagen" (rijen datum / van / tot / verwijderen, altijd één lege rij), ingevoegd in het nieuw- en bewerkformulier van `templates/settings/_tab_locaties.html`; de locatiekaart toont "Extra open: wo 23-12-2026 08:00-13:00" per komende dag
- `static/js/settings/locatie-extra-dagen.js` → rij toevoegen en verwijderen; zonder script blijft de lege rij bruikbaar
- `core/templatetags/core_tags.py` → filter `upcoming_extra_days` (brug naar de modelmethode, met `today` uit de view)
- Een fout in een rij komt als melding bovenaan (bestaand patroon van deze pagina); er wordt dan niets opgeslagen
- Test: `orders/tests_services_extra_open_days.py`, `core/tests_settings_locaties_extra_days.py`

### Vaste bestelling op een extra dag: geweigerd
Een extra dag valt op een weekdag waarop de locatie anders dicht is. Een vaste bestelling die daar begint of naartoe verschuift, neemt die weekdag mee in haar ritme en valt daarna op dichte dagen. Eén bron voor regel en tekst: `recurring_orders/services/extra_open_day.py` (`extra_open_day_refusal`). Voor die dag bestelt de klant eenmalig.
- Starten (bestelling, checkout-buitendeur, afrekenen): `recurring_orders/services/eerste_dag.py` `fout_eerste_dag_bij`; buitendeur via `api/serializers/webshop_order.py` (`_validate_recurring_eerste_dag`), vangnet in `save_checkout_intent` en `create_schedule`
- Verzetten of ander afhaalpunt: `recurring_orders/services/template_edit.py` (`_validate_open_day`, `update_template_location`)
- Keuzelijst met dagen in het wijzigformulier: `recurring_orders/services/wijzig_formulier.py` (`_datums`) laat de extra dag weg
- De cron (`generate_recurring_orders`) is ongewijzigd: die volgt het ritme en maakt dus nooit een order op een extra dag
- Test: `recurring_orders/tests_services_extra_open_day.py`

## Bekende grenzen
- Tijdsblokken horen bij een weekdag (`PickupSlot.weekday`). Heeft de locatie op de weekdag van de extra dag geen blokken, dan bestelt de klant die dag zonder tijdsblok; de dag telt niet als vol.
- Het ovenscherm toont de extra dag niet als kaart (exact vier vaste kaarten per week), wel als waarschuwing.
- Een fout in een rij van het instellingenformulier wist de ingevulde waarden (bestaand gedrag van de pagina).

## Hoe je het test
```
python manage.py test orders.tests_pickup_location_extra_days orders.tests_available_dates_extra_days api.tests.test_webshop_dates_extra_days orders.tests_forms_location_extra_days forecasting.tests_openday_extra_days
```

Test namen:
- `test_extra_dag_op_dichte_weekdag_is_open` - de extra dag maakt een dichte weekdag open
- `test_andere_woensdag_blijft_dicht` - alleen die ene datum, niet de weekdag
- `test_extra_dag_buiten_periode_is_dicht` - de periode van een tijdelijke locatie wint
- `test_opening_hours_on_geeft_dagtijden_op_extra_dag` - "Wo 23 dec 08:00-13:00"
- `test_extra_dag_staat_chronologisch_tussen_de_gewone_dagen` - de motor geeft de extra dag terug, gesorteerd
- `test_sluiting_op_de_extra_dag_wint` - een sluiting haalt de extra dag weg
- `test_is_pickup_date_available_kent_de_extra_dag` - fail-closed vangnet zegt ja op de extra dag, nee op een gewone dichte woensdag
- `test_alle_locaties_toont_de_extra_dag_van_een_locatie` - de unie-weergave toont de extra dag, niet de andere woensdagen
- `test_andere_tenant_ziet_de_extra_dag_niet` - tenant-isolatie
- `test_extra_dag_kost_geen_extra_queries` - query-aantal gelijk met en zonder extra dag
- `test_weigert_ongeldige_vormen` - validator weigert foute datum, tijd of volgorde

## E2E op de feature-server (15 nov 2026)
Testbakkerij, locatie open do t/m zo, extra dag woensdag 25-11-2026 08:00-13:00. Versie: merge-commit `c52edf405`, migratie `0102` toegepast.

| Punt | Uitkomst | Bewijs |
|---|---|---|
| Extra dag toevoegen in Instellingen | goed | locatiekaart toont "Extra open: wo 25-11-2026 08:00-13:00" |
| Al open weekdag als extra dag | geweigerd | melding "Op vrijdag is deze locatie al open." |
| Webshop-agenda (390 px en 1200 px) | goed | achtergrond `rgb(226, 239, 224)`, rand `rgb(46, 125, 79)` 2 px, label "extra", title "Extra open: 08:00-13:00", geen horizontale overflow |
| Datumbalk assortiment | goed | "Je bestelt voor Wo 25 november" |
| Agenda in de checkout | goed | extra dag gekozen, gekozen-kleur met groen randje, label "extra" |
| Vaste bestelling op de extra dag | geweigerd | keuze "Vaste bestelling" verdwijnt op de extra dag en springt terug naar eenmalig; op donderdag weer kiesbaar |
| Order in de backoffice naar de extra dag | goed | geen waarschuwing op woensdag 25-11, wel op dinsdag 24-11 ("is gesloten op dinsdag"); opgeslagen |
| Openingstijden in de mail | goed (context), mail zelf niet verstuurd | `_opening_hours_for` geeft "Wo 25 nov 08:00-13:00"; gewone dag "Do-Zo 09:00-17:00" |
| Sluiting op de extra dag | sluiting wint | dag wordt `cal-day closed`, rood, niet klikbaar |

Niet op de server gezien:
- **Bestelling afronden in de webshop**: de botcontrole (Turnstile) houdt de geautomatiseerde browser tegen. Met de hand nalopen.
- **Mail in de inbox**: het versturen faalde bij de mailprovider (HTTP 422, metadata-veldnaam `communication_context_id` is langer dan 20 tekens). Dat komt uit de meertaligheid op `feature`, niet uit deze wijziging, en staat niet op `main`.
- **Ovenscherm**: de testorder was al geannuleerd door de testsluiting (bestaand gedrag: een sluiting annuleert een order uit een vaste bestelling op die dag). Gedekt door `production/tests/test_services_oven_screen.py`.

## Wat je hier niet moet doen
- **Niet** de extra dag in `announcements.services.blocked_dates_for` stoppen. Die bron is voor sluitingen; een sluiting wint juist van een extra dag doordat hij daarna wordt toegepast.
- **Niet** los `location.open_days` toetsen op nieuwe plekken. Gebruik `is_open_on()` of de datum-motor, anders mist die plek de extra dag.
- **Niet** een extra dag gebruiken voor afwijkende tijden op een gewone open dag: dat is een ander vraagstuk (raakt ook de voettekst en Google).

Verwant: `docs/features/locatie-periode.md`.
