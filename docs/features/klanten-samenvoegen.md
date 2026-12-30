# Klanten samenvoegen

## Wat het doet
Wijzigt een medewerker het e-mailadres van een klant in een adres dat al bij een andere klant hoort, dan weigert het systeem dat (uniek adres per bakkerij). In plaats van alleen de foutmelding komt de medewerker op een bevestigscherm: de twee klanten samenvoegen tot één.

- **Wie blijft**: de klant die het goede adres al heeft (het doel). Die heeft meestal het webshop-account, dus de klant merkt niets.
- **Wie verdwijnt**: de klant die bewerkt werd (de bron). Die wordt gearchiveerd, het e-mailadres wordt leeggemaakt en er komt een regel in de notitie ("Samengevoegd met klant ... E-mailadres was ..."). Er wordt niets verwijderd.
- **Wat verhuist**: alle bestellingen en beoordelingen; een factuur- of afleveradres alleen als het doel die soort nog niet heeft. Lege velden bij het doel (telefoon, bedrijfsnaam, btw-nummer, KvK) worden uit de bron aangevuld; de notitie van de bron wordt achter die van het doel gezet.
- **Wat blijft staan bij de bron**: een adres dat het doel al had, nieuwsbrief-toestemmingen (die horen bij een mailbox, niet bij een klant) en de mailhistorie van het oude adres (die hangt aan het adres).

Het e-mailadres van de bron gaat bewust leeg: anders landt een volgende bestelling op het foute adres stil op een gearchiveerde klant. Nu ontstaat er dan een nieuwe, zichtbare klant die opnieuw samengevoegd kan worden.

## Wanneer het wordt geweigerd
Fail-closed: alles waar geld of een login aan hangt verhuist niet stil mee. Samenvoegen kan niet als

- de bron een eigen webshop-account heeft;
- de bron een machtiging voor automatische incasso heeft (elke status);
- de bron een vaste bestelling heeft (herhaling, sjabloon of checkout-intentie, ook gestopt);
- de bron als verkooppunt op de site staat;
- bron of doel de systeemklant voor toonbankverkoop is;
- het doel in het archief staat;
- de klanten niet bij dezelfde bakkerij horen, of het dezelfde klant is.

Het bevestigscherm toont de redenen en dan geen knop "Samenvoegen". De service controleert dezelfde regels opnieuw binnen de transactie.

## Waar de code leeft
- `customers/forms.py::CustomerEditForm.clean_email` - onthoudt de klant die het adres al heeft (`bestaande_klant`).
- `customers/views/crud.py::customer_edit` - is het dubbele adres de enige fout, dan redirect naar `customers:merge` met `?doel=<id>`. Zonder foutmelding: het bevestigscherm legt het zelf uit.
- `customers/forms_merge.py::CustomerMergeForm` - buitendeur voor GET en POST: het doel is een andere klant van dezelfde bakkerij.
- `customers/services/customer_merge.py` - `samenvoeg_overzicht` (tellen en blokkades voor het scherm) en `voeg_klanten_samen` (één transactie, beide klanten vergrendeld, `SamenvoegenGeweigerd` bij een blokkade, ActivityLog `customer_merged` op het doel).
- `customers/views/merge.py::customer_merge` + `templates/customers/customer_merge.html` - bevestigscherm en uitvoering, route `/customers/<bron>/samenvoegen/`.
- `customers/services/customer_timeline.py` - tijdlijnzin voor `customer_merged`.
- `customers/tests_views_merge.py` - tests van de doorverwijzing bij een dubbel adres, het bevestigscherm (met en zonder knop) en de uitvoering.
- `customers/tests_services_customer_merge.py` - tests van service en formulier: verhuizen, archiveren, aanvullen, elke weigering laat alles ongewijzigd, andere bakkerij geweigerd.

## Publicatieveiligheid
Geen nieuwe gegevenssoorten of externe koppelingen. Tests gebruiken alleen `example.com`-adressen. De ActivityLog bewaart het oude e-mailadres van de bron (persoonsgegeven, zelfde bewaarplek als andere klantwijzigingen).

## Buiten scope
- Samenvoegen starten vanaf het klantprofiel of de klantenlijst zonder eerst een adres te wijzigen.
- Een bron met account, machtiging of vaste bestelling samenvoegen.
- Dubbele contacten in de boekhoudkoppeling opruimen.
- Terugdraaien met een knop. Handmatig kan het: de bron staat in het archief en het logboek noemt de aantallen.

## Hoe te testen
`python manage.py test customers.tests_services_customer_merge`

Handmatig: maak twee klanten, zet een bestelling op de tweede, wijzig het e-mailadres van de tweede in dat van de eerste. Verwacht: bevestigscherm, na "Samenvoegen" staat de bestelling bij de eerste klant en staat de tweede in het tabblad Gearchiveerd zonder e-mailadres.
