# Kassa: extra's bij een gefactureerde afhaalbestelling als losse bon

## Waarom

Een afhaalbestelling waarvoor al een factuur is gemaakt (de klant vroeg er in de webshop om) kan
aan de kassa geen extra artikelen meer krijgen: een verstuurde factuur, die ook al in de boekhouding
staat, passen we nooit aan. Tot nu toe gaf "+ Extra artikelen" dan alleen een foutmelding en moest
de medewerker zelf een losse verkoop maken, op de toonbankklant (incident 15 okt 2026,
KRS-2026-2077).

## Gedrag

- De gefactureerde bestelling blijft onaangeroerd (`UpsellLinesSerializer` en `_check_upsellable`
  blijven weigeren).
- De extra's worden een losse toonbankverkoop (counter-order) **op naam van de klant** van de
  afhaalbestelling, met diens prijscategorie en persoonlijke korting, en de notitie
  "Extra bij <ordernummer>".
- Afrekenen loopt via de gewone Verkoop-paden: contant, pin, QR en bitcoin. Elk start-endpoint
  accepteert daarvoor het optionele veld `extra_bij_order_id`.
- Geen factuur, geen bevestigings-, bakker-, annulerings- of mislukt-mail (counter-orders slaan die over), geen productie,
  pakbon of reviewmail. De bon telt mee in de dagomzet zoals elke toonbankverkoop.

## Regels (twee lagen, ADR-0002)

- Buitendeur (serializer): `extra_bij_order_id` moet een afhaalorder van deze tenant zijn, niet
  geannuleerd, met een echte klant. Anders 400 "Onbekende afhaal-order."
- Service (`orders/services/losse_bon.py`): dezelfde selectie opnieuw, fail-closed. De klant, de
  prijs en het account komen altijd van de server, nooit uit de payload.
- Een account met een minimum bestelbedrag kan een kleine losse bon weigeren (bestaande regel van
  `create_order`, nette 400). Bij Korenschoof heeft geen enkel account een minimum (15 okt 2026).

## Regels van een gefactureerde bestelling liggen vast

`OrderEditService.can_edit_lines` weigert elke bestelling met een factuur, ook vóór het afhalen
(`processing`). Daarmee liggen aantallen en regels vast in de kassa (+/-, kruisje, upsell) en in de
backoffice (regels wijzigen, artikel toevoegen), met één melding (`INVOICED_LINES_LOCKED`). De
afhaalkaart toont de inhoud dan alleen-lezen ("gefactureerd, ligt vast"). Eerder kon een aantal
nog wijzigen terwijl factuur en Moneybird gelijk bleven (Korenschoof: 1x, 31 mei 2026).

De orderdetail in de backoffice toont de regels van een gefactureerde bestelling ook alleen-lezen
(context `regels_vast`, sinds 18 dec 2026): geen aantal- of prijsvelden, geen verwijderkruisje, geen
Opslaan of "+ Product", wel de regel "Gefactureerd (nummer): de regels liggen vast" met een link naar
de factuur om daar een correctie te maken. Eerder bleven de velden staan; na de weigering van de server
bleven de gewijzigde aantallen zichtbaar en leek het opgeslagen (KRS-2026-3007). Test:
`orders/tests_order_detail_regels_vast.py`.

Buiten scope (bewust): de klant-wijzigflow in de webshop (`can_edit`, `update_order_lines_for_customer`).

## Geen statusmails voor een kassabon

Een losse bon die blijft hangen (pin of QR afgebroken) is een pending counter-order met een echte
klant. De herinneringsmails (`send_order_reminders`) slaan kassa-counter-orders daarom over; de
opschoonjob `opschonen_verlaten_pin_orders` annuleert ze zonder mail.

Om dezelfde reden krijgt een kassabon (`is_kassabon`: counter + `created_via=KASSA`) geen
"bestelling geannuleerd"- en geen "betaling mislukt"-mail, langs welke weg dan ook (QR of pin
annuleren, verlopen betaling via de webhook, backoffice). De mislukt-mail bevat een betaallink en
kan dubbel betalen opleveren als de balie al anders afrekende. Gevonden in de E2E van 15 okt 2026.
Counter-orders via de webshop of de Mollie-testbetaling mailen gewoon.

## Testen

`kassa/tests_losse_bon.py` (contant, buitendeur), `kassa/tests_losse_bon_betaalpaden.py` (QR, pin,
bitcoin, herinneringen), `kassa/tests_serializers_losse_bon.py`, `orders/tests_services_losse_bon.py`.
