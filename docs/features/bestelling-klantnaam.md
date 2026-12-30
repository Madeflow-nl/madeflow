# Klantnaam op een bestelling

## Wat het doet
De naam die bij een bestelling hoort (`Order.billing_name`) is wat het bestellingenoverzicht, de bestelpagina en het zoeken tonen. Die naam kan op twee manieren veranderen:

- **Op de bestelling zelf.** Op de Overzicht-tab van de bestelpagina staat bij Klant > Naam een knop "Wijzig". Daarmee past een medewerker (rol medewerker of hoger) de naam aan op alleen die bestelling. De klant krijgt geen mail.
- **Via de klantkaart.** Hernoemt een medewerker de klant op het klantprofiel (Klantgegevens > Bewerken), dan gaan de bestellingen van die klant mee die nog precies de oude klantnaam dragen. Een bewust andere naam op een bestelling (bijvoorbeeld een cadeau-ontvanger) blijft staan. Vergelijken gebeurt na het weghalen van spaties aan begin en eind, hoofdlettergevoelig.

Aanleiding (17 dec 2026): een klant stond met een verkeerd gespelde naam op een bestelling en was niet te vinden; de naam kon nergens in de backoffice aangepast worden.

## Factuur
Een genummerde factuur verandert nooit mee. Bij het aanmaken legt `invoice_service._build_recipient_snapshot` naam en adres vast in `Invoice.recipient_snapshot`; de pdf, de mail en de boekhoudkoppeling lezen die snapshot. Heeft de bestelling al een factuur, dan zegt het bewerkveld "Factuur X blijft op de oude naam staan", en na opslaan meldt de pagina het nog eens. Een factuur op de nieuwe naam gaat via een creditnota en een nieuwe factuur, zoals elke factuurcorrectie.

## Wat niet hier zit
E-mail en telefoon op de bestelpagina komen van de klantkaart, en alle mails over de bestelling gaan naar het adres op de klantkaart. Die pas je daar aan; de bestelling heeft er geen eigen bewerkveld voor.

## Waar de code leeft
- `orders/services/bestelling_klantnaam.py`: `wijzig_bestelling_klantnaam` (één bestelling, rij vergrendeld, ActivityLog `order_klantnaam_gewijzigd`) en `neem_klantnaam_over` (bestellingen van één klant met de oude naam, zoeken én bijwerken via `for_tenant`, ActivityLog `klantnaam_naar_bestellingen` op de klant). Lege of te lange naam: `KlantnaamOngeldig`.
- `orders/forms_klantnaam.py::BestellingKlantnaamForm`: buitendeur, verplicht en hooguit 255 tekens.
- `orders/views/klantnaam.py::bestelling_klantnaam`: POST `orders/<id>/klantnaam/` (`orders:klantnaam`), redirect terug naar de bestelling met een melding.
- `templates/orders/detail/_overzicht_info_card.html`: de Naam-rij met Wijzig-knop en bewerkveld; CSS `info-row__value--met-actie` en `info-row__bewerk` in `static/css/backoffice/_order_detail_layout.css`.
- `customers/views/crud.py::customer_edit`: roept `neem_klantnaam_over` aan als de naam veranderde en meldt hoeveel bestellingen meegingen.

## Testen
- `orders/tests_services_bestelling_klantnaam.py`: service (factuur blijft bevroren, vindbaar via zoeken, alleen de juiste bestellingen gaan mee, andere bakkerij blijft staan).
- `orders/tests_bestelling_klantnaam_view.py`: formulier en scherm (rol, andere bakkerij, lege naam).
- `customers/tests_klantnaam_doorwerken.py`: klantkaart hernoemen neemt de juiste bestellingen mee.
- Met de hand: open een bestelling, Overzicht > Naam > Wijzig, sla op; de naam staat in de kop, de kaart en het bestellingenoverzicht, en zoeken op de nieuwe naam vindt hem.
