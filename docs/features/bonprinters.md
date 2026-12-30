# Bonprinters in de kassa

> In aanbouw (PLAN_BONPRINTERS, ADR-0024). Achterkant (C1-C5), backoffice (C6) en kassa (C7) staan;
> de uitrol van de app volgt. Dit document groeit mee per commit.

## Wat het doet
Bij bijbestellen aan tafel en bij afrekenen komen bar- en keukenbonnen uit de juiste printer(s), en
de klantbon waar de zaak dat wil. De zaak kiest zelf de opstelling: elk scherm een eigen printer,
alles naar één printer, alles naar twee printers, of per soort bon een printer.

## Waarom het bestaat
Een ijssalon of café werkt met papieren bonnen voor bar en keuken. De eerste horecaklant heeft twee
Epson-bonprinters en drie balies; zonder bonprinters is de kassa voor hen niet bruikbaar.

## Waar de code leeft
- `kassa/models.py` → `ProductieSoort` (Bar, Keuken/coupes per zaak) en
  `KassaTrustedDevice.alles_naar_printer` (opstelling "1 scherm = 1 printer").
- `products/models/product.py` → `Product.productie_soort` (leeg = op geen productiebon) en
  `Product.gang` (1 t/m 9, volgorde op de bon; database-constraint).
- `kassa/models_bonprinter.py` → `BonPrinter` (aansluiting, adres, profiel: tekens per regel,
  codepage, snijmes, la, negatief; status) en `PrintRoute` (soort naar printer; geen soort = klantbon).
- `kassa/services/bonroute.py` → `printers_voor(tenant, soort, apparaat)`: de vaste printer van het
  toestel wint, anders de routes; alleen actieve printers; lege lijst = geen printer voor die soort.
- `kassa/services/escpos.py` → bon naar ESC/POS-bytes per `Profiel` (uit `BonPrinter`): `productiebon`
  (groot, per gang, opties, ZONDER in negatief), `klantbon` (regels, totaal, btw, betaalwijze; la
  eerst open als gevraagd en aanwezig) en `la_puls` (ook voor de knop "La open"). Invoer is neutraal
  (`ProductieBon`, `KlantBon`), zonder modellen.
- `kassa/models_bonprinter.py` → `PrintJob`: één bon of la-puls voor één printer, met de bytes erin,
  status (wacht, geleased, geprint, fout) en een sleutel per tenant (idempotent).
- `orders/models/order_line.py` → `OrderLine.productie_verstuurd_aantal`: hoeveel stuks al op een productiebon stonden;
  bijbestellen van hetzelfde product verhoogt de regel, alleen het verschil wordt geprint.
- `kassa/models.py` → `KassaSettings.klantbon_printen` (vragen/altijd/nooit, standaard vragen) en
  `KassaSettings.la_bij_contant` (standaard aan).
- `kassa/services/printopdracht.py` → `productiebonnen` (alleen onverstuurde regels, per soort),
  `klantbon` (sleutel van de aanroeper; la op hooguit één printer), `la_openen` (knop, gelogd als
  `kassalade_geopend`) en `na_afrekenen` (alles bij afrekenen volgens de instellingen). Een soort
  zonder printer komt terug in `PrintUitkomst.zonder_printer` en die regels blijven onverstuurd.
- `kassa/services/kassaprint.py` → de ene deur vanuit de kassa-paden: `na_bestellen` (tafel geopend of
  bijbesteld) en `na_afrekenen`. Doet niets bij een zaak zonder actieve printer (één query); een
  printfout wordt gelogd (`bonprinter_opdracht_mislukt`) en breekt nooit de verkoop.
- Aanroepen: `kassa/services/tafelplan.py` (`open_table`, `add_lines_to_table`, `settle_table`),
  `kassa/services/checkout.py` (`checkout_counter_sale`, niet bij een offline verkoop) en
  `orders/services/order_creation_flow.py` (`finalize_counter_order_after_payment`: QR en pinterminal,
  zonder toestel, dus volgens de printroutes).
- `kassa/models_bonprinter.py` → `PrintBrug` (naam, token-hash, laatst gezien, ingetrokken) en
  `PrintJob.brug` (wie de opdracht heeft).
- `kassa/services/printbrug.py` → sleutels (`pbr_` + 43 tekens): `maak_printbrug` (sleutel één keer
  terug, gelogd zonder sleutel), `actieve_printbrug`, `trek_printbrug_in` (gelogd).
- `api/authentication/printbrug.py` → `Authorization: PrintBrug <sleutel>`, binnen de hosttenant;
  elk foutpad dezelfde 401. Spiegel van de pakbon-print-agent.
- `kassa/services/printbrug_opdrachten.py` → `haal_opdrachten` (oudste eerst, hooguit 10, lease 30 s,
  `skip_locked` zodat twee bruggen elkaar niet blokkeren; een verlopen lease gaat naar wie het eerst
  vraagt) en `meld_resultaat` (geprint = eindpunt; mislukt terug naar wacht, na 5 pogingen `fout`;
  printerstatus op de printer). Een la-puls wordt niet opnieuw geprobeerd en gaat er na 20 seconden
  niet meer uit (`LA_GELDIG`): een la die later alsnog openspringt wil niemand (30 nov 2026).
- `api/views/printbrug.py` + `api/serializers/printbrug.py` → `GET /api/v1/printbrug/opdrachten/`
  (bytes base64, printeradres en poort) en `POST /api/v1/printbrug/opdrachten/<id>/resultaat/`
  (`{"geprint": bool, "printerstatus", "melding"}`; 409 als de opdracht niet van deze brug is).
  IP-rem 120/m vóór de sleutelcheck; geregistreerd in `tests/auth_entrypoints.json`.
  Staat op de backoffice-, shop- én kassa-host (`kassa/urls.py`): de app leidt de server af van het
  kassa-adres, dus zonder de kassa-route krijgt hij een 404 (gevonden in C9).
- `kassa/services/bonprinter_beheer.py` → inrichten vanuit de backoffice (C6): `bewaar_printer` /
  `verwijder_printer` (met routes en opdrachten), `bewaar_soort` / `verwijder_soort`, `zet_routes` (de
  hele tabel in één keer; vreemde id's = `ValueError`, er verandert niets), `zet_schermprinter` (alles
  van één scherm naar één printer, of terug naar de routes) en `zet_printinstellingen` (klantbon, la).
  Elke wijziging in het activiteitenlog.
- Instellingen > Bonprinters (eigenaar): `kassa/views_settings_bonprinters.py` +
  `kassa/forms_bonprinter.py` + `templates/settings/_tab_bonprinters.html` en
  `_bonprinter_velden.html`. Printers toevoegen, wijzigen (profiel, la) en verwijderen met hun
  status; soorten en routes (per soort en voor de klantbon de printers aanvinken; zonder printer
  staat er "wordt niet geprint"); per scherm alles naar één printer; printbruggen maken en
  intrekken (sleutel alleen in het antwoord op het maken, `no-store`); klantbon (vragen, altijd,
  nooit) en la bij contant. Invoer via formulieren, werk via `bonprinter_beheer`. Teksten in vier
  talen (batches `BP06T*`); de keuzes van het printerprofiel in het model zijn nog Nederlands.
- Productformulier (kaart Instellingen): "Naar welke bon?" (soort) en "Gang" (1-9), alleen als de
  bakkerij soorten heeft. Via `ProductManagementSerializer` (soort tenantgebonden) en
  `static/js/products-form/` (bundel opnieuw gebouwd). Test: `api/tests/test_serializers_product_productiesoort.py`.
- `kassa/services/printstatus.py` → `voor_kassa(tenant, toestel)` (C7): wat de kassa laat zien. Een
  printer met papier op, deksel open of onbereikbaar; een soort (of de klantbon) zonder printer vanaf
  dit toestel; geen printbrug gezien in 2 minuten, of een bon die al langer dan een minuut wacht. Een
  zaak zonder actieve printer krijgt niets (één query). Geeft ook de klantbon-instelling en of er
  een la is, zodat de kassa weet welke knoppen hij toont.
- `kassa/views_bonprinter.py` → kassa-ingangen (kassier): `GET /api/printstatus/` (bovenstaande),
  `POST /api/bon-printen/` (`{"order_id"}`: de klantbon nog een keer, elke druk een eigen sleutel)
  en `POST /api/la-open/` (puls, gelogd). Antwoord `{"opdrachten", "meldingen"}`.
- Het toestel gaat mee: `device_trust.toestel_van(request)` (device-cookie) in de views van
  toonbankverkoop en tafels, zodat de vaste printer van een scherm geldt (Open punt 3 van het plan).
- Kassascherm (C7b): `static/js/kassa/bonprinter.js` (Alpine-store `bonprinter`, haalt elke 30 s de
  printstatus) + `static/css/kassa/bonprinter.css`. In `kassa/templates/kassa/shell.html` een rode
  balk met de storingen en de knop "La open" (alleen met een la). Die zegt eerst "Even wachten op de
  printer" en volgt de opdracht (`GET /api/printopdracht/<id>/`): pas bij geprint "De la is open",
  bij fout of na 20 seconden "De la ging niet open: printer X reageert niet". Na afrekenen "Bon printen" als de
  zaak de klantbon op "vragen" heeft (`templates/kassa/verkoop.html`, ook na QR, bitcoin en pin);
  "Bon printen" per bestelling in de geschiedenis en "Printen" bij de bon van een tafel. Een zaak
  zonder printers ziet niets van dit alles.
- `kassa/tests_productiesoort.py`, `kassa/tests_services_bonroute.py`,
  `kassa/tests_services_escpos.py`, `kassa/tests_services_printopdracht.py`,
  `kassa/tests_services_kassaprint.py`, `kassa/tests_services_printbrug.py`,
  `kassa/tests_services_printbrug_opdrachten.py`, `kassa/tests_services_bonprinter_beheer.py`,
  `kassa/tests_settings_bonprinters.py`, `kassa/tests_forms_bonprinter.py`,
  `kassa/tests_services_printstatus.py`, `kassa/tests_views_bonprinter.py`,
  `api/tests/test_printbrug_view.py` → tests; de escpos-tests leggen de bytes vast (golden).

## Publicatieveiligheid
Geen voorbeeldgegevens of externe configuratie: printeradressen staan per zaak in de database, niet
in de code. Nieuwe bestanden staan als `pending` in het beoordelingsregister.

## Hoe je het test
```
python manage.py test kassa.tests_productiesoort kassa.tests_services_bonroute kassa.tests_services_escpos kassa.tests_services_printopdracht kassa.tests_services_kassaprint kassa.tests_services_printbrug kassa.tests_services_printbrug_opdrachten kassa.tests_services_bonprinter_beheer kassa.tests_settings_bonprinters kassa.tests_forms_bonprinter kassa.tests_services_printstatus kassa.tests_views_bonprinter api.tests.test_printbrug_view
```

Test namen:
- `test_opstelling_1_scherm_is_1_printer`, `..._alles_naar_1_printer`, `..._alles_naar_2_printers`,
  `..._per_soort` - de vier opstellingen van de zaak.
- `test_geen_route_is_geen_printer` - geen route geeft een lege lijst, geen stille terugval.
- `test_uitgezette_vaste_printer_valt_terug_op_routes` - een uitgezette vaste printer telt als geen.
- `test_andere_bakkerij_lekt_niet` - routes, soorten en printers van een andere zaak tellen nooit.

## Wat je hier niet moet doen
- **Niet** stil terugvallen op "een" printer als een soort geen route heeft: de kassa moet melden
  "Geen printer voor Bar" (ADR-0024 Regel 1 en 6).
- **Niet** een merkprotocol (Epson ePOS-XML, Server Direct Print, Star CloudPRNT) als hoofdpad
  inbouwen: de server maakt ESC/POS per profiel, een printbrug stuurt het (ADR-0024 Regel 2 en 3).
- **Niet** `BonPrinter` of `PrintRoute` in `kassa/models.py` zelf zetten: dat bestand zit tegen de
  limiet; nieuwe printmodellen horen in `kassa/models_bonprinter.py` (re-export in `models.py`).
- **Niet** de golden bytes in `tests_services_escpos.py` "repareren" zonder de bon op een echte printer
  te bekijken: die test is het vangnet voor de opmaak.
- **Niet** een regel als verstuurd markeren als zijn soort geen printer had: dan verdwijnt hij stil.
- **Niet** printen vanuit een kassa-pad zonder `kassaprint`: dan kan een printfout een verkoop of webhook
  laten vallen.
- Let op: na een betaling via QR of terminal is het toestel onbekend; dan gelden de printroutes, ook
  als het scherm een vaste printer heeft. `tests_pin_query_budget` telt de printercheck mee (+1).
- **Niet** de ruwe brugsleutel loggen, tonen na het aanmaken of in een antwoord zetten: alleen de hash.
- **Niet** een opdracht als geprint accepteren van een brug die hem niet (meer) geleased heeft: dan kan
  een trage brug de bon van een andere als klaar melden.
- Let op: de la gaat ook open zonder klantbon (contant + `la_bij_contant`), op de printer met de la.
- Let op: codepage PC437 heeft geen euroteken; de renderer schrijft dan "EUR".
- Let op: de klantbon is `productie_soort=None` op `PrintRoute`, geen aparte vlag.
- Let op: lock `PrintRoute` met `select_for_update(of=("self",))` zodra je `productie_soort` meejoint; Postgres weigert FOR UPDATE op de lege kant van een outer join (de klantbon). SQLite merkt dat niet, dus de fout zie je alleen in `make docker-test-pg` (v2.183.0).
