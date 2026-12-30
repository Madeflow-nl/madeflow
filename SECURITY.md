# Beveiliging

## Een probleem melden

Meld een beveiligingsprobleem niet in een openbare issue. Mail het naar
**security@madeflow.nl**. Op GitHub kun je ook de privé-meldfunctie van de repository
gebruiken (tabblad Security, "Report a vulnerability"). Zo blijft de melding besloten tot er
een oplossing is.

Zet in je melding:

- wat er mis kan gaan en voor wie (klant, bakker, een andere bakkerij in dezelfde installatie);
- de stappen om het te laten zien, liefst op een eigen installatie met de fictieve demo;
- de versie (`VERSION`) waarop je het zag.

Test alleen op je eigen installatie, nooit op de omgeving van een ander.

## Wat je kunt verwachten

Dit project is een bèta zonder toegezegde reactietijd. Meldingen over geld, klantgegevens of
de scheiding tussen bakkerijen gaan voor op al het andere. Na een oplossing staat de fout in
`RELEASES.md`, met vermelding van de melder als die dat wil.

## Bij een eigen installatie

- Houd `SECRET_KEY` en `FIELD_ENCRYPTION_KEY` geheim en maak er een back-up van; zonder de
  tweede zijn opgeslagen sleutels van koppelingen niet meer te lezen.
- Zet de software achter HTTPS en vul `ALLOWED_HOSTS` en `CSRF_TRUSTED_ORIGINS` met je eigen adressen.
- Draai `python manage.py check --settings=bakery_backoffice.settings.deploy --deploy` vóór je
  live gaat.
- Maak back-ups (`make backup`) en test of je ze kunt terugzetten.
