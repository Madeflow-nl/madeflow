![MadeFlow: webshop, kassa, bestellingen en verzending in één systeem, open source onder de AGPL](docs/img/readme-omslag.jpg)

<p align="center"><strong>Webshop, backoffice en kassa voor de ambachtelijke bakkerij.</strong><br>
Zelf te draaien, open source onder de AGPL.</p>

# MadeFlow

MadeFlow is gemaakt in en voor een bakkerij die zelf verkoopt: aan de deur, op de markt, via
een webshop en aan winkels. Het begint bij de bestelling van de klant en eindigt bij wat er
morgen in de oven moet. Je draait het zelf, één installatie per bakkerij, en je gegevens
blijven van jou.

**Status: bèta voor eigen installatie.** De software draait in productie, maar deze open
versie is nieuw. Er is geen garantie en geen toegezegde ondersteuning. Fouten en vragen kun je
melden via de issues van deze repository.

## Wat je ermee doet

**Verkopen.** Klanten kiezen in de webshop een afhaal- of bezorgdag en bestellen wat je die
dag bakt. Ze betalen online, bij het afhalen of met bitcoin, en kunnen een vaste bestelling
afsluiten die elke week terugkomt.

![De webshop met broden en gebak, elk met foto, omschrijving en prijs](docs/img/readme-webshop.jpg)

**Overzicht houden.** Alle bestellingen, van webshop, toonbank en telefoon, komen op één plek
binnen. Je ziet wat klaar moet, drukt pakbonnen af en stuurt facturen.

![De bestellingen van een week in de backoffice, met afhaalpunt en status](docs/img/readme-bestellingen.jpg)

**Bakken wat besteld is.** De productiematrix telt per dag op wat je moet maken. Recepten
rekenen het deeg uit op het aantal broden, met allergenen, voedingswaarden en de
ingrediëntendeclaratie voor het etiket.

![Het receptenoverzicht in de backoffice, met opbrengst en gekoppeld product](docs/img/readme-recepten.jpg)

**Afrekenen aan de toonbank.** De kassa werkt op een tablet, met contant, pin via een
Mollie-terminal of bitcoin over Lightning.

![De kassa op een tablet: producten met foto links, het mandje en de betaalknoppen rechts](docs/img/readme-pos.jpg)

**In vier talen voor je klanten.** De webshop en de mails aan klanten zijn vertaald in het
Nederlands, Engels, Duits en Frans. Een bakkerij begint in het Nederlands; de andere drie talen
gaan samen aan met een gecontroleerde vrijgave, beschreven in
[docs/runbooks/meertaligheid.md](docs/runbooks/meertaligheid.md). De backoffice en de kassa
zijn nu alleen in het Nederlands.

Niet elke bakkerij gebruikt alles. Wat standaard uit staat en hoe je het aanzet (ovenscherm,
print-agent, boekhoudkoppeling, vraagvoorspeller en meer) staat in
[docs/features/optionele-onderdelen.md](docs/features/optionele-onderdelen.md).

De beelden zijn presentatiebeelden van een verzonnen bakkerij, The Wheatsheaf, met de teksten
in het Engels gezet. In deze versie zijn de backoffice en de kassa zelf Nederlands. De klanten
en bestellingen zijn verzonnen; de broden en recepten komen uit de bakkerij waar MadeFlow is
ontstaan. Elke bakkerij stelt haar eigen naam, logo en kleuren in.

## In vijf minuten proberen

Wil je eerst rondkijken zonder iets in te richten? Met Docker geïnstalleerd:

```bash
make demo
```

Dat start een kleine fictieve voorbeeldbakkerij met een paar producten en bestellingen, los van
een echte installatie. De adressen en het wachtwoord staan in de uitvoer; `make demo-weg` ruimt alles op.

## Zelf installeren

Je hebt Docker nodig. Mollie-, mail- of andere accounts zijn niet nodig om te beginnen: alle
mail komt in een testmailbox op je eigen computer.

```bash
make install                                          # eenmalig: .env met eigen sleutels, alles starten
make bakkerij NAAM="Bakkerij X" EMAIL=jij@example.com  # lege bakkerij + beheerder, toont adressen en wachtwoord
```

Eén installatie is één bakkerij. `make bakkerij` weigert een tweede; voor een tweede bakkerij
zet je een eigen installatie op.

Daarna:

- Webshop: http://bakkerij-x.localhost:8080/
- Backoffice: http://bakkerij-x-backoffice.localhost:8080/
- Mail die de software verstuurt: http://localhost:8025

Is poort 8080 op je computer al bezet, zet dan vóór `make install` een andere poort:
`HTTP_PORT=8088 make install`. Gebruik Chrome of Firefox; Safari kent `*.localhost` niet. `make demo` maakt een fictieve
voorbeeldbakkerij om mee te oefenen, `make backup` een databasedump, `make down` en `make up`
stoppen en starten (je data blijft). Op een server met een eigen domein en meer uitleg:
[docs/features/zelf-installeren.md](docs/features/zelf-installeren.md).

Voor een eerste proefbestelling maak je een product aan en zet je onder Instellingen,
Bestelproces "Afrekenen bij afhalen" aan; online betalen vraagt een eigen Mollie-sleutel. De
stappen staan in dezelfde handleiding onder "Je eerste bestelling".

## Koppelingen

Elke koppeling regel je zelf, met een eigen account bij de dienst. De sleutels komen in je eigen
installatie (`.env` of de instellingen van de bakkerij); MadeFlow zit er niet tussen.

| Koppeling | Wat je zelf doet | Stand |
|---|---|---|
| Mollie (online betalen) | Eigen Mollie-account; API-sleutel in de instellingen plakken | Werkt |
| Moneybird (boekhouding) | Eigen OAuth-app registreren bij Moneybird; id en geheim in `.env` | Werkt |
| Exact Online (boekhouding) | Eigen app in het Exact App Center; id en geheim in `.env` | Werkt; of Exact daar een abonnement voor vraagt, verschilt per situatie |
| SnelStart (boekhouding) | Eigen sleutel bij SnelStart aanvragen | Niet zeker: SnelStart geeft een vaste sleutel alleen voor een gecertificeerde koppeling |
| CCV (pinterminal) | Kan niet zelf: CCV werkt alleen met erkende partners | Niet beschikbaar in de open versie |
| Bitcoin (BTCPay) | Eigen BTCPay-server; adres en sleutel in de instellingen | Werkt |

Alle variabelen staan met uitleg in `.env.example`; zonder sleutel blijft een koppeling uit.

## Ontwikkelen

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # standaard Postgres via Docker; lokaal kan DATABASE_URL=sqlite:///./db.sqlite3
make migrate
python manage.py compilemessages   # vertalingen; de Docker-build doet dit zelf
python manage.py createsuperuser
make runserver                # http://127.0.0.1:8000/
```

Tests:

```bash
python manage.py test --settings=bakery_backoffice.settings.test   # snelle run
make docker-test-pg                                                # volledige run op PostgreSQL in Docker
```

Stack: Python 3.12, Django 5, Django REST Framework, PostgreSQL, Alpine.js, Docker, Gunicorn en
Caddy. Settings staan in `bakery_backoffice/settings/` (`dev.py`, `test.py`, `deploy.py`); alle
omgevingsvariabelen met uitleg staan in `.env.example`.

Werkafspraken en codestandaarden: [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentatie

- [docs/reference/SYSTEM.md](docs/reference/SYSTEM.md): architectuur en domeinmodel
- [docs/reference/FEATURES.md](docs/reference/FEATURES.md): overzicht van de functies
- `docs/features/`: één document per functie, met waar de code leeft en hoe je het test
- `docs/adr/`: de belangrijkste ontwerpbesluiten

## Wat niet in deze versie zit

- De verkoopsite, de inrichtingswizard en de beheerconsole van MadeFlow zelf.
- Visuele browsertests en hun schermafbeeldingen; die worden opnieuw opgebouwd vanuit de
  fictieve demo.
- De firmware van het ovenscherm. De koppeling is wel beschreven, zodat je een eigen scherm
  kunt aansluiten: [docs/features/ovenwekker-productiecockpit.md](docs/features/ovenwekker-productiecockpit.md).

## Licentie

MadeFlow is vrije software onder de [GNU Affero General Public License, versie 3 of later](LICENSE).
Draai je een aangepaste versie als dienst voor anderen, dan moet je de broncode van je
aanpassingen beschikbaar stellen. Onderdelen van derden en merken staan in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). De naam en het logo van MadeFlow zijn het merk
van dit project en vallen niet onder de licentie.

Een beveiligingsprobleem gevonden? Lees [SECURITY.md](SECURITY.md) en meld het niet in een
openbare issue.
