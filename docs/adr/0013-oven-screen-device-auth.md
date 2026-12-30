# ADR-0013: Dedicated OvenScreen-device-auth voor een GET-only productieroute

- **Status**: Geaccepteerd
- **Datum**: 2026-09-02
- **Context**: De fysieke ovenwekker moet zelfstandig een read-only weekmanifest uit MadeFlow ophalen zonder medewerkersessie, terwijl de session-only DRF-regel voor alle overige routes intact blijft.

## Context

MadeFlow gebruikt voor DRF globaal uitsluitend `SessionAuthentication`. Die keuze beschermt
medewerkersroutes met dezelfde sessie-, tenant- en 2FA-gates als de backoffice. Basic en DRF
TokenAuthentication zijn in productiecode expliciet verboden door de auth-entrypointguard.

De ovenwekker is geen medewerkerbrowser. Het apparaat moet na provisioning zonder interactieve
login precies één versieerbare GET-route kunnen lezen:
`/api/v1/oven-screen/week/`. Een sessiecookie op het apparaat zou een menselijke sessie en de
bijbehorende bevoegdheden onnodig naar vaste hardware kopiëren. De normale session-only regel
kan het apparaat daarom niet bedienen.

Dit vraagt om een uitzonderingspad. Dat pad mag de bestaande DRF-default niet verbreden, geen
alternatieve algemene API-ingang maken en geen kassa-identiteit hergebruiken. De uitzondering
moet aantoonbaar beperkt blijven tot één authenticator op één route.

ADR-0002 bepaalt dat DRF-serializers de Form-laag voor JSON-endpoints zijn. Dat blijft gelden
voor de outputvalidatie van het weekmanifest, maar beslist niets over apparaatauthenticatie.
Dit ADR vult uitsluitend die auth-grens in.

Het bestaande `KassaTrustedDevice` levert bruikbare veiligheidsprincipes: een hoge-entropie
secret, alleen een SHA-256-hash in de database, tenantgescope lookup en intrekken via
`revoked_at`. Het kassamodel zelf is geen geschikt ovenmodel. Het is gekoppeld aan een
medewerker, sessiecookie, PIN-unlock, user-agent, gebruiksmetingen en betaalterminalkeuze.

## Beslissing

### Regel 1: één eigen authenticatieschema op één GET-route

De ovenroute gebruikt exact deze header:

```http
Authorization: OvenScreen <secret>
```

De schemanaam is hoofdlettergevoelig en exact `OvenScreen`. De header bevat exact één
credentialwaarde. Lege, ontbrekende, malformed of anders geschematiseerde headers falen.
`Bearer`, `Basic`, `Token` en `Session` worden niet als ovencredential geaccepteerd.

De authenticator staat expliciet op de ovenview. Hij wordt niet toegevoegd aan
`REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"]` en wordt niet gebruikt op een tweede route.
De globale session-only default blijft ongewijzigd voor alle bestaande en toekomstige routes.

De auth-entrypointguard krijgt eerst generieke ondersteuning voor expliciete custom-auth
uitzonderingen. Zodra de route bestaat, registreert dezelfde routecommit precies de combinatie
van route en authenticator. Een custom authenticator zonder zo'n registratie faalt de guard.

### Regel 2: een dedicated device en principal

Een credential hoort bij een eigen `OvenScreenDevice` binnen de productiecontext. Het apparaat
is geen Django `User`, geen `TenantStaff`, geen `KassaTrustedDevice` en er wordt geen bestaande
kassaprincipal of kassacookie hergebruikt.

Na succesvolle authenticatie levert de authenticator een minimale dedicated principal op die
alleen de identiteit van het geauthenticeerde ovenscherm draagt. De principal kan als
geauthenticeerd worden herkend door de expliciete ovenpermission, maar verleent geen staff-,
model- of sessierechten. Buiten de ovenroute heeft hij geen betekenis.

De view gebruikt een eigen, expliciete permission. Een generieke `IsAuthenticated`-toekenning
zonder controle op het OvenScreen-principaltype is niet voldoende, omdat die per ongeluk een
medewerkersessie toegang zou kunnen geven.

### Regel 3: secret wordt eenmalig uitgegeven en alleen gehasht opgeslagen

Provisioning genereert een hoge-entropie random secret en toont dit precies één keer aan de
operator. Het ruwe secret wordt alleen op het apparaat opgeslagen via het provisioningproces.
MadeFlow bewaart uitsluitend de SHA-256-hash en niet het ruwe secret, een herstelbare
versleutelde variant of een herkenbaar fragment ervan.

Een authenticatielookup hasht de ontvangen credential en zoekt met maximaal één query naar een
niet-ingetrokken device binnen de al vastgestelde requesttenant. Een willekeurig gegenereerd
secret heeft voldoende entropie voor deze geïndexeerde hashlookup. Wachtwoordhashing is hier
niet nodig en zou de begrensde apparaatroute onnodig duur maken.

Het secret verschijnt nooit in databasevelden buiten de hash, exceptions, responses,
testfixtures, metrics of logregels. Ook de hash wordt niet gelogd: die is een stabiele
credentialidentifier en hoort niet in operationele logs.

### Regel 4: hosttenant en devicetenant moeten exact overeenkomen

De bestaande tenantmiddleware bepaalt de tenant uit de aangevraagde host. Authenticatie zoekt
uitsluitend binnen die tenant. Er is geen globale credentiallookup gevolgd door tenantkeuze en
geen fallback naar een andere tenant.

Een geldig secret van tenant A faalt dus op de host van tenant B. Ook een niet-bestaande tenant,
een ontbrekende requesttenant of een inconsistent devicerecord faalt dicht. De credential mag
nooit bepalen welke tenant wordt geladen.

### Regel 5: alle credentialfouten geven dezelfde 401

Ontbrekend, leeg, malformed, onbekend, verkeerd geschematiseerd, ingetrokken en cross-tenant
leveren aan de caller dezelfde generieke HTTP 401 op. De response zegt niet of een device
bestaat, is ingetrokken of bij een andere tenant hoort. De challenge mag alleen de vaste
schemanaam `OvenScreen` noemen.

Autorisatiefouten na geldige apparaatauthenticatie mogen alleen ontstaan door de expliciete
routepermission en bevatten evenmin device- of tenantdetails. Interne fouten leveren een
generieke fail-closed response en openen geen fallback-authpad.

### Regel 6: authenticator en GET-view schrijven niets

Een request naar de weekroute is read-only. Authenticatie, permission, manifestservice en view
schrijven geen `last_seen_at`, teller, auditrij of andere modelstatus. Ook een mislukte request
veroorzaakt geen databasewrite.

Dit houdt de GET semantisch zuiver, maakt het querybudget voorspelbaar en voorkomt dat een
offline apparaat of aanval een write-hotspot maakt. Credential aanmaken, roteren en intrekken
zijn afzonderlijke operatoracties buiten het requestpad.

### Regel 7: logging stopt vóór de credential

Normale infrastructuurlogs mogen timestamp, route, statuscode, request-id en de al geldende
netwerkmetadata bevatten. Applicatielogs mogen een generieke auth-uitkomst vastleggen wanneer
dat operationeel nodig is. Ze bevatten nooit de `Authorization`-header, het ruwe secret, de
secret-hash of een foutdetail waarmee onbekend en ingetrokken zijn te onderscheiden.

Na succesvolle auth mag een intern device-id voor gerichte diagnose worden gebruikt, mits geen
secretmateriaal of PII wordt toegevoegd. Mislukte auth wordt niet alsnog aan een vermoed device
of label gekoppeld. Rate limiting gebeurt op de route en mag niet op de credentialwaarde
sleutelen.

### Regel 8: rotatie gebruikt een opvolgend credentialrecord

Rotatie maakt voor dezelfde tenant een nieuwe, afzonderlijke devicecredential aan. De operator
provisiont en verifieert de opvolger en trekt daarna het exacte voorgangerrecord in. Een korte,
bewuste overlap kan alleen bestaan doordat beide records tijdelijk actief zijn; één record
accepteert nooit twee secrets.

Er is geen automatische grace period en een ingetrokken credential wordt nooit opnieuw actief.
Bij verlies of vermoeden van lek trekt de operator het oude record direct in en provisiont een
nieuw record. Het oude record blijft met `revoked_at` bestaan voor audit, zonder raw secret.

### Regel 9: rollback sluit de uitzondering

Functionele rollback bestaat uit het intrekken van de betreffende devicecredentials en het
verwijderen of uitschakelen van de ovenroute. De globale session-only default hoeft daarvoor
niet te wijzigen.

Code-rollback verwijdert de routegebonden registratie, view en authenticator samen. De
auth-entrypointguard moet voorkomen dat alleen de registratie of alleen de expliciete authclass
achterblijft. Het apparaat valt dan terug op zijn lokale, laatst geldige planningcache; er komt
geen sessie-, Basic- of Token-fallback.

## Alternatieven overwogen

1. **SessionAuthentication met een technisch gebruikersaccount**. Afgewezen: dit kopieert een
   menselijke sessie en bredere bevoegdheden naar vaste hardware, raakt 2FA- en sessielifecycle
   en maakt de route niet aantoonbaar device-only.
2. **HTTP Basic Authentication**. Afgewezen: Basic is repositorybreed verboden omdat het axes,
   sessie- en 2FA-pad kan omzeilen. Een uitzondering zou een algemene wachtwoordingang openen.
3. **DRF TokenAuthentication**. Afgewezen: het is een breed, usergebonden tokenmechanisme en is
   samen met Basic expliciet verboden door de authguard.
4. **Bearer/JWT**. Afgewezen: claims, signing keys en expiratievernieuwing voegen complexiteit
   toe zonder voordeel voor één tenantgebonden read-only apparaatroute. Directe revocation is
   met een devicecredential eenvoudiger en voorspelbaarder.
5. **KassaTrustedDevice hergebruiken**. Afgewezen: de kassaprincipal, medewerkerkoppeling,
   cookie, PIN-state en terminalstate hebben een andere trust boundary. Koppeling zou rechten
   en lifecycle van twee apparaten onnodig vermengen.
6. **Globale custom authenticator toevoegen**. Afgewezen: dit maakt elk DRF-endpoint bereikbaar
   voor het nieuwe schema en verzwakt de bewezen session-only default.
7. **`last_seen_at` bij elke GET bijwerken**. Afgewezen: dit maakt een read-route tot een
   writepad, vergroot contention en breekt het afgesproken query- en faalgedrag.

## Gevolgen

**Positief**

- De ovenwekker krijgt één zelfstandig, intrekbaar credential zonder medewerkersessie.
- Tenantisolatie is onderdeel van de authenticatielookup en niet alleen van de manifestquery.
- De bestaande session-only norm en het verbod op Basic en DRF TokenAuthentication blijven
  ongewijzigd.
- Revocation en rollback zijn direct en vereisen geen globale settingswijziging.
- Het requestpad blijft read-only en heeft een begrensd authquerybudget.

**Negatief en risico**

- Er komt één extra authenticatiemechanisme dat apart getest, geregistreerd en beheerd moet
  worden.
- Een langlevend device-secret moet fysiek veilig worden geprovisiont en periodiek worden
  geroteerd.
- Verlies van het secret is niet herstelbaar. Dat is bewust: de operator moet een opvolger
  uitgeven en het oude record intrekken.
- Een fout in hosttenantresolutie moet dichtvallen; integratietests moeten die grens expliciet
  bewijzen.

**Verplichte bewaking**

- Tests bewijzen ontbrekende/malformed header, ander schema, onbekend secret, revocation,
  tenantmismatch, geldige dedicated principal en secretvrije logs.
- De authenticator doet maximaal één databasequery en geen write.
- Viewtests bewijzen uitsluitend GET, een generieke 401, expliciete permission, `no-store`,
  veilige foutresponses en afwijzing van Session, Basic, Token en Bearer.
- De auth-entrypointguard bewaakt zowel de globale session-only default als de exacte koppeling
  tussen ovenroute en custom authenticator.

## Bronnen

- `bakery_backoffice/settings/base.py:136` - globale session-only DRF-default.
- `tests/test_auth_entrypoints.py:192` en `tests/auth_entrypoint_checks.py:316` - bestaande
  authguard voor Session, Basic en DRF TokenAuthentication.
- `kassa/models.py:121` en `kassa/services/device_trust.py:35` - precedent voor gehashte,
  tenantgescope en intrekbare devicecredentials, zonder het kassamodel te hergebruiken.
- `docs/adr/0002-drf-serializer-als-form-equivalent.md` - serializer als DRF-buitendeur.
- `docs/plans/PLAN_OVENWEKKER_PRODUCTIECOCKPIT.md` - product- en uitvoeringsplan.
- `docs/commitplan/ovenwekker_productiecockpit/OVERVIEW.md` - volgorde en grenzen van de
  implementatiecommits.
