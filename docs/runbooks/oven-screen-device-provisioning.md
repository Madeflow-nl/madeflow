# OvenScreen-device provisionen en intrekken

> Status: het MadeFlow-commando is uitvoerbaar vanaf COMMIT_15. De firmware-USB-flow volgt in
> COMMIT_31. Voer de volledige deviceprocedure pas uit nadat beide commits groen zijn.

## Wanneer

Gebruik dit runbook bij een nieuw ovenscreen, periodieke credentialrotatie, intrekking, een
verloren apparaat, factory reset, wijziging van wifi of CA-trust en noodherstel na auth- of
netwerkuitval.

## Vereisten

- De schakelaar `oven_screen_enabled` staat aan voor de bakkerij (beheer, Lokale apparaten).
  Uit = `issue` weigert. Zie `docs/features/optionele-onderdelen.md`.

- [ ] Alle ovens en timers staan aantoonbaar stil voordat firmwareconfig of factory reset wijzigt.
- [ ] Fysieke toegang tot het juiste device en een vertrouwde USB-kabel.
- [ ] Toegang tot de juiste MadeFlow-omgeving en de exacte tenant-slug.
- [ ] De verwachte HTTPS-host, tenant-slug en CA-root zijn buiten dit runbook geverifieerd.
- [ ] COMMIT_15 en COMMIT_31 zijn gedeployd en hun tests zijn groen.
- [ ] Een unieke, niet-persoonlijke device-label is gekozen, bijvoorbeeld locatie plus schermrol.

Klopt een vereiste niet, stop. Gebruik geen tijdelijk zwakkere auth, HTTP of `setInsecure` om
verder te komen.

## Omgevingsgrens

Bevestig vóór ieder servercommando letterlijk de doelomgeving. Feature gebruikt de feature-host
en feature-composeconfig; productie gebruikt de productiehost en `docker-compose.prod.yml`.
Kopieer nooit een credential tussen omgevingen.

De definitieve managementcommandinterface is:

```text
python manage.py provision_oven_screen issue --tenant <tenant-slug> --label <unieke-label>
python manage.py provision_oven_screen revoke --tenant <tenant-slug> --device-id <id> --confirm
```

`issue` toont het ruwe secret eenmaal op stdout. `revoke` vereist tenant, exact device-id en
`--confirm`. Onbekende tenant, onbekend device, cross-tenant id, dubbele actieve label of
ontbrekende actie verandert niets.

De commandolaag vraagt nooit interactief om een secret en accepteert geen secret als argument.
Foutmeldingen gaan zonder credentialmateriaal naar stderr. Create en revoke lopen via dezelfde
service als de rest van MadeFlow en maken een `ActivityLog`-rij met veilige metadata.

## Nieuw device uitgeven

### Stap 1: sluit het device fysiek aan

Verbind alleen het bedoelde, timerloze device via USB. Noteer lokaal het serienummer of de
fysieke positie zonder credentialmateriaal. Controleer dat geen tweede ovenwekker aan dezelfde
werkplek hangt.

### Stap 2: geef één MadeFlow-credential uit

Voer in de juiste webcontainer het `issue`-commando uit met tenant en unieke label. Gebruik geen
shellredirect, `tee`, screenshot, chat, ticket of logcapture. Laat stdout alleen in de actieve,
vertrouwde terminal zien.

Verwacht twee regels: eerst tenant, device-id en label, daarna precies eenmaal het ruwe secret.
Kopieer alleen de tweede waarde rechtstreeks naar de USB-provisioningflow en wis terminalscrollback
na de overdracht. Bij iedere fout: niet opnieuw gokken met dezelfde label; controleer eerst tenant
en bestaande records. MadeFlow bewaart alleen de SHA-256-hash.

Verifieer het record daarna zonder secret of hash te tonen:

```text
python manage.py shell -c "from core.models import Tenant; from production.models import OvenScreenDevice; t=Tenant.objects.get(slug='<tenant-slug>'); print(list(OvenScreenDevice.objects.for_tenant(t).values('id','label','revoked_at')))"
```

### Stap 3: open de lokale USB-provisioningflow

Start op de vertrouwde werkplek de firmwareprovisioning voor het fysiek aangesloten device. De
flow vraagt achtereenvolgens om:

1. wifi-SSID;
2. wifi-wachtwoord;
3. exacte HTTPS-endpoint inclusief `/api/v1/oven-screen/week/`;
4. verwachte `tenant_slug`;
5. het eenmalig getoonde OvenScreen-secret;
6. de goedgekeurde CA-root of het goedgekeurde CA-bundle.

De waarden gaan rechtstreeks via USB naar NVS. Ze komen niet in broncode, buildflags,
PlatformIO-config, shellhistorie of een lokaal bestand. Sluit de MadeFlow-terminal zodra de
overdracht klaar is; het secret kan daarna niet opnieuw worden opgevraagd.

### Stap 4: herstart en verifieer

Start het device opnieuw en controleer op het diagnosescherm:

- juiste tenant-slug en endpoint-host;
- TLS-verificatie actief;
- HTTP 200 en `schema_version` 1;
- exact vier kaarten voor de juiste kalenderweek;
- laatste sync en `manifest_id` gevuld;
- geen auth-, tenant-, schema- of cachefout.

Controleer ook dat de serverresponse `Cache-Control: private, no-store` meldt en geen klant- of
orderdetails bevat. Noteer alleen datum, omgeving, tenant, device-id, label en uitkomst. Noteer
nooit secret, hash, Authorization-header of manifestbody.

## Credential roteren

### Stap 1: maak een opvolger

Geef met `issue` een nieuw record uit met een nieuwe unieke label. Gebruik bijvoorbeeld dezelfde
fysieke rol met een rotatiedatum. Het bestaande record blijft tijdelijk actief; één record krijgt
nooit twee secrets.

### Stap 2: provision de opvolger fysiek

Volg de USB-stappen hierboven en verifieer minimaal één succesvolle sync met het nieuwe
device-id. Houd de overlap zo kort mogelijk. Als provisioning faalt, blijft het oude credential
actief en trek je alleen het mislukte opvolgerrecord in.

### Stap 3: trek de voorganger in

Voer `revoke` uit met de oorspronkelijke tenant en het exacte oude device-id. Lees de bevestiging
volledig en gebruik pas daarna `--confirm`.

Verwacht: het oude record heeft `revoked_at`; een request met de oude credential geeft dezelfde
generieke 401 als iedere andere ongeldige credential. Het nieuwe device blijft synchroniseren.

## Device direct intrekken

Gebruik deze procedure bij verlies, diefstal, vermoeden van uitlezen of een onverklaarde
credentialfout.

1. Zoek device-id uitsluitend op tenant en bekende label in de operatoradministratie.
2. Voer direct `revoke --tenant <tenant-slug> --device-id <id> --confirm` uit.
3. Controleer dat `revoked_at` is gezet en nieuwe requests generiek 401 krijgen.
4. Laat de lokale cache op een verloren device als mogelijk gelekt gelden.
5. Geef alleen voor een fysiek gecontroleerd vervangend device een nieuw credential uit.

Intrekking vereist geen toegang tot het device. Maak een ingetrokken record nooit opnieuw actief;
rotatie en herstel gebruiken altijd een nieuw record.

## Factory reset

### Voor de reset

Stop alle timers, leg eventuele charge-status elders vast en trek het huidige devicecredential in.
Een factory reset is geen credentialrotatie: het serverrecord blijft anders geldig terwijl het
device zijn lokale kopie kwijt is.

### Resetinhoud

Wis wifi-config, endpoint, verwachte tenant, OvenScreen-secret, CA-trust, planningcache en lokaal
eventlog. Wis timerstate alleen via de afzonderlijke veilige timerherstelprocedure en nooit
tijdens een lopende charge.

### Na de reset

Geef een nieuw credentialrecord uit en volg de volledige nieuw-deviceprocedure. Hergebruik geen
oude secret, NVS-dump of complete flashbackup met provisioningwaarden.

## CA-trust wijzigen

- Provision een vertrouwde root-CA of bewust beheerd CA-bundle, geen los leaf-certificaat zonder
  vooraf vastgelegde rotatieprocedure.
- Controleer hostnaamvalidatie en geldigheidsperiode na herstart.
- Redirects naar een andere host worden geweigerd, ook als die host een geldig certificaat heeft.
- Verwijder de oude CA pas nadat een sync via de nieuwe trustketen is bewezen.
- Bij mislukking: herstel de laatst bewezen CA fysiek via USB. Zet TLS nooit tijdelijk insecure.

## Noodbedrijf

### MadeFlow, wifi of DNS niet beschikbaar

Laat de laatste volledige cache staan. Het device toont `stale` na 30 minuten of `age_unknown`
zonder betrouwbare klok. Zonder geldige cache gebruik je de bestaande handmatige productiebron;
toon geen nullen als planning.

### Credential geweigerd

Controleer eerst omgeving, endpoint-host, tenant-slug, device-id en revocationstatus zonder het
secret te tonen. Is de oorzaak niet aantoonbaar herstelbaar, trek het record in en voer een
fysieke rotatie uit. Schakel niet over op Session, Basic, Bearer of DRF TokenAuthentication.

### TLS of CA faalt

Controleer klokbetrouwbaarheid, endpoint-host en CA-versie. Herstel via USB met een bewezen
trustanchor. Gebruik geen HTTP, redirectworkaround of `setInsecure`.

### Manifest of configuratie faalt

Behoud de laatste geldige cache. Meer of minder dan vier dagen, een oversize body, onbekend schema,
verkeerde tenant, ongeldige som of onverwacht veld wordt niet gedeeltelijk gebruikt. Herstel de
MadeFlow-config of software; provision geen nieuw secret voor een datafout.

## Verificatie na iedere operatie

- [ ] Het bedoelde device-id hoort bij exact één tenant en unieke actieve label.
- [ ] Het device synchroniseert via de verwachte HTTPS-host en CA.
- [ ] Het ontvangen manifest heeft de geprovisionde tenant-slug en exact vier dagen.
- [ ] Een ingetrokken voorganger krijgt generieke 401.
- [ ] Geen secret of hash staat in terminalscrollback-captures, logs, tickets of documentatie.
- [ ] De laatste geldige cache bleef bij alle fouttests intact.
- [ ] De operatornotitie bevat alleen datum, omgeving, tenant, device-id, label, actie en uitkomst.

## Feature-server E2E

Voer deze proef alleen uit op de feature-server en met herkenbare, unieke testlabels. Gebruik het
echte `provision_oven_screen`-commando voor uitgifte en intrekking, maar vang de uitvoer uitsluitend
in procesgeheugen op. Print of bewaar alleen statuscodes, tellingen, responsegrootte en veilige
headers. Een raw secret, hash, Authorization-header of manifestbody hoort nooit bij het bewijs.

De reproduceerbare volgorde is:

1. Bevestig feature-omgeving, gedeployde gitcommit, gezonde webcontainer en exacte testtenant.
2. Bewaar van iedere bestaande afhaallocatie de actieve status in geheugen.
3. Activeer tijdelijk een bestaande locatieconfiguratie met exact vier expliciete `open_days`.
4. Issue een eerste uniek testdevice en controleer via de echte HTTP-route status 200, vier dagen,
   strikte velden, veilige headers, maximale bodygrootte en afwezigheid van PII-sleutels.
5. Meet de view na tenantresolutie. Authenticatie plus manifestbouw gebruikt maximaal negen
   queries, ook wanneer de catalogus productvarianten bevat.
6. Issue een opvolger. Controleer dat dezelfde eerste credential op een andere tenanthost 401
   krijgt.
7. Trek de voorganger in. Controleer 401 voor de voorganger en 200 voor de opvolger.
8. Trek in een gegarandeerd cleanupblok ieder nog actief testdevice in en herstel alle opgeslagen
   locatieactivaties exact.
9. Controleer dat geen actieve testlabel overblijft. Behoud ingetrokken records en ActivityLogs als
   auditmetadata.

Op 2 september 2026 slaagde deze procedure op de feature-server met vier dagen, 840 responsebytes,
exact negen queries, generieke 401 voor verkeerde host en ingetrokken credential, en 200 voor de
opvolger. De tijdelijke locatieactivatie is volledig hersteld en beide testcredentials zijn
ingetrokken.

## Rollback

Bij mislukte eerste provisioning trek je het nieuw aangemaakte record in en wis je de lokale
provisioningconfig via USB. Bij mislukte rotatie behoud je de bewezen voorganger totdat de
opvolger werkt; trek het mislukte opvolgerrecord in. Is de voorganger al ingetrokken, maak die
niet opnieuw actief maar geef na diagnose een nieuw record uit.

Als de route zelf onveilig of instabiel blijkt, trek alle betrokken OvenScreen-records per tenant
in en schakel de route uit. Devices blijven op hun laatste geldige lokale snapshot of gaan naar
`absent`; er is geen zwakkere authfallback.

Breekt een feature-server E2E-proef halverwege af, rond dan geen nieuwe request meer af voordat de
cleanup is uitgevoerd. Trek ieder door de proef uitgegeven actief record in, herstel per locatie
de vooraf opgeslagen actieve status en controleer beide resultaten. Verwijder geen ingetrokken
records of ActivityLogs en maak een voorganger nooit opnieuw actief. Is de oorspronkelijke
locatiestatus niet betrouwbaar vastgelegd, stop dan en laat een operator de juiste featureconfig
vaststellen in plaats van een waarde te gokken.

## Waarschuwingen

- **Niet** het ruwe secret opslaan, herhalen, mailen, fotograferen of in een commandoregel zetten.
- **Niet** een credential tussen feature en productie kopiëren.
- **Niet** tenant of endpoint uit het secret afleiden; beide zijn afzonderlijk geprovisiond.
- **Niet** factory resetten of flashen terwijl een timer of charge loopt.
- **Niet** een volledige NVS- of flashdump van een geprovisiond device delen.
- **Controleer** altijd fysieke device-identiteit, tenant, host en device-id vóór intrekking.

## Bronnen

- `docs/features/ovenwekker-productiecockpit.md`
- `docs/adr/0013-oven-screen-device-auth.md`
- `docs/plans/PLAN_OVENWEKKER_PRODUCTIECOCKPIT.md`
- `production/management/commands/provision_oven_screen.py` na COMMIT_15
