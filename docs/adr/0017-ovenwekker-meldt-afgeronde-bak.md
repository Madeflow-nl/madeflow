# ADR-0017: De ovenwekker meldt een afgeronde bak op precies één schrijfroute

- **Status**: Geaccepteerd
- **Datum**: 2026-11-14
- **Context**: Plan `docs/plans/PLAN_WINKELPOT.md` (besluit 4 van de eigenaar, 14 nov 2026): het werkelijk gebakken aantal moet automatisch van de ovenwekker komen. ADR-0013 staat het apparaat alleen lezen toe.

## Context

De winkelpot (`docs/features/winkelpot.md`) toont per brood wat er ligt, gereserveerd is en vrij
is. "Gebakken" is daarin nu het plan van de dag. De bakker vult het werkelijke aantal al in op de
ovenwekker wanneer hij een bak afrondt; dat aantal staat alleen op het apparaat en in een lokaal
archief. Een proefvergelijking (13 nov 2026) liet zien dat plan en werkelijkheid per brood enkele
stuks kunnen verschillen, genoeg om het laatste brood dubbel te beloven.

ADR-0013 geeft de ovenwekker een eigen credential voor precies één GET-route en legt vast dat het
requestpad niets schrijft (regel 6) en dat de authenticator op geen tweede route wordt gebruikt
(regel 1). Terugmelden vraagt dus een bewuste, afgebakende uitbreiding van die afspraak.

Het weekmanifest bevat per product alleen een naam (versie 1, bewust zonder identifiers). Een
melding op naam breekt zodra een product wordt hernoemd of twee producten dezelfde naam dragen.

## Beslissing

### Regel 1: precies één schrijfroute naast de weekroute

De `OvenScreen`-credential mag naast `GET /api/v1/oven-screen/week/` precies één andere route
gebruiken: `POST /api/v1/oven-screen/bakes/`. Elke verdere route met deze authenticator vraagt
een nieuwe ADR. Beide routes staan met hun authenticator in `tests/auth_entrypoints.json`; de
auth-entrypointguard faalt op een derde.

ADR-0013 blijft voor het overige gelden: hetzelfde schema, dezelfde principal en permission,
dezelfde generieke 401, tenant uit de host, secret alleen als hash. Regel 6 van ADR-0013 blijft
gelden voor de weekroute en voor de authenticatie zelf: die schrijven niets. Alleen de
servicelaag achter de nieuwe route schrijft, en pas na geslaagde authenticatie en validatie.

### Regel 2: alleen een afgeronde bak, en niets anders

De route neemt exact vier velden aan: het product-id uit het manifest, het aantal, het tijdstip
van afronden en een bak-id dat het apparaat zelf kiest. Onbekende velden worden geweigerd. Er is
geen vrije tekst, geen naam, geen medewerker en geen apparaatstatus.

Geweigerd worden: een product van een andere bakkerij, een aantal van nul of minder of boven een
vaste bovengrens, en een tijdstip in de toekomst of ouder dan twee dagen. Nabakken en een
afgebroken bak worden door het apparaat niet gestuurd; de server kan ze niet herkennen en hoeft
dat ook niet, omdat een nabak geen brood toevoegt.

### Regel 3: een bak telt één keer

Het bak-id is uniek per bakkerij. Een herhaalde melding met hetzelfde bak-id verandert niets en
krijgt hetzelfde antwoord als de eerste. Zo kan het apparaat na een netwerkstoring zonder risico
opnieuw sturen. Een bestaande bak wordt nooit overschreven of verwijderd via deze route.

### Regel 4: de rem telt elke poging, ook de mislukte

De route heeft een eigen IP-rem met een eigen scope, naar het patroon van de pakbon-agent: de
teller loopt vóór de credentialcheck en telt elke methode. De rem sleutelt niet op de credential.

### Regel 5: manifest versie 2 draagt het product-id

De weekroute levert op verzoek versie 2 van het manifest: gelijk aan versie 1, met per
productregel het product-id. Versie 1 blijft de standaard en blijft ongewijzigd, zodat bestaande
firmware doorwerkt. Het product-id is geen persoonsgegeven en geeft buiten de eigen bakkerij
geen toegang tot iets.

### Regel 6: de melding is een aanvulling, nooit een voorwaarde

Zolang er voor een brood geen bak is gemeld, rekent de winkelpot met het plan. Valt het apparaat
uit of wordt de route gesloten, dan valt alles terug op dat gedrag. Niets in de bestel- of
kassaflow wacht op een melding.

### Regel 7: rollback sluit alleen de schrijfroute

Functionele rollback is de schrijfroute weghalen of de credential intrekken. De weekroute en
ADR-0013 hoeven daarvoor niet te wijzigen. Gemelde bakken blijven staan als historie.

## Alternatieven overwogen

1. **Melden op productnaam**. Afgewezen: een hernoemd product of een dubbele naam koppelt de bak
   aan het verkeerde brood, en dat is niet zichtbaar tot de stand niet meer klopt.
2. **Het lokale archief van de wekker inlezen**. Afgewezen: dat archief loopt via een computer in
   huis en wordt per uur bijgewerkt; de stand in de winkel moet binnen minuten kloppen en mag niet
   van die computer afhangen.
3. **Een tweede credential alleen voor schrijven**. Afgewezen: beide secrets staan op hetzelfde
   apparaat, dus een gelekt apparaat lekt beide. Het levert geen extra grens op en verdubbelt de
   provisioning.
4. **Een medewerkersessie op het apparaat**. Afgewezen om dezelfde reden als in ADR-0013: het
   kopieert menselijke bevoegdheden naar vaste hardware.
5. **Het gebakken aantal door de bakker in MadeFlow laten invullen**. Afgewezen door de eigenaar:
   hij vult het al in op de wekker en wil het niet twee keer doen.

## Gevolgen

**Positief**
- De winkelpot rekent met wat er echt uit de oven kwam, zonder extra handeling.
- De uitzondering blijft klein en controleerbaar: één route, vier velden, idempotent.

**Negatief / risico**
- Een gelekte credential kan nu ook valse bakken melden en zo de getoonde winkelstand ophogen.
- De ovencredential bedient twee routes in plaats van één.

**Mitigaties**
- De melding kan alleen "gebakken" van bestaande producten van de eigen bakkerij verhogen, binnen
  een bovengrens en een tijdvenster; zij raakt geen bestellingen, prijzen of klantgegevens.
- De bakker ziet "moest X, werd Y" op het scherm en kan elke stand tellen en corrigeren.
- Intrekken van de credential sluit beide routes direct.
