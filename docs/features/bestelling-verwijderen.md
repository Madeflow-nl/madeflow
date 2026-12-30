# Bestelling verwijderen vanuit de backoffice

De eigenaar kiest Nepal (`NP`) bij **Instellingen > Bedrijf > Land**. Op het backoffice-domein van die bakkerij verschijnt **Bestelling verwijderen** bij een verwijderbare bestelling. De eigenaar controleert het bestelnummer en bedrag en bevestigt. De oude afzonderlijke beheerlink is vervallen.

Dezelfde actieve eigenaar moet bij de bevestiging nog toegang hebben tot deze tenant. Een ander land, een ontbrekende instelling of een bestelling van een andere bakkerij geeft geen toegang. Een platformbeheerder kan de actie alleen uitvoeren met een actieve eigenaarsrol bij die bakkerij.

## Boekhoudgrens

Een bestelling zonder boeking kan weg. Bij een onverzonden conceptdagomzet berekent de applicatie de resterende totalen opnieuw. De laatste verwijderde bestelling ruimt ook de lege conceptdagomzet op. De transactie deelt een slot met de dagomzetrun en controleert de dagstaat onder het rijslot. De boekingenlijst registreert de start van een verzending. Het oudere verzendpad kiest de verzendfunctie onder het rijslot en registreert de poging. Pas na de commit volgt de aanroep naar het boekhoudpakket. Ook een lopende, onzekere of eerder geboekte overdracht blokkeert de verwijdering.

Een genummerde factuur, correctie, terugbetaling, splitsing of beschermde relatie zoals een retour of ingewisselde cadeaubon houdt de bestelling vast. Een open betaalverzoek, een lopende betaling of een geslaagde pin- of onlinebetaling loopt via de bestaande annulerings- en terugbetaalactie. Verwijderen verricht geen terugbetaling.

## Logging

Deze verwijderactie voor Nepal schrijft geen activiteiten- of applicatielog over de verwijdering. Dit geldt ook voor gekoppelde bestelregels en het herberekenen van een conceptdagomzet. De eigenaar krijgt na bevestiging een melding op het scherm. De webserver kan het HTTP-verzoek registreren.

## Verificatie

De tests in `orders/tests_order_delete.py` volgen de eigenaarsrol vanaf de landinstelling tot de bevestiging op twee verschillende tenant-domeinen. `orders/tests_services_order_delete.py` controleert de financiële voorwaarden, herberekening en het activiteitenlogboek. Het verzendpad wordt apart getoetst in `orders/tests_services_accounting_hold.py` en `orders/tests_services_daily_revenue_cutover.py`.
