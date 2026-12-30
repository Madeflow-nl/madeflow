# Zelfstandige fictieve demo

Status: lokale implementatie van de zelfstandige fictieve demodataset.
Dit contract beschrijft de afzonderlijke lokale
voorbeeldset; bestaande seedprofielen blijven onder hun eigen contract bestaan.

## Datasetidentiteit

`Tenant.demo_dataset` bewaart de datasetversie. Leeg betekent bestaande/ongemarkeerde
inhoud, zodat bestaande tenants niet stil veranderen. Het veld is geen gewone
formulierkeuze. `fictief-v1` wordt pas samen met een geslaagde volledige vulling opgeslagen.
Een marker is geen bewijs dat later handmatig toegevoegde gegevens fictief zijn.
Historische migraties blijven ongewijzigd; een nieuwe additieve migratie voegt het veld toe.

De bestaande seed weigert elke niet-lege marker, ook vóór dry-run en clear-only.
De bestaande dagelijkse refresh selecteert alleen ongemarkeerde demo's en controleert
de marker opnieuw onder een tenantlock, ook bij een rechtstreekse interne aanroep.
Ook de legacy seed herleest de marker onder dezelfde lock en houdt die vast tot alle
databasewrites klaar zijn. Een eerder gelezen tenant kan de nieuwe marker niet wissen.

## Lokale opdracht

`seed_fictieve_demo --tenant-id <id> --dry-run` toont een voorstel zonder DB-/mediawrites.
Zonder dry-run vult de opdracht een bestaande actieve demo-tenant met een eigen kleine
catalogus, productie-recepten, fictieve klanten/locaties, orders, productie en factuur.
De inhoud wordt nieuw geschreven en importeert geen legacy seeddata of beeldfixtures.
Geometrische beelden komen uit de bestaande lokale beeldgenerator.

De eigen catalogus bevat drie voorbeeldproducten met eigen recepten, vier zelf benoemde
ingrediënten en aparte particuliere/zakelijke prijzen. Er worden geen voedingswaarden,
leveranciersclaims of recepten uit de bestaande seed-/voedingsdatabron overgenomen.
Particulieren gebruiken afrekenen bij afhalen; zakelijke voorbeelden staan op rekening.

De route vereist DEBUG, lokale opslag/mailbackend en lege tenant- én globale Molliekey.
Zij maakt geen gebruikers en verandert geen routing, ontvangers of providerconfiguratie.
Eerste vulling vereist verse gegevens. Herhaling van dezelfde datasetversie verandert
niets; zij repareert of anonimiseert geen bestaande data. Andere versies worden geweigerd.
Er is geen force- of clear-optie. Bestaande seed/refresh mogen deze dataset niet verwerken.

Vers betekent: geen gekoppelde bedrijfsinhoud en standaardinstellingen op Tenant, met
uitzondering van identiteit, routing, onboarding en accountbeveiliging. Bestaande staff-
en 2FA-relaties blijven behouden. De automatisch aangemaakte kassa-/betaalinstellingen
mogen uitsluitend hun modeldefaults bevatten. Onboarding/bootstrap voegt al inhoud toe
en levert daarom geen lege tenant voor deze opdracht. Een bestaand notificatieadres
wordt geweigerd omdat het ook zichtbaar zou zijn op de factuur. Onbekende nieuwe
tenantrelaties worden eerst geweigerd. De volledige vulling en datasetmarker delen een
tenantlock en transactie; één auditregel legt de geslaagde vulling vast.

Bedrijfsidentificatoren zijn duidelijk herkenbare DEMO-tekstmarkers. De factuur wordt via
de gewone service opgebouwd en binnen de buitenste transactie als betaald voorbeeld
gemarkeerd, vóór de uitgestelde betaalcallback. De nieuwe route slikt factuurfouten niet in.
Een lokale contante voorbeeldbetaling maakt de betaalstatus ook in de PDF zichtbaar.
De afgeronde order heeft daarbij expliciet de betaalwijze contant, zodat ook het
orderoverzicht en het openstaande saldo dezelfde betaalstatus tonen.
Daarnaast blijven een geplande particuliere bestelling en een afgeronde zakelijke order
zonder factuur beschikbaar. Productie toont de geplande aantallen plus afzonderlijke
extra voorraad. De fictieve klanten ontvangen geen bak-, review- of maandherinneringen.
Bestaande templates en PDF-renderer blijven gelijk; demo-aanduiding en eigen inhoud zijn zichtbaar.
De presentatie gebruikt de naam MadeFlow (DEMO), het MadeFlow-logo, de merkkleuren en de
broodfoto's uit het pakket, eigen voorbeeldteksten voor de juridische
pagina's en een eigen showcasekaart. Logo, hero en productfoto's komen uit `static/` in het
pakket; ontbreekt daar een bestand, dan maakt de seed lokaal een geometrisch beeld. Er is geen
netwerkbron nodig.

## Grenzen en verificatie

Geen werkende publieke installatie of licentie-/rechtenvrijgave geclaimd. Bestaande fonts,
legacy code/migraties en volledige exportselectie blijven apart werk. De marker sluit de
oude refreshroute uit; er komt geen nieuwe dagelijkse verversing. DB-rollback is geen
algemene rollback van mediaopslag. Gebruik een verse lokale wegwerpomgeving.

Tests bewijzen verse vulling, preview zonder writes, exacte herhaling, tweede tenant,
weigering van bestaande data/configuratie, factuurtotalen/context en uitgevoerde callbacks.
De feature wijzigt geen HTTP-route, component, navigatie of layout.
