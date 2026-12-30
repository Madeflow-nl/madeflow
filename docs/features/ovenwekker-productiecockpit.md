# Ovenwekker productiecockpit

> Status: MadeFlow-contract, endpoint en operationele E2E zijn voltooid tot en met COMMIT_16.
> De firmware-implementatie volgt vanaf COMMIT_17.

## Wat

Een vast ovenscreen leest iedere vijf minuten één compact weekmanifest uit MadeFlow. Het
manifest bevat precies vier productiedagen uit de huidige lokale kalenderweek, met per dag het
aantal stuks, distinct bestellingen, besteld versus voorraad en de niet-nul productregels.

De route is alleen voor de fysieke ovenwekker. Zij maakt of wijzigt geen order-, voorraad- of
productiedata. De enige MadeFlow-writes binnen deze feature zijn operatoracties voor uitgifte en
intrekking van een devicecredential, buiten het GET-requestpad.

## Bronnen van waarheid

- `production.services._production.get_production_context()` levert `order`, `stock`, `total`
  en de bestaande categorie-, familie- en productvolgorde.
- De gedeelde relevante-orderregelscope uit COMMIT_4 bepaalt zowel productieaantallen als de
  distinct ordertelling. Geen tweede status- of uitsluitingslijst in de ovenservice.
- Actieve `PickupLocation`-records en hun expliciete `open_days` bepalen de reguliere
  fulfilmentdagen. `production_lead_days` zet iedere fulfilmentdatum om naar productiedatum.
  Een tijdelijke locatie (`available_from`/`available_until`, bijvoorbeeld een extra kerstdag)
  telt alleen mee voor fulfilmentdatums binnen haar periode (`PickupLocation.is_within_period`).
  Valt zo'n extra dag binnen de week, dan zijn er vijf dagen en faalt het manifest gesloten.
- `announcements.services.blocked_dates_for()` bepaalt tijdelijke, tenantbrede en
  locatiegebonden sluitingen.
- ADR-0013 bepaalt authenticatie, tenantbinding, revocation, logging en rollback.

### Gedeelde relevante-orderregelscope

`production.services.order_scope.relevant_production_order_lines()` is vanaf COMMIT_4 de enige
scope voor orderregels die productie en distinct ordertelling mogen voeden. Iedere caller geeft
expliciet tenant, inclusieve `date_from` en inclusieve `date_to` mee. De helper is lui en bevat
geen fallback.

Vanaf COMMIT_5 bouwt `get_production_context()` zijn orderaggregaat rechtstreeks op deze helper.
Voorraadquery, actieve productset, groepering, sortering en het vaste vierquerybudget zijn daarbij
ongewijzigd gebleven. De latere distinct ordertelling gebruikt exact dezelfde helper.

De scope accepteert alleen `processing`, `ready_pickup`, `ready_shipping` en `completed`, met een
niet-lege productiedatum binnen het bereik. Zij sluit productloze vrije regels, inactieve
producten, `exclude_from_production`, verzendkostenproducten, open kassatafels en split-parents
uit. Een bezorgorder met een echte productregel mag wel meetellen. Een ontbrekende tenant of een
omgekeerd datumbereik faalt gesloten voordat een queryset wordt geëvalueerd.

### Credentiallevenscyclus

De koppeling staat per bakkerij achter de schakelaar `oven_screen_enabled` (standaard uit,
zie [optionele-onderdelen.md](optionele-onderdelen.md)). Uit = aanmelden wordt geweigerd en
elk credential, ook een geldig, krijgt de afwijzing van een onbekend credential.

`production.services.oven_screen_device` is de enige servicelaag voor uitgifte, authenticatielookup
en intrekking. Uitgifte genereert 32 random bytes en codeert die als `ovs_` plus 43 URL-safe
tekens. Dit levert 256 bits entropie. Alleen de SHA-256-hash staat in `OvenScreenDevice`; het ruwe
secret bestaat uitsluitend in het eenmalige issueresultaat en is verborgen in diens representatie.

Create en revoke zijn atomische writes en maken elk precies een `ActivityLog` met alleen tenant,
actie, intern device-id en niet-persoonlijk label. Een mislukte auditlog rolt de modelmutatie terug.
Secret en hash staan nooit in targetlabel, changes of loggercontext. Een al ingetrokken, onbekend of
cross-tenant device wijzigt niets en veroorzaakt geen auditrij.

De authentificatielookup accepteert alleen het exacte issuerschema, vereist vooraf een hosttenant
en zoekt met een tenantgescope query naar een niet-ingetrokken hash. Lege, malformed, onbekende,
ingetrokken en cross-tenant secrets leveren intern allemaal `None`. Een geldige lookup gebruikt
maximaal een query en schrijft geen last-seen, teller of activitylog.

## HTTP-contract V1

- Route: `GET /api/v1/oven-screen/week/` op de geprovisionde tenant-host.
- Queryparameters en requestbody: niet toegestaan en niet nodig in V1.
- Authenticatie: exact `Authorization: OvenScreen <secret>` volgens ADR-0013.
- Permission: uitsluitend de dedicated OvenScreen-principal. Een medewerkersessie geeft geen
  toegang tot deze route.
- Rate limit: `30/m` per bron-IP, alleen voor GET, met blokkerend gedrag.
- Succes: HTTP 200, `Content-Type: application/json; charset=utf-8` en een ongecomprimeerde
  UTF-8-body van maximaal 131.072 bytes.
- Iedere response bevat `Cache-Control: private, no-store` en `X-Content-Type-Options: nosniff`.
  De lokale firmwarecache is een expliciete devicefunctie en geen HTTP-cache.
- Andere methodes leveren 405. Er bestaat geen aliasroute en geen onversieerde route.

### Veilige foutklassen

| HTTP | Code | Betekenis voor het device |
|---:|---|---|
| 401 | `authentication_failed` | Ontbrekende, malformed, onbekende, ingetrokken of cross-tenant credential. |
| 403 | `forbidden` | Expliciete permission of IP-rate-limit weigert de request. |
| 404 | geen API-body vereist | De host wordt niet als tenant-host herkend. |
| 405 | `method_not_allowed` | Een andere methode dan GET is gebruikt. |
| 503 | `planning_unavailable` | Configuratie, limiet, query of interne manifestbouw faalt gesloten. |

Alle gevallen binnen een rij hebben dezelfde minimale foutbody: `{"code":"<code>"}`. Een fout
bevat geen tenant-, device-, secret-, hash-, product-, klant- of orderdetail. De firmware bewaart
bij iedere fout de laatst volledig geldige snapshot.

`OvenScreenAuthentication` accepteert exact twee headerdelen met de hoofdlettergevoelige scheme
`OvenScreen`. De hostmiddleware moet vooraf een echte tenant hebben gezet; alleen binnen die
tenant volgt maximaal een hashlookup. Alle andere schemes, ontbrekende of malformed waarden,
onbekende, ingetrokken en cross-tenant credentials geven dezelfde `authentication_failed`-fout en
challenge. Een succes levert alleen een frozen `OvenScreenPrincipal` met intern device-id en
tenant-id. `request.auth` blijft leeg en geen principalrepresentatie bevat label, secret of hash.

`OvenScreenWeekView` houdt de HTTP-laag bewust dun: dedicated authenticatie en permission,
`30/m` per bron-IP, serviceaanroep, strikte outputserialisatie en veilige responseheaders. De
view registreert in deze fase nog geen URL. Iedere manifestbouw- of serialisatiefout valt terug
op dezelfde minimale `planning_unavailable`-response zonder interne fouttekst.

## JSON-manifest

Voorbeeld zonder klant- of credentialdata:

```json
{
  "schema_version": 1,
  "manifest_id": "1b89f5c8-344c-4f83-b41c-8dcf39c32874",
  "tenant_slug": "bakkerij-demo",
  "generated_at": "2026-09-02T12:26:00Z",
  "timezone": "Europe/Amsterdam",
  "week_start": "2026-08-31",
  "week_end": "2026-09-07",
  "data_state": "current",
  "days": [
    {
      "production_date": "2026-09-03",
      "fulfilment_date": "2026-09-03",
      "status": "open",
      "total": 168,
      "ordered": 141,
      "stock": 27,
      "order_count": 24,
      "products": [
        {"name": "Desembrood", "total": 168, "ordered": 141, "stock": 27}
      ]
    },
    {
      "production_date": "2026-09-04",
      "fulfilment_date": "2026-09-04",
      "status": "open",
      "total": 0,
      "ordered": 0,
      "stock": 0,
      "order_count": 0,
      "products": []
    },
    {
      "production_date": "2026-09-05",
      "fulfilment_date": "2026-09-05",
      "status": "closed",
      "total": 0,
      "ordered": 0,
      "stock": 0,
      "order_count": 0,
      "products": []
    },
    {
      "production_date": "2026-09-06",
      "fulfilment_date": "2026-09-06",
      "status": "open",
      "total": 82,
      "ordered": 70,
      "stock": 12,
      "order_count": 11,
      "products": [
        {"name": "Rozijnenbrood", "total": 82, "ordered": 70, "stock": 12}
      ]
    }
  ],
  "warnings": []
}
```

### Topniveauvelden

| Veld | Contract |
|---|---|
| `schema_version` | Integer, exact `1`. Een veldwijziging die V1 breekt vereist een nieuwe versie. |
| `manifest_id` | Lowercase UUIDv4. Identificeert deze response, niet de inhoud of een order. |
| `tenant_slug` | Exact de slug die fysiek op het device is geprovisiond. Maximaal 50 ASCII-tekens. |
| `generated_at` | RFC3339 UTC op hele seconden, met afsluitende `Z`. |
| `timezone` | Exact `Europe/Amsterdam` in V1. |
| `week_start` | ISO-datum van maandag, inclusief. |
| `week_end` | ISO-datum van de volgende maandag, exclusief. |
| `data_state` | Exact `current` op een succesvolle serverresponse. Lokale cachestates staan hieronder. |
| `days` | Exact vier dagobjecten, strikt oplopend op `production_date`. |
| `warnings` | Nul tot en met zeven waarschuwingen, oplopend op datum en daarna code. |

Onbekende of ontbrekende velden maken het hele manifest ongeldig. Dit is bewust strikt: een
nieuw veld of enum vraagt een schemawijziging en parserupdate, zodat PII niet ongemerkt op het
device kan landen.

`api.serializers.oven_screen.OvenScreenManifestSerializer` en zijn drie geneste serializers
leggen deze allowlist concreet vast. Zij valideren zowel inkomende typed data als de uiteindelijke
representatie; onbekende velden worden dus nooit stil weggefilterd. De serializer bewaakt exacte
enums, lowercase UUIDv4, UTC op hele seconden, 32-bit grenzen, vier dagen, zeven waarschuwingen,
128 productregels en 80 UTF-8-bytes. Kalenderselectie en productiequery's blijven buiten deze laag.

### Dag en productregel

- `production_date` ligt in `[week_start, week_end)` en is uniek binnen `days`.
- `fulfilment_date` is `production_date + production_lead_days` en mag daardoor in de volgende
  kalenderweek liggen.
- `status` is exact `open` of `closed`.
- `total`, `ordered`, `stock` en `order_count` zijn integers van 0 tot en met 2.147.483.647.
- Altijd geldt `total == ordered + stock`.
- `order_count` telt distinct echte `Order.id`-waarden die via de gedeelde orderregelscope aan
  deze productiedatum bijdragen. Meerdere regels uit één order tellen eenmaal.
- Voorraad verhoogt `stock` en `total`, maar nooit `order_count`.
- `products` bevat maximaal 128 regels en alleen regels met `total > 0`.
- Een productnaam is niet leeg en maximaal 80 bytes na UTF-8-codering. Te lang betekent dat het
  complete manifest faalt; de naam wordt niet afgekapt.
- Per product geldt opnieuw `total == ordered + stock` en dezelfde integergrens.
- Productsortering volgt de bestaande productiecontext: categorievolgorde, families met het
  hoofdproduct vóór varianten en daarna de bestaande productvolgorde. Firmware hersorteert niet.
- De productsommen zijn exact gelijk aan de vier dagtotalen. Een afwijking faalt gesloten.

Een open nuldag blijft een kaart met echte nullen. Een gesloten dag blijft eveneens een vaste
kaart. Bestaat toch werk op een gesloten kaart, dan blijven de echte aantallen zichtbaar en komt
er verplicht een `work_on_closed_day`-waarschuwing.

### Waarschuwingen

Een waarschuwing bevat exact `code`, `production_date`, `total`, `ordered`, `stock` en
`order_count`. De totalen volgen dezelfde regels en grenzen als een dagkaart.

- `work_on_closed_day`: werk bestaat op een van de vier vaste, tijdelijk gesloten kaarten.
- `work_outside_planning`: relevante productie bestaat binnen de productiekalenderweek op een
  datum die geen van de vier kaarten is. Het wordt nooit een vijfde kaart.

Waarschuwingen bevatten geen vrije tekst, sluitingsreden, locatie, productlijst of orderdetail.
Per combinatie van code en datum bestaat maximaal één geaggregeerde waarschuwing.

## Manifest versie 2 (ADR-0017)

`GET /api/v1/oven-screen/week/?schema_version=2` levert hetzelfde manifest met `schema_version`
exact `2` en per productregel het veld `product_id` (integer, groter dan nul). Zonder parameter
blijft het antwoord versie 1, ongewijzigd en zonder identifiers, zodat bestaande firmware
doorwerkt. Een onbekende waarde geeft `400` met `{"code": "invalid_request"}`. Versie 2 kost
evenveel queries als versie 1 en vraagt dezelfde credential. Het product-id is nodig om een
afgeronde bak te melden zonder op de naam te leunen; zie `docs/features/winkelpot.md`.

## Een afgeronde bak melden (ADR-0017)

`POST /api/v1/oven-screen/bakes/` met dezelfde `Authorization: OvenScreen <secret>` en een
JSON-body met exact vier velden:

| Veld | Regel |
|---|---|
| `product_id` | Het `product_id` uit manifest versie 2; product van de eigen bakkerij. |
| `quantity` | Integer, 1 tot en met 2000. |
| `completed_at` | UTC met hele seconden en afsluitende `Z`; niet in de toekomst, hooguit twee dagen oud. |
| `bake_id` | 8 tot 64 tekens uit `A-Z a-z 0-9 _ -`; door het apparaat gekozen, stabiel over herstarts. |

Antwoorden: `201 {"code": "recorded"}`, `200 {"code": "already_recorded"}` als het `bake_id` al
bestaat (er verandert dan niets), `400 {"code": "invalid_request"}` bij elke ongeldige invoer,
`401 {"code": "authentication_failed"}`, `403 {"code": "forbidden"}` (ook bij de rem van 60
requests per minuut per IP, die elke poging telt) en `405` voor alles behalve POST. Nabakken en
een afgebroken bak stuurt het apparaat niet.

## Dagselectie en sluitingen

1. Bepaal `week_start` als maandag 00:00 in `Europe/Amsterdam`; `week_end` is de volgende maandag.
2. Selecteer uitsluitend actieve locaties van de requesttenant.
3. Vereis per actieve locatie een niet-lege lijst met unieke ISO-weekdagen 1 tot en met 7.
   De algemene modelbetekenis "leeg is onbeperkt" is voor dit apparaat te dubbelzinnig en faalt
   daarom gesloten.
4. Scan fulfilmentdatums waarvan `fulfilment_date - production_lead_days` binnen de huidige
   productiekalenderweek valt.
5. Neem de union van regulier open fulfilmentdagen, zet ze om naar productiedagen en dedupliceer.
6. Vereis exact vier unieke productiedagen. Geen actieve locatie, minder of meer dan vier dagen
   of ongeldige locatieconfiguratie levert `planning_unavailable`.
7. Sorteer de vier kaarten chronologisch. Een verstreken dag blijft zichtbaar tot de wissel op
   maandag 00:00 lokale tijd.
8. Pas tijdelijke sluitingen pas daarna toe. Een kaart is `closed` als iedere relevante locatie
   voor de fulfilmentdatum is gesloten. Zodra één relevante actieve locatie open blijft, blijft
   de kaart `open`.

DST volgt de IANA-zone. Er wordt nooit met een vaste UTC-offset gerekend. Weekdatums zijn lokale
datums; alleen `generated_at` is UTC.

`production.services.oven_screen.select_oven_screen_week()` legt deze selectie vanaf COMMIT_9
typed vast. De service leest actieve locaties in een tenantgescope query, weigert lege, dubbele of
malformed `open_days`, scant alle zeven fulfilmentmogelijkheden na lead-timeverschuiving en eist
exact vier unieke productiedatums. `OvenScreenWeekSelection.production_dates` maakt later werk
buiten de vier kaarten detecteerbaar zonder nu al productie te aggregeren.

Sluitingen worden pas na de reguliere selectie in maximaal twee bounded queries toegepast. Een
tenantbrede sluiting blokkeert alle relevante locaties; een locatiesluiting alleen haar gekoppelde
locatie. De kaart krijgt pas `closed` als alle locaties die haar normaal openhouden geblokkeerd
zijn. Titel, body en locatiegegevens komen niet in de typed selectie terecht.

## Data- en connectivitystates op het device

`data_state` in een vers servermanifest is altijd `current`. De firmware berekent los daarvan:

- `current`: volledige geldige snapshot voor de huidige week, laatste succesvolle sync maximaal
  30 minuten oud en de klok betrouwbaar.
- `stale`: dezelfde geldige snapshot is ouder dan 30 minuten. De data blijft zichtbaar met het
  tijdstempel van de laatste succesvolle sync.
- `age_unknown`: snapshot en CRC zijn geldig, maar een betrouwbare klok ontbreekt. De firmware
  claimt geen leeftijd en zet het timersscherm vooraan.
- `absent`: geen volledige geldige snapshot voor de te tonen week. Toon nooit verzonnen nullen.

Connectivity is een aparte enum: `online`, `syncing` of `offline`. Tijdens sync blijft een
geldige cache zichtbaar. Een parser-, netwerk-, auth-, TLS-, configuratie- of serverfout vervangt
de cache nooit. Op maandag mag een snapshot van de vorige week niet als huidige week worden
getoond; hij mag alleen voor diagnose bewaard blijven.

## Privacy- en beveiligingsgrens

Toegestaan zijn tenant-slug, productiedatums, productnamen en geaggregeerde aantallen. Verboden
zijn klantnaam, adres, e-mail, telefoon, ordernummer, order-id, orderregel-id, klant-id,
locatienaam, locatieadres, vrije notities, sluitingsbody, device-id, secret en secret-hash.

De service en serializer bouwen uitsluitend de allowlist hierboven. De GET schrijft geen
`last_seen_at`, auditrij, teller of andere modelstatus. Logs bevatten hooguit request-id, route,
status, timing, responsegrootte en na succesvolle auth een intern device-id. Headers, secrets,
hashes en manifestinhoud worden niet gelogd.

## Budgetten en verplichte tests

- Manifestservice: exact maximaal acht queries voor zowel lege als volle weken.
- Authenticatie: maximaal één tenantgescope query en geen write.
- Complete endpoint: maximaal negen queries na tenantresolutie.
- Response: maximaal 131.072 ongecomprimeerde UTF-8-bytes, nooit stil afkappen.
- Tests gebruiken `FrozenTimeMixin`, twee echte tenants en de DST-, maandag- en sluitingsranden.
- Tests bewijzen distinct orders, voorraad zonder order, nuldag, gesloten werk, buitenwerk,
  exacte sortering, maxima, sominvarianten, PII-afwezigheid en behoud van de laatste cache.
- HTTP-tests bewijzen GET-only, authvormen, verkeerde host/tenant, revocation, rate limit,
  no-store, content-type en dezelfde veilige foutbody per foutklasse.

Vanaf COMMIT_10 bouwt `build_oven_screen_manifest()` alle vier kaarten in een call. De centrale
productiecontext levert dezelfde categorie-, familie- en productvolgorde; dezelfde gedeelde
orderregelscope telt distinct orders in een extra groepsquery. Nulproducten verdwijnen alleen uit
detail, nooit uit dagtotalen. Werk op een gesloten kaart en werk op een niet-geselecteerde weekdag
worden vaste, secret- en PII-vrije waarschuwingen.

Eigen en geërfde parentcategorieën komen samen uit één tenantgescope mappingquery. Daardoor blijft
het vierquerybudget van de productiecontext ook bij echte productvarianten invariant; een aparte
`parent__categories`-prefetch mag het ovenendpoint niet boven negen queries brengen.

Het gemeten budget is exact acht queries voor zowel een lege als volle productieweek: locaties een,
sluitingen twee, productiecontext vier en distinct orders een. Overschrijding van 32-bit tellingen,
128 regels per dag, 80 UTF-8-bytes per naam of 131.072 responsebytes faalt het gehele manifest;
er wordt niets afgekapt en geen gedeeltelijk resultaat teruggegeven.

## Feature-serverbewijs

Op 2 september 2026 is de volledige V1-route op de MadeFlow-feature-server beproefd met de
gedeployde `feature`-commit `eb222aa10`. De proef gebruikte de tenanthost van de featuretesttenant
en twee eenmalige testcredentials die via het echte managementcommando zijn uitgegeven en
ingetrokken. Secrets, hashes, Authorization-headers en manifestinhoud zijn niet vastgelegd.

De gecontroleerde uitkomst was:

- HTTP 200 via Caddy en Gunicorn op de tenantgebonden V1-route;
- exact vier chronologisch gesorteerde dagkaarten en de exacte topniveau-allowlist;
- 840 ongecomprimeerde responsebytes, onder de grens van 131.072 bytes;
- `Content-Type` JSON, `Cache-Control: private, no-store` en
  `X-Content-Type-Options: nosniff`;
- exact negen databasequeries na tenantresolutie, inclusief authenticatielookup;
- geen verboden klant-, adres-, telefoon- of e-mailsleutels in het manifest;
- een geldig credential op een andere tenanthost gaf de generieke 401;
- na rotatie gaf het ingetrokken credential 401 en bleef de opvolger 200 geven.

Voor de deterministische vierdagenproef werd alleen de actieve status van bestaande
feature-afhaallocaties tijdelijk aangepast. De exacte beginstatus is in geheugen bewaard en in
een gegarandeerd cleanupblok hersteld. Beide tijdelijke credentialrecords zijn ingetrokken en
als auditmetadata behouden; er bleef geen actieve testlabel achter. De aanvankelijke E2E-run
toonde tien queries bij een productvariant. De categorieophaalroute is daarop teruggebracht tot
een tenantgescope mappingquery en met een regressietest vastgezet, waarna dezelfde proef exact
negen queries mat.

De bewijsprocedure is reproduceerbaar zonder gevoelige uitvoer: bevestig eerst omgeving en
gedeployde commit, leg de huidige locatieactivatie in geheugen vast, configureer tijdelijk exact
vier dagen, issue twee uniek gelabelde testdevices met output uitsluitend in geheugen, voer de
contract-, host-, query- en rotatiechecks uit en trek in een `finally`-blok alle testdevices in.
Herstel daarna iedere locatieactivatie en bewijs dat geen testlabel actief bleef. Een mislukte
assertie mag cleanup nooit overslaan.

## Wat niet

- Geen mutatie van orders, voorraad, productievoortgang of planning vanaf het apparaat.
- Geen Session, Basic, Bearer of DRF TokenAuthentication op deze route.
- Geen queryparameters, paginering, vijfde kaart of stil afgekapt productdetail.
- Geen nieuwe productiescope naast de gedeelde MadeFlow-scope.
- Geen compile-time wifi- of devicecredentials en nooit TLS zonder CA-validatie.

## Bronnen

- `docs/adr/0013-oven-screen-device-auth.md`
- `docs/runbooks/oven-screen-device-provisioning.md`
- `docs/plans/PLAN_OVENWEKKER_PRODUCTIECOCKPIT.md`
- `production/services/_production.py`
- `announcements/services.py`
- `orders/models/location.py`
