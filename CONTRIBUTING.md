# Bijdragen

Fijn dat je wilt helpen. Dit is een bèta; houd het klein en concreet.

## Voor je begint

- **Een fout gevonden?** Maak een issue met wat je deed, wat je verwachtte en wat er gebeurde.
  Een beveiligingsprobleem meld je niet openbaar: zie [SECURITY.md](SECURITY.md).
- **Een idee?** Maak eerst een issue en wacht op een reactie voor je bouwt. Niet elk idee past
  bij waar de software voor bedoeld is: een ambachtelijke bakkerij die zelf verkoopt.

## Een wijziging insturen

1. Werk op een eigen branch en houd een wijziging klein: één onderwerp per pull request.
2. Schrijf een test bij elke wijziging in gedrag. Een test telt pas als hij zonder je
   wijziging faalt.
3. Draai de tests: `python manage.py test --settings=bakery_backoffice.settings.test`, en voor
   een volledige run op PostgreSQL `make docker-test-pg`.
4. Draai `ruff check` en `mypy` op wat je aanraakt; nieuwe code heeft type hints.
5. Beschrijf in de pull request wat er verandert voor de bakker of de klant, en hoe je het
   hebt getest.

## Vaste regels in de code

De belangrijkste afspraken:

- **Gegevens van bakkerijen blijven gescheiden.** Elke query is beperkt tot de bakkerij van het
  verzoek (`for_tenant()` of `tenant=`).
- **Invoer gaat via een Form of Serializer**, nooit rechtstreeks uit het verzoek.
- **Bij twijfel dicht.** Ontbreekt een sleutel, instelling of controle, dan stopt de code in
  plaats van door te gaan.
- **Geld en mail krijgen een test die het foutpad dekt**, niet alleen het goede pad.
- **Migraties wijzig je niet achteraf**; maak een nieuwe.
- **Geen gegevens van echte mensen of bedrijven** in code, tests, voorbeelden of
  schermafbeeldingen. Gebruik verzonnen namen en `example`-adressen.

## Licentie van je bijdrage

Door een bijdrage in te sturen ga je ermee akkoord dat die onder dezelfde licentie valt als
het project: [AGPL-3.0-or-later](LICENSE).
