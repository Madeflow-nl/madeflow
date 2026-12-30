# Veilige demo-voorbereiding

## Gedrag

`seed_demo_data --tenant-id <id> --dry-run` valideert eerst de vlaggen, DEBUG/force
en de bestaande demo-tenant. Daarna rapporteert de opdracht zonder database- of
opslagmutaties. `--force` passeert nooit de controle op `is_demo`.
`--tenant-id` is verplicht voor iedere vlagcombinatie. Zonder die keuze stopt de parser
vóór een databasequery; er is geen terugval op tenant 1. Bestaande scripts moeten het
bedoelde tenant-ID expliciet doorgeven.

- `--dry-run`: toont de voorgenomen productaantallen.
- `--clear --dry-run`: meldt de voorgenomen wisactie en daarna de aantallen.
- `--clear --no-seed --dry-run`: meldt alleen de voorgenomen wisactie.
- `--no-seed` zonder `--clear` blijft ongeldig, ook in proefmodus.

Het rapport is geen volledige simulatie van alle aangemaakte objecten. Zonder
`--dry-run` blijven clear en seeding echte mutaties. Gebruik voor voorbereiding
een tijdelijke lokale omgeving met expliciet gekozen demo-tenant.

## Publicatieveiligheid

De regressies gebruiken zelfgemaakte beeldbytes, fictieve producten en twee tenants.
Ze vergelijken database-rijen en alle tijdelijke opslagbytes, en controleren dat
proefmodus geen muterende SQL uitvoert. Ook echte clear-only en foutpaden zijn gedekt.
De testopslag is expliciet lokaal; er is geen provider- of mailactie nodig.

Dit maakt bestaande fixtures, foto's, recepten of migratie-inhoud niet automatisch
geschikt voor publicatie. Hun herkomst en inhoud blijven afzonderlijk te beoordelen.
`--skip-images` slaat alleen productbeelden over; zonder de synthetische optie lezen
branding en showcase nog fixtures.

## Demo zonder meegeleverde beeldbestanden

`seed_demo_data --tenant-id <id> --synthetic-images` maakt geometrische placeholders
voor producten, hero, logo en vier showcasekaarten. Deze beeldgenerator gebruikt geen
fixture, font of netwerkbron. De normale beeldverwerking maakt thumbnails en iconen.
Combineer met `--skip-images` om alleen productbeelden over te slaan; branding en
showcase blijven dan synthetisch. Proefmodus keert terug vóór alle beeldgeneratie.

Gebruik deze route voor een verse wegwerp-demo-tenant met lokale mediaopslag. De vlag
kiest zelf geen opslagbackend; de omgeving bepaalt waar bestanden worden opgeslagen.
Bestaande product-, hero-, logo- en showcasebeelden worden behouden. Andere bestaande
brandingmedia worden evenmin gewist. Dit is geen opschoning of anonimisering van een
bestaande tenant. Overige seedteksten en recepten blijven apart werk.
Een generatiefout blijft zichtbaar; een database-rollback draait opslagwrites niet terug.

## Expliciete profielkeuze

`--profile standaard|krakeling` kiest presentatiegegevens onafhankelijk van het tenant-ID.
Zonder keuze blijft de bestaande standaardinhoud (De Gouden Aar) gelden. Tenant 4 krijgt
niet meer stilzwijgend Krakeling; bestaande scripts moeten daarvoor `--profile krakeling`
meegeven. Tenantnaam, orderprefix en BrandKit gebruiken dezelfde keuze. Proefmodus noemt
het profiel. Een onbekende keuze wordt vóór DB-query, wissen of opslag geweigerd.

Dit is geen nieuw generiek merk en geen omzetting van bestaande demo-inhoud: logo-tekst,
locatienamen, showcasebijschriften en overige seedteksten blijven zoals ze waren. Bestaande
beelden worden bij `--synthetic-images` behouden; de gewone route kan hero en logo vervangen
met fixtures of het gegenereerde logo. Factuurweergave leest issuergegevens van de huidige tenant;
wisselen van profiel kan dus ook de getoonde afzender van bestaande demofacturen veranderen.
Gebruik profielen voor verse wegwerp-demo's. Bedrijfsidentificatoren blijven behouden als
seedwaarden, omdat factuurseeding ze vereist; publicatierechten blijven apart te toetsen.

## Bestaande tenantconfiguratie

Demovulling behoudt `slug` en `notification_email`, ook bij herhaling en meerdere tenants.
Er wordt geen vaste unieke route of ingebouwde mailontvanger meer ingesteld. Domeinen en
providerconfiguratie blijven eveneens behouden. De vulling wijzigt presentatiegegevens en
enkele sociale/juridische velden; zij verwijdert niet alle private gegevens.
Een lege notificatieontvanger kan elders terugvallen op `BAKERY_NOTIFICATION_EMAIL`.
Dit is dus geen algemene blokkade op uitgaande mail. `core/tests_seed_demo_defaults.py`
bewijst behoud van bestaande/lege ontvangers en de routes van twee tenants bij herhaling.

## Gedeelde demo-identiteit

Bootstrap en `DemoReadOnlyMiddleware` delen de controle in `core/services/demo_identity.py`.
Het geconfigureerde account moet actief, staff, geen superuser en zonder bruikbaar
wachtwoord, groepen, directe permissies of klantaccount zijn. Alle staffrelaties moeten
demo-tenants betreffen, ook inactieve relaties. Auto-login vereist een actieve staffrelatie
met de huidige actieve demo-tenant. Een bestaande inactieve relatie wordt nooit hersteld.
Een ontbrekend account mag de seeder veilig aanmaken; bestaande accounts worden niet
gepromoveerd of aangepast. Meerdere demo-tenants mogen dezelfde veilige identiteit delen.

De seeder controleert dit vóór proefmodus, wissen en vullen. Alleen `--clear --no-seed`
gebruikt geen demo-identiteit. Aanmaak van gebruiker en staffrelatie deelt één DB-transactie.
Deze controle is geen lock tegen gelijktijdige beheerwijzigingen en maakt opslag niet transactioneel.
Auto-login markeert de sessie; bij het bereiken van de demo-middleware wordt de identiteit
opnieuw gecontroleerd, ook buiten een demo-tenant en vóór de achterliggende view. Eerdere
middleware kan eerst redirecten, bijvoorbeeld naar onboarding of 2FA. Ongeldige sessies
worden uitgelogd. Oude ongemarkeerde sessies met de huidige geconfigureerde gebruikersnaam
worden op demo-tenants eveneens gecontroleerd en bij geldigheid gemarkeerd.
Dit is geen algemene intrekking van alle historische sessies. Persoonlijke uitnodigingstokens
en andere ingelogde medewerkers blijven hun bestaande authenticatieroute gebruiken.
Bij ontbrekende/ongeldige configuratie ontstaat geen gedeelde login; publieke anonieme routes
blijven onder hun bestaande toegangscontroles vallen. Het demo-schrijfslot blijft gelden.
`core/tests_services_demo_identity.py` toetst bootstrap, herhaling, weigeringen en sessiehercontrole.

## Code en verificatie

- `core/management/commands/seed_demo_data.py`: validatie, proefrapport en seedvolgorde.
- `core/tests_seed_demo_safety.py`: database-/storagegrenzen en tenantisolatie.
- `core/management/commands/_seed_demo_images.py`: lokale placeholderbytes.
- `core/tests_seed_demo_images.py`: volledige commandroute zonder fixture-/fonttoegang,
  herhaling, bestaande beelden, gewone fixtureroute en vlagcombinaties.
- Gerichte test: `python manage.py test core.tests_seed_demo_safety core.tests_seed_demo_images` met testsettings
  en een afzonderlijke testdatabase. Er zijn geen scherm- of layoutwijzigingen.

## Wat een demo toch mag schrijven (29 nov 2026)
`DemoReadOnlyMiddleware` blokkeert schrijven op een demo, behalve wat een bezoeker moet kunnen
proberen. De lijst staat per host in `core/demo_schrijven.py`: overal webshopbestellingen en de
demomail; op de kassa afrekenen, geparkeerde mandjes en tafels (niet de zaal tekenen, niet de
pin aan tafel, niet de la); op de backoffice het rekenen van recepten en proeven maken, opslaan,
weggooien en hun gevolgen. Een proef in gebruik nemen en recepten archiveren of verwijderen blijven
dicht. Een pad geldt alleen op zijn eigen host. Tests: `core/tests_demo_schrijven.py`.

Elke demo toont de kassa met zes tafels en receptversies: `prepare_demo_tour_showcase` zet
`receptversies_aan` en maakt tafels als de zaak er nog geen heeft (`demo_tour/tests_demo_proberen.py`).
`seed_demo_data` zet `receptversies_aan` ook meteen; `maak_demo_tenant` niet, want `seed_fictieve_demo` eist een verse tenant met standaardinstellingen.

## Cronjobs slaan elke demo over (29 nov 2026)
`core.utils.get_non_demo_tenants` sloeg alleen de domeinen uit `DEMO_TENANT_DOMAINS` over. Een demo
zonder zo'n domein (De Zaaikamer, een tweede demo) kreeg daardoor gewone cronjobs: op 29 nov 2026
gingen 26 herinneringen "rond je bestelling af" naar echte adressen van testklanten van Zaaikamer.
Nu valt elke tenant met `is_demo` af; de domeinlijst telt ook nog. Alle 32 cron- en beheercommando's
die deze functie gebruiken (herinneringen, reviewverzoeken, bakherinneringen, facturen,
abonnementen) slaan demo's daarmee over. Tests: `core/tests_non_demo_tenants.py`.
