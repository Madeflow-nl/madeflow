# Volledige backoffice offline

**Status:** voorbereid, nog niet geïmplementeerd. Het gedrag, de bewijsvoorwaarden en de eerste inventaris
voor klanten, orders, herhalingen, administratie, stamgegevens, bakwerk, instellingen en overige routes zijn vastgelegd. Er is nog geen offline database of synchronisatie-API aan de productie-app toegevoegd.
Wel live als eerste, begrensde productiestappen (per bakkerij aan te zetten): [offline lezen](backoffice-offline-lezen.md)
van bestellingen en bakplanning (v2.154.0) en [kassa offline afrekenen](kassa-offline-afrekenen.md) (v2.156.0). C06/C07 bewijzen synthetische capture, publicatie en complete groepsactivatie; COMMIT_05 legt de
writerfamilies, externe effecten, herstelcontracten en synthetische proefopzet vast. C08 bewijst koude browserstart; C09 heeft native S/M-opslag en L-afwijzing gemeten, maar het volledige reservebudget blijft open. C10-15 zijn begrensd bewezen, inclusief native cryptografie/toegang, recepten/geld, ontvangstbewijzen en lokale wijzigingsketens. C09 en C16-20 blijven open; de productie-implementatie volgt apart.

## Gewenst gedrag

Een medewerker kan op een vooraf voorbereid apparaat de volledige toegestane
backoffice gebruiken wanneer internet of de centrale server onbereikbaar is.
Ook oude gegevens, documenten, nooit bezochte schermen, zoeken, berekeningen en
lokale bewerkingen blijven beschikbaar. Een volledige browserherstart behoudt het werk.

- Ieder apparaat werkt zelfstandig. Andere apparaten ontvangen lokale wijzigingen
  pas na geaccepteerde synchronisatie met de server.
- `Klaar voor offline` vereist alle benodigde gegevens en bestanden plus minstens
  zeven volledige dagen resterende toegang. De vervaldatum staat bij de details.
- Herstart of gebruikerswissel vraagt lokale ontgrendeling, ook zonder internet.
  Inactiviteit vergrendelt niet. Bewust uitloggen en verlopen toegang zijn aparte grenzen.
- Online staat een rustig statusicoon rechtsboven naast het belletje. Bij uitval
  wordt `Offline` zichtbaar. Eén klik toont gegevensouderdom en wachtende wijzigingen.
  Geen blijvende brede banner of automatisch geopend paneel.
- Een wijziging heet pas lokaal bewaard na geslaagde lokale opslag. Opslagfouten
  blijven bij de invoer zichtbaar. Ontbrekende gegevens worden niet als leeg of nul getoond.
- Terugkerende verbinding verwerkt wijzigingen zonder stille overschrijving of
  dubbele boeking. Een conflicterende wijziging blijft met een herstelpad zichtbaar.
- Mail, betalingen en andere externe opdrachten blijven apart klaargezet.
  Synchroniseren voert ze niet ongemerkt uit; controle en expliciete uitvoering blijven nodig.

Dit geldt voor klanten, producten, recepten, orders/herhalingen, productie/voorraad,
leveringen/sourcing/trace, administratie, rapporten, instellingen, content en uitvoer.
De route-/actieregistratie moet ook niet genoemde backofficefuncties opnemen.
Publieke webshop, afzonderlijke POS-origin en cross-tenant beheer zelf offline ombouwen
vallen buiten deze feature; hun gegevens en functies binnen de backoffice blijven inbegrepen.

## Ontwerp en huidige bestanden

De richting is een lokale applicatieschil, IndexedDB, expliciete snapshots en een
wijzigingenfeed boven bestaande domeinservices. De technische constructie moet eerst
worden bewezen. Nieuwe productie-input volgt DRF Serializer, domeinservice en dunne view.

- Hoofdplan: besluiten, architectuur, voortgang en grenzen.
- UI-anker: goedgekeurde compacte status.
- Bewijscontract: registerformat en proefcriteria.
- Register orders en klanten/geld: routes, acties en open bewijs uit COMMIT_02.
- Register stamgegevens en bakwerk: producten/recepten/productie/sourcing, gekoppelde acties en rekencontracten uit COMMIT_03.
- Register instellingen en overige ingangen: 27 tabs, afzonderlijke acties, onboarding en statische routeclassificatie uit COMMIT_04. De volledige domeindekking blijft open.
- Writers en effecten: indirecte mutaties, transactiegrenzen en verplichte effect-/herstelproeven uit COMMIT_05.
- Eerste commitreeks: inventaris en bewijsfase.
- Vervolgdekking: nog te specificeren productiebouw.

Het bestaande belletje staat in `templates/base.html`. De mockup simuleert gedrag;
UI-akkoord is geen bewijs van een werkende offline implementatie of een browserrender.

C08: `tests-browser/offline-proof/` bevat nu een afzonderlijk lokaal browserharnas,
publieke synthetische shell en Service Worker. Vierentwintig browserproeven slagen met Playwright 1.64.0
(eigen lock na aantoonbaar WebKit-cachedefect in 1.59.1). Dit bewijst twee nooit bezochte
proefroutes, netwerkoffline, serveruitval en netjes afgesloten browserprocessen heropenen.
Scope-/bewijs-/cachefouten weigeren toegang zonder de sentinel te wissen; ongeldige
opvolginvoer vervangt het bewaarde aantal niet. De localStorage-marker is geen domeindatabase
of toegangslease. Echte Safari/iPad en langere retentie blijven open. De HTML is een kale technische testfixture,
geen product-UI of uitwerking van het statusicoon. Definitieve UI-render blijft C17.

Uitvoeren na de eigen `npm ci` en browserinstallatie, vanaf de offline-worktree:
`tests-browser/offline-proof/node_modules/.bin/playwright test --config=tests-browser/offline-proof/config.js`.
Voor gescheiden browserbinaries kan `PLAYWRIGHT_BROWSERS_PATH` naar een eigen tijdelijke map
wijzen. `DEBUG=pw:browser` logt echte launches en proces-exits. De config maakt een verse
resultatenmap; elke proef start zijn eigen loopbackserver en eigen persistent profiel.
Geen Django, rootconfig, feature-login of echte credentials worden geladen.
De definitieve C08-run staat in `/private/tmp/offline-c08b-worktree.log`; bronhashes staan in de runlog.

## Hoe verifiëren

Begin met het register en het bewijscontract. Elke proef krijgt een vastgelegde
versie, omgeving, invoer, verwachte uitkomst, werkelijk resultaat en bewijsartefact.
PostgreSQL bewijst transacties; browserproeven bewijzen lokale opslag en echte herstart.
Vaste-kloktests bewijzen toegangsgrenzen; zeven echte dagen vereisen een aparte duurmeting.

C06/C07: twintig geïsoleerde proeven geslaagd; snapshot/feed, complete groepen en behoud van lokaal werk zijn synthetisch bewezen.
C08: 24 synthetische browserproeven geslaagd. Applicatietests, fysieke referentieapparaten,
volumemetingen en product-renderbewijs zijn nog niet vastgesteld. De vaste synthetische volumes en geïsoleerde proefomgeving zijn
gespecificeerd; de minimale C06/C07-proeven zijn uitgevoerd. De volledige feature is pas gereed na bewezen dekking van
alle geregistreerde functies en de vereiste herstel-, browser- en eindcontroles.

C09a: de bestaande browserproeven gebruiken nu een gedeeld `harness.js`; de eigen config
ontdekt alleen specs binnen de proefmap. Dit bereidt opslagproeven voor, nog geen IndexedDB-bewijs.

C09b: expliciet opgegeven proefmodules worden met de shell voorbereid en op hash gecontroleerd.
Een ontbrekende of beschadigde module blokkeert de gereedmelding en offline navigatie;
`assets.spec.js` controleert ook echte procesherstart zonder server. Geen scriptinjectie na herstart.
30 browserproeven slagen; log `/private/tmp/offline-c09b-run.log`. Drie nieuwe tests waren eerst rood.

C09c: `storage.js` en `storage.spec.js` bewijzen native IndexedDB-bases, een aparte lokale
bewerkingslaag en pending opdrachten. Pointer/cursor wisselen atomair; writes melden pas
succes op transaction.complete. Herstart, afzonderlijke tenant/actor/workspacebinding, twee
tabs en late rollback zijn beproefd. Documentbytes, quota en volumes volgen nog binnen C09.

C09d: `documents.spec.js` controleert echte IndexedDB-bytes met geordende delen van maximaal
1 MiB, deel-/totaalhashes en exacte lengte. De nieuwe basis vereist complete bestanden bij
seal en activering; beschadiging blokkeert ook lezen/gereedheid. Deelontvangst en complete
bestanden overleven procesherstart; scope, gelijktijdigheid en behoud van opdrachten zijn
getest. **58 browserproeven slagen**, log `/private/tmp/offline-c09d-complete-run.log`.
Dit gebruikt synthetische octet-streambytes; netwerkonderbreking, renderbare documenten,
S/M/L-capaciteit, quota en persistentie blijven open binnen C09.

C09e: `downloads.spec.js` bewijst een echte afgebroken HTTP-response na 524.288 ontvangen
bytes van een deel van 1 MiB. Alleen volledige, passende bytes worden in IndexedDB gezet.
Na procesexit/serverstop blijft de oude basis met lokale 12 en oorspronkelijke opdracht
bruikbaar. `missingChunks()` herleest gehashte opslag; hervatten vraagt uitsluitend de
ontbrekende ranges op. Een deterministische geldige PNG van 2 MiB + 37 bytes wordt na
volledige activering en een tweede koude start zonder server als 1x1-afbeelding gedecodeerd.
Documentroutes staan expliciet toe in het proefharnas, buiten de shellcache.

Ongeldige ranges/routes/methoden, 200 in plaats van 206 en afwijkend Content-Range worden
geweigerd. Herstart gebruikt uitsluitend de eigen oude loopbackpoort; bezetting faalt zonder
fallback. Dezelfde proef toont herstel nadat die eigen testbezetting wordt opgeheven.
**66 PASS, nul skips**, 42,8 seconden; `/private/tmp/offline-c09e-final-run.log` bevat browser-,
proces- en bronhashbewijs. S/M/L, quota/persistentie en echte apparaten blijven open.
De downloadreader staat in de testspec; `storage.js` is zelfstandig gecachete proefcode.
Dit bewijst native transport en duurzame hervatting, nog geen zelfstandig product-downloadbeheer.
Dit is een afzonderlijke kleine C09-deelcommit met vijf bestanden, geen productie-downloadroute.

C09f: `capacity.js`/`capacity.spec.js` koppelen een kale notitieproef aan echte
IndexedDB-transacties. Native quotaweigering in Chromium en een late unieke-sleutelfout in
beide engines behouden open invoer, eerdere overlay en pending; retry bewaart precies eenmaal.
Nieuwe invoer tijdens en na een save blijft herkenbaar onbewaard. Drie 375px-fixturerenders
zijn bekeken. Native persistentie is in beide testbrowsers **geweigerd**, geen retentiegarantie.
De eerste-inrichtingsbegroting heeft een één-byte-grensproef met synthetische bedragen;
werkelijke piekruimte en crypto-overhead zijn daarmee niet gemeten.
Definitief **75 PASS, één expliciete skip**: WebKit heeft geen CDP-quotaoverride en krijgt geen
native quotaresultaat toegeschreven. Log `/private/tmp/offline-c09f-reviewed-run.log`.
S/M/L-capaciteit, fysieke apparaten en langdurig behoud blijven open; C09 is nog niet gereed.

C12a is een parallelle deelstap na C03/C08: `decimal.js`, `decimal.spec.js` en
`tests/offline_proof/decimal_examples.py` bewijzen de gedeelde decimale bouwsteen.
298 vaste referentiegevallen geven na koude offline start in beide engines dezelfde
uitkomsten als Python 3.12.16 met precisie 28 en HALF_EVEN-tussenafronding; expliciete
HALF_UP/quantize, grenswaarden en afwijzingen zijn meegenomen. De Pythonreferentie draait
in het gepinde lokale image zonder netwerk, hostmounts of appinstellingen. Geen browsercache
van verwachte resultaten. Dit is begrensde proefrekenkunde, nog geen recept-/prijspariteit.
Definitieve gecombineerde reeks: **79 PASS, één verklaarde WebKit-CDP-skip**, log
`/private/tmp/offline-c12a-final-run.log`. C09-volumes en de overige C12/C13-regels blijven open.

C09g0: de deterministische PNG-generator staat nu in `document-fixture.js` voor de
volumestappen. De bewezen 2-MiB+37-fixture behoudt exact haar SHA-256; de generator begrenst
omvang/seed. De gerichte downloadreeks slaagt met 10 proeven, log
`/private/tmp/offline-c09g0-run.log`. Dit is nog geen S/M/L-opslagmeting.

C09g1: `volume-fixture.js` levert vaste S/M/L-opslagprojecties met twee tenantbindings,
twee basisrevisies, tien jaar historie, gekoppelde kinderen en 32 steunrecords.
Per tenant/basis zijn dat 424 / 720.032 / 7.164.032 records, naast documenten en gepland
lokaal werk. `volume-fixture.spec.js` controleert tellingen, relaties, verdeling en afwijzingen.
Zes uitvoeringen slagen: drie Node-generatorcontroles onder beide projectnamen, zonder
browsercontext. Log `/private/tmp/offline-c09g1-run.log`. Documenten zijn hier descriptoren;
bytes/hashes, pending en ACK-opslag en native S/M/L-capaciteit zijn nog niet aangetoond.

C09g2: `volume-runner.js`, `volume-storage.js` en `volume-small.spec.js` schrijven S echt
naar native IndexedDB: twee tenants, elk twee bases, samen 1.696 basisrecords en 36 MiB
complete PNG-bytes, 128 pending opdrachten, 80 overlays en 256 ACK-opslagfixtures.
Na echte procesherstart zonder server zijn de gecontroleerde inhoud en lokaal werk gelijk; afbeeldingen
decoderen en alle actieve bestanden worden op hash gecontroleerd. Vier gerichte proeven
slagen, `/private/tmp/offline-c09g2-run.log`. ACK-fixtures bewijzen alleen opslag, geen
gecontroleerde serverontvangst. Crypto/export/update en M/L volgen nog; C09 blijft open.

C12b0: `oracle.js` deelt de geïsoleerde Pythonreferentie voor de rekenproeven. Expliciete
bronmodules krijgen vaste hashes; bytes gaan zonder hostmounts via stdin naar het gepinde
image. Lege packagehulzen voeren geen app-initializers uit. De bestaande 298 decimale
gevallen blijven behouden; bronwijziging, bron buiten de werkplek en verkeerd schema falen.
Gerichte eerste run: zes PASS, `/private/tmp/offline-c12b0-run.log`; dit is nog geen
receptmodule. Eigen containernamen begrenzen opruimen, ook na een mislukte run.

C12b1: `recipe_examples.py`, `recipe-oracle.js` en `recipe-reference.spec.js` leggen 36
referentiegevallen vast via de echte, ongewijzigde Python-engine met gepinde bronhashes.
Ze omvatten drie rekenmodi, geneste recepten, aantallen, verliezen, afrondingen, restdeeg,
natuurlijke gewichten en vier cyclusafwijzingen. De referentiecontrole draait in Node/Docker,
zonder browsercontext; twee uitvoeringen slagen. Dit is voorbereiding voor browserpariteit.

C12b2: `recipe-calculation.js` rekent de 36 referenties opnieuw uit na volledige browser-
herstart met server uit. `recipe-parity.spec.js` vergelijkt exacte componentmetadata,
grammen, hydratatie en cyclusafwijzingen met de echte Pythonbron. Twee proeven slagen,
`/private/tmp/offline-c12b2-run.log`; invoer blijft ongewijzigd en verwachtingen blijven in
Node. Dit is de private rekenkern; scope en complete publieke proefinvoer volgen in C12c.

C09g3: de expliciete `volume-large.spec.js` heeft M in beide browsers volledig opgeslagen
en koud herlezen: 2.880.128 basisrecords, 4 GiB documentbytes, 20.000 pending en 40.000
ACK-opslagfixtures over twee tenants/twee bases. L wordt vóór materialisatie geweigerd:
alleen documenten vergen al 35.429.285.888 bytes. Vier proeven slagen in 16,8 minuten,
`/private/tmp/offline-c09g3-run.log`. De gewone snelle reeks materialiseert M/L niet.
Geen historie ingekort; crypto/export/update-reserve, retentie en fysieke apparaten blijven
open. `reserveBudgetComplete` is false; C09 wordt nog niet afgevinkt.

C12c: `recipe-contract.js`/`.spec.js` binden complete proefinvoer aan tenant/actor/workspace,
exacte bronregel, schema en gram-eenheid. Alle boomtakken en positieve ingrediënten moeten
worden verantwoord; een onoplosbare tak wordt geweigerd. Alle 31 positieve, niet-cyclische
referenties met hoeveelheid >0 blijven exact gelijk na koude start. Vijfentwintig fout-
gevallen bewaren echte basis/overlay/pending; opslaan volgt in de test pas na geslaagd rekenen.
Diepte 8, 128 nodevoorkomens, 1.024 ingrediënten en 64 allergeencodes zijn proefgrenzen,
geen nieuwe productlimieten. Lege rest-bladcomponenten en expliciete nulomissies blijven
conform de engine toegestaan. Niet-ondersteunde nulrest-subtrees worden expliciet geweigerd.

Drie reviewbevindingen zijn rood gereproduceerd en opgelost: positief ingrediënt overslaan,
gaten in arrays en een te brede lege-restuitzondering. Definitief zes gerichte PASS,
`/private/tmp/offline-c12c-rest-fixed-run.log`; voorafgaand gecombineerd 103 PASS/één bekende
CDP-skip. C12 is representatief rekenbewijs, geen volledige receptendekking of authenticatie.

C10a1: `vault-crypto.js`/`.spec.js` bewijzen native sleutelverpakking en recordversleuteling.
PBKDF2, twee AES-KW-wrappers en verse AES-GCM-recordsleutels volgen het vaste proefcontract;
normale runtimekeys weigeren native export. Exacte bytes herstellen na procesexit in een
ander voorbereid profiel met alleen header, ciphertext en het aparte herstelmiddel.
Acht proeven slagen in beide engines samen, `/private/tmp/offline-c10a1-final-run.log`.
Dit is alleen de cryptobouwsteen: unwrap bewijst nog geen volledige kluis/toegang. C10a2
moet eerst het geauthenticeerde manifest en volledige herstelpakket toevoegen.

C10a2: `vault-package.js`/`.spec.js` voegen een volledig geverifieerd herstelpakket in
geheugen toe. Alle headerparameters, recordenveloppen, plaintext-/blobhashes en relaties
zijn gebonden; onvolledige pakketten geven niets gedeeltelijks vrij. Een tweede koud
profiel herstelt de oorspronkelijke operatie-UUID en een echte PNG met apart herstelmiddel.
De proefgrenzen 32 records/8 MiB en foutgevallen zijn getest. Definitieve snelle reeks:
129 PASS, één bekende WebKit-CDP-skip, `/private/tmp/offline-c10a2-final-combined-run.log`.
Duurzame import, rotatie, toegang en antirollback blijven afzonderlijke vervolgstappen.

C13a0: `money_examples.py`, `money-oracle.js` en `money-reference.spec.js` leggen dertig
geldreferenties vast via de echte gepinde prijs-, btw- en coupurehelpers. Exacte Decimal-
uitkomsten omvatten opslag/display, categorieprijs, tariefgroepering en verdeelrestanten.
Twee referentiecontroles slagen in `/private/tmp/offline-c13a0-run.log`; geen browsercontext
of productieregels gewijzigd. Browserpariteit, invoerbinding, tijd en reconciliatie volgen.

C13a1: `money-calculation.js` rekent de dertig prijs-/btw-/verdelings-/coupuregevallen
zonder server exact gelijk aan de Pythonreferentie. `money-parity.spec.js` herstart beide
browsers volledig met server uit; verwachtingen blijven buiten de browser. Twee proeven
slagen in `/private/tmp/offline-c13a1-run.log`, inclusief vier primitieve invoerafwijzingen.
Dit is de private rekenkern; C13 blijft open voor volledige invoerbinding, tijd en reconciliatie.

C10b1: `vault-store.js` bewaart uitsluitend de gecontroleerde versleutelde head en
payloaden in een eigen IndexedDB. Bestaande kluizen worden niet overschreven. Koude
herlezing, scopeweigering, late native rollback en behoud van corrupte bytes zijn bewezen.
`vault-audit.js` controleert eigen proefopslag, caches en webstorage; tests controleren
ook browserconsole/verzoeken en gebruiken positieve canaries. Definitief tien PASS,
`/private/tmp/offline-c10b1-final-run.log`. Dit versleutelt nog niet de aparte C09-stores
en activeert geen rechten. Rotatie en atomaire omschakeling volgen afzonderlijk.

C10b2: `VaultCrypto.rewrap` en `VaultPackage.rotate` wisselen alleen de persoonlijke
sleutelverpakking en het gebonden manifest. Alle recordciphertexts, originele UUID's en
de herstelwrapper blijven exact gelijk. Nieuwe passphrase, oud exportbestand, recovery,
koude start, abort en native fouten zijn getest. Definitief acht gerichte PASS in
`/private/tmp/offline-c10b2-reviewed-run.log`; eerdere gezamenlijke reeks 149 PASS/één
bekende CDP-skip. De duurzame atomaire omschakeling van de head volgt in C10b3.

C10b3: `VaultStore.rotate` activeert uitsluitend de nieuwe header/manifesthead, met een
revisiecontrole in dezelfde native transactie. Payloads blijven bytegelijk. Twee echte
tabs leveren één winnaar; abort vóór commit bewaart koud de oude credential, succes de
nieuwe. Een te late cancel wordt eerlijk als voltooide commit gemeld. Twaalf rotatieproeven
plus tien opslagregressies slagen in `/private/tmp/offline-c10b3-fixed-run.log` en
`/private/tmp/offline-c10b3-store-regression-run.log`. Geen toegangslease of antirollback.

C10c rondt de begrensde sleutel-/herstelproef af. `vault-lifecycle.js` sluit oude uitleen-
buffers en scherminhoud bij lock/gebruikerwissel; een lopend A-resultaat kan B niet
overschrijven. `vault-closure.spec.js` importeert uitsluitend ciphertext plus herstelmiddel
in een leeg tweede profiel en leest na procesexit alleen uit doel-IDB. Afzonderlijke
representatieve basis/overlay/zoek/pending/ACK/documentcanaries blijven uit opslag en logs.
Definitief zes PASS in `/private/tmp/offline-c10c-fixed-run.log`. C10 is daarmee technisch
proefbewijs; C11-toegang, C09-domeinopslagintegratie en volledige productie blijven open.

C11a: `access-issuer.js` geeft uitsluitend in Node synthetische P-256-leases uit;
`access.js` controleert de exacte ondertekende bytes, gebruikers-/apparaatscope en tijden.
`access.spec.js` bewijst koude offline verificatie, zeven resterende dagen als gereedheidsgrens
en verval op het minimum van herauthenticatie +14 dagen en absolute sessie-expiry.
Tien PASS in `/private/tmp/offline-c11a-fixed-run.log`; heruitgifte verlengt dezelfde
herauthenticatie niet. Dit is vaste-klok-/signaturebewijs; gedeelde duurzame intrekking,
klokbewaking en de koppeling aan ontsleuteling volgen in C11b. C11 blijft open.

C11b1: `access-state.js`/`.spec.js` bewaren installatie, gedeelde intrekking, hoogste
tijdwaarneming en de actuele lease in een eigen native IndexedDB. Iedere toegang verifieert
het ondertekende bewijs en controleert daarna opnieuw actuele staat en tijd. Uitloggen
blokkeert alle scopes/tabs in hetzelfde profiel, ook zonder broadcast of betrouwbare klok.
Oude leases heffen dit niet op; nieuwe autorisatie vereist een verse challenge. Definitief
achttien PASS in `/private/tmp/offline-c11b1-reviewed-run.log`. Runtime-opruiming en
monotone tijd worden in C11b2 aan de kluis gekoppeld; dit onderdeel alleen ontsleutelt niets.

C11b2: `access-vault.js`/`.spec.js` koppelen de private kluis aan actuele gedeelde toegang.
Ontgrendeling controleert vóór/na crypto; iedere uitleen controleert opnieuw. Herstart en
gebruikerwissel sluiten, zestien minuten idle niet. Expiry-timer, hervatting en logout
sluiten of schermen getoonde inhoud direct af; versleutelde pending blijft behouden.
Een mislukte logout blijft lokaal geblokkeerd tot een verse autorisatieaanvraag slaagt.
Vierentwintig gerichte PASS in `/private/tmp/offline-c11b2-detached-fixed-run.log`; C11 is als
begrensde toegangsproef afgerond. Werkelijke productauthenticatie, C09-integratie en C18
fysieke duur-/apparaatproef blijven open.

C13b0: `discount_examples.py` gebruikt de oorspronkelijke persoonlijke-kortingfunctie via
een vaste SHA-gepinde AST-selectie in `oracle.js`. Geen Django-/ORM-stubs. Zestien
referenties onderscheiden ongewijzigde precisie bij nul korting, clamp en HALF_EVEN.
`discount-reference.spec.js` controleert ook bron/selectiegrenzen. Zes geld-/kortingchecks
plus acht decimaal-/receptregressies PASS; browserpariteit volgt in C13b1. C13 blijft open.

C13b1: `account-discount.js` rekent de zestien oorspronkelijke kortingsreferenties exact
na koude browserherstart met server uit. Nul korting bewaart precisie; clamp en HALF_EVEN
volgen de bronvolgorde. `account-discount.spec.js` weigert ook 25 ongeldige invoervormen.
Vier PASS in `/private/tmp/offline-c13b1-run.log`. Dit is een private pure rekenproef,
geen volledige prijsresolutie, domeinautorisatie of afgeronde C13.

C13c: `time_examples.py`, `time.js` en `time.spec.js` vergelijken dertig UTC-/kalender-
gevallen met echte Amsterdamse TZIF-data. Koude browsers houden microseconden exact,
onderscheiden kasvensters van kalenderdagen en vinden echte dagen van 23 en 25 uur.
Acht PASS in `/private/tmp/offline-c13c-fixed-run.log`, inclusief ongeldige invoer en
geweigerde tijdzonefallback. Dit is tijdcontractbewijs, geen ORM- of boekingsperiodenbewijs.

C13d1: `money-contract.js` bindt de pure geld- en kortingberekeningen aan een exacte
proefscope, EUR, volledigheidsverklaring en vier bronhashes. Ongeldige invoer of een
rekenfout geeft geen vervangend nulbedrag. `money-contract.spec.js` vergelijkt 43 positieve
referenties koud offline; zeventig afwijzingen bewaren echte pending en de eerdere overlay.
Zes PASS in `/private/tmp/offline-c13d1-reviewed-run.log`. Dit is invoer-/rekenbewijs,
geen bewijs van werkelijke datasetvolledigheid, productieautorisatie of prijsresolutie.

C13d2: `physical-facts.js` bewaart cashontvangst en afgegeven goederen als afzonderlijke,
onveranderlijke feiten met oorspronkelijke tijd en UUID. Een prijs-/revisie-/periode-/
klokconflict levert alleen herbeoordeling, zonder boeking of aanpassing van pending.
`physical-facts.spec.js` bewijst twee koude herstarts, midnight/DST, exacte centen,
caller-kopieën, scopeweigering en twee gelijktijdige tabs. Tien PASS in
`/private/tmp/offline-c13d2-fixed-run.log`; een basiswisselrace is eerst rood bewezen.
C13 is als begrensde reken-/feitenproef afgerond. Productieautorisatie, prijsresolutie,
boekingen en duurzame serverontvangstbewijzen volgen afzonderlijk.

C14a1: `command_fixture.py` bewaart één synthetische mutatie, triggerjournal, audit,
gevraagde geblokkeerde intentie en serverreceipt in dezelfde PostgreSQL-transactie.
`test_command_receipts.py` bewijst exact retryresultaat, actuele contextcontroles en
volledige rollback bij een late receiptfout. 26 geïntegreerde C06/C07/C14-proeven PASS
in `/private/tmp/offline-c14-a1-typed-pg-run.log`. Dit is server-only bewijs; concurrentie,
ondertekende ACK, afhankelijke identiteiten en lokale ontvangstverwerking volgen apart.

C14a2: de serverreceiptproef toont echte lockwacht tussen onafhankelijke verbindingen.
Identieke retries geven één resultaat; gewijzigde payload en een tweede UUID op dezelfde
oude revisie worden geweigerd. Disconnect vóór commit laat één wachtende winnaar over.
Session/admissionexpiry tijdens een businesslock wordt na die wacht opnieuw gecontroleerd.
30 geïntegreerde PostgreSQL-tests PASS in `/private/tmp/offline-c14-a2-first-pg-run.log`.
Ondertekende ontvangst, afhankelijke idmapping en lokale ACK-verwerking blijven open.

C14b0: de server bindt opdrachten nu aan het expliciete profiel command-json-ascii-v1.
Compacte gesorteerde JSON na strikte validatie geeft exact dezelfde bytes in PostgreSQL
en de onafhankelijke Pythonreferentie. Het profiel staat in het opgeslagen receipt.
31 geïntegreerde proeven PASS in `/private/tmp/offline-c14-b0-canonical-pg-run.log`.
Dit is de begrensde basis voor browservergelijking; signed ACK volgt afzonderlijk.

C14b1: `signed_receipt_fixture.py` vereist het ondertekende ACK in dezelfde transactie.
Een raw writer kan zonder ACK niet committen; de vertrouwde handler ondertekent eenmaal
en geeft pas na commit terug. Retry blijft exact gelijk zonder beschikbare signer.
`test_signed_receipts.py` bewijst echte P-256-signatures, rollback en concurrency.
38 geïntegreerde proeven PASS in `/private/tmp/offline-c14-b1-fixed-pg-run.log`.
De browserverificatie en echte artifactbrug volgen afzonderlijk; C14 blijft open.

C14b2 koppelt een verse geïsoleerde Python/PG-run aan het browserharnas. De bridge wacht
op alle tests en succesvolle cleanup, vergelijkt vóór/kopie/na-bronhashes en levert alleen
het werkelijk opgeslagen openbare ACK terug. Vier Nodechecks PASS/18,8s in
`/private/tmp/offline-c14b2-first-run.log`, met per project 38 echte PG-tests. Dit is
herkomst-/signaturebewijs; de native browseracceptatie volgt nog.

C14b3 verifieert het echte Python/PG-ACK native in Chromium en WebKit na koude offline
start, met publickey uit gecachet asset en oorspronkelijke opdracht uit IndexedDB.
Acht gerichte tests PASS/22,7s in `/private/tmp/offline-c14b3-first-run.log`.
41 ACK-afwijzingen bewaren pending; 33 ongeldige opdrachten en 12 gewijzigde/ongebrande
bindingen worden geweigerd. Dit verifieert bewijs; atomaire lokale verwerking volgt nog.

C14c1 voegt een afzonderlijk, native Python-P256-getekend admissionbewijs toe: exact
30 x24uur in UTC-milliseconden, eigen berichtsoort/key, strikte scope/schema/types en
[uitgifte,expiry)-grenzen. Het bewijs geeft geen toegang en verandert het acceptatiepad
nog niet. 41 geïntegreerde PG/cryptotests PASS in
`/private/tmp/offline-c14-c1-formatted-pg-run.log`, inclusief andere geldige publieke sleutel.
Twaalf bridge/browserchecks PASS/38,4s in `/private/tmp/offline-c14c1-bridge-run.log`,
vóór alleen die extra negatieve sleuteltest en één importwitregel; definitieve bron opnieuw getest.
Registry/daadwerkelijke toelating en180dagenretentie volgen in afzonderlijke stappen.

C14c2 registreert meerdere geldige admissionepochs en toetst hun exacte deadline na de
businesslock. Bekende retry bewaart het oorspronkelijke ACK; actuele rechten blijven vereist.
46 geïntegreerde tests PASS/3,739s in `/private/tmp/offline-c14-c2-final-pg-run.log`.
De owner-only proefklok bewijst termijnregels, geen werkelijk verstreken30dagen.

C14c3 verplicht uitgebreid herstelbewijs bij nieuwe acceptatie en ruimt alleen dat bewijs
na180x24uur op. Compact ACK blijft exact terugkomen zonder signer of herstelbijlage.
48 geïntegreerde tests PASS/3,993s in `/private/tmp/offline-c14-c3-upper-pg-run.log`;
synthetisch ACK750bytes, compacte compositerijen1310bytes, exclusief overige opslagkosten.
Lokale versleutelde herstelsets en echte verstreken opslagduur blijven open.

C14d1: `identity_fixture.py` en `test_identity.py` bewijzen tenantgebonden klant-/order-
identiteiten en onveranderlijke client-naar-servermapping. Bestaande e-mail verwijst naar
dezelfde klant zonder diens gegevens te overschrijven; lege e-mail maakt aparte klanten.
Verwijdering bewaart de mapping en een hergebruikt nummer kan de oude UUID niet vervangen.
Echte gelijktijdige aanvragen wachten op de clientgrendel of unieke e-mailindex. Een
verwijderrace is eerst rood gereproduceerd; rijlocks houden de levende identiteit vast tot
commit voor nieuwe aliases, klantretries en orderretries. 55 geïntegreerde PG-tests PASS
in `/private/tmp/offline-c14-d1-lock-fixed-pg-run.log`. Dit zijn databaseprimitieven met
een expliciete ASCII-e-mailsubset, geen volledige productievalidatie of applicatierechten.
Transportacceptatie, ondertekende mapping en afhankelijke opdrachten volgen afzonderlijk.
De definitieve bron is ook via vier verse PG-runs gecontroleerd: twaalf bridge/browserchecks
PASS/44,5s in `/private/tmp/offline-c14d1-bridge-run.log`, elk met 55 PG-tests en zestien bronhashes.

C14d2 geeft klant-/orderopdrachten een exact plat schema en eigen `entity-json-utf8-v1`-
byteprofiel. Oorspronkelijke tekst, accenten, emoji, whitespace en alle context-/identiteits-
velden blijven gebonden; ongeldige types, UUIDs, ontbrekende/extra velden en zelfverwijzende
voorgangers worden geweigerd. Een volledige vaste bytevector en echte PostgreSQL/Python-
vergelijkingen toetsen dit zonder Unicode te normaliseren. Dit is geen raw-JSONparser.
Admission vereist nu expliciet het verwachte scalar- of entityschema. Beide kruisrichtingen
worden geweigerd; een geldig ondertekend verkeerd schema laat registry en teller ongewijzigd.
58 geïntegreerde proeven PASS/5,474s in `/private/tmp/offline-c14-d2-final-pg-run.log`.
Entityacceptatie, controle van de werkelijk geaccepteerde voorganger en ondertekende
mapping volgen nog; de bestaande scalar-opdrachten en browserverifier blijven strikt.

C14e1 publiceert twee werkelijk opgeslagen admissiontickets met oorspronkelijke opdrachten
via de gecontroleerde Python/PG-brug. Exacte registrybytes en geaccepteerde commandhashes
worden vóór uitvoer gecontroleerd; ontbrekende/dubbele markers, scopeverschillen en extra
privévelden worden geweigerd. Node verifieert beide Python-signatures en oorspronkelijke
epochs. Veertien gecombineerde checks PASS/44,1s in `/private/tmp/offline-c14e1-bridge-run.log`,
met vier verse runs van elk58PG-tests. Zes checks zijn Node-only; de acht bestaande native
ACK-checks blijven groen. Native browseradmission en herstelpakketbinding volgen nog.

C14e2 verifieert beide echte Python-admissiontickets native na koude offline browserstart,
met oorspronkelijke IDB-inhoud en gecachete publieke sleutel. `command-admission.js`
scheidt echtheid/lokale opdrachtbinding van tijdstatus: verlopen bewijs blijft controleerbaar,
terwijl eerste indiening vanaf de deadline wordt geweigerd zonder pending te wijzigen.
Acht tests PASS/26,0s in `/private/tmp/offline-c14e2-offset-final-run.log`, met twee verse58PG-runs.
Een omzeiling van de bytegrens is eerst rood bewezen en met native buffergegevens gesloten.
Dit is uitsluitend lokale ticketcontrole, geen actuele serverrechten, betrouwbare klok,
immutabele verzendwachtrij of versleutelde herstelpakketbinding.

C14e3 bindt één oorspronkelijke scalaropdracht en haar admissionticket in een pakket van
twee records. Exacte commandbytes/UUID, ticketdigest en geauthenticeerde link worden samen
gecontroleerd. Koude offline restore haalt beide werkelijk uit versleutelde IDB; expiry
verandert alleen de tijdstatus. Twaalf opnieuw geldig verzegelde verkeerde koppelingen
worden geweigerd zonder bestaande opslag te wijzigen. Acht tests PASS/28,0s in
`/private/tmp/offline-c14e3-first-run.log`, twee verse58PG-runs en exacte modulehashes.
AccessVault blijft zonder lease gesloten ondanks geldig pakket en juist herstelmiddel.
Dit is één begrensd opdrachtpakket, geen volledige wachtrij, M-volume of productietoegang.

C14d3a voegt alleen receiptcompatibiliteit toe in `entity_acceptance_fixture.py`:
hetzelfde tenant/operation-register ondersteunt bigint-ID's en een eigen mappingreceipt
zonder fictieve revisie. ID's staan als exacte decimale strings in het entityresultaat.
Een NULL-veilige vormcontrole bindt alle context-/hashvelden en weigert ontbrekende,
extra of dubbele JSON-keys vóór normalisatie. Structurele entity-inserts worden alleen
binnen teruggedraaide transacties getest; zonder ACK faalt de bestaande deferred FK.
Echte scalaracceptatie vóór/na schemawijziging, exacte retry en uitgebreid herstelbewijs
blijven werken. Veertien bridge/nativeACK-checks PASS/51,7s in
`/private/tmp/offline-c14d3a-lexeme-fixed-run.log`, vier verse65PG-runs met alle18bronhashes
bevestigd. Integerlexemen worden vóór JSONB-normalisatie gecontroleerd:17 niet-geweigerde
gevallen eerst rood bewezen in `/private/tmp/offline-c14-d3a-lexeme-red-pg-run.log`.
Testfouten zijn specifiek getoetst,
zodat een ontbrekend ACK een verkeerde receiptvorm niet kan maskeren. Geen entityacceptatie,
entityretentie, productiemigratie of native entity-ACK bewezen.

C14d3b1 accepteert nu één synthetische nieuwe klant met audit, duurzame clientmapping,
receipt en echte signedACK in één transactie. De actuele principal/rechten blijven verplicht;
exacte retry gaat vóór live-object, workspace-sluiting en admissionexpiry. Nieuwe operation
met al gebonden client wordt geweigerd; een verse clientalias mag een bestaande mailklant
hergebruiken zonder naam/e-mail te wijzigen. Beide standalone identitywrappers zijn gesloten.
72PG-tests PASS/5,025s in `/private/tmp/offline-c14-d3b-customer-first-pg-run.log`;
14 bridge/native scalarACK-checks PASS/48,2s in `/private/tmp/offline-c14d3b-customer-bridge-run.log`,
vier verse72PG-runs met exacte18bronhashes. Native Python-signature, Unicodehash, bigintstring,
actuele rechten, tenantisolatie en rollback na mutatie/signing/ACK-insert bewezen.
Concurrentie/tijd tijdens lockwait, orders, entityretentie en native entitybrowser-ACK volgen apart.
De hook verving alleen een overbodige lijst door een generator in de testsetup. Definitieve
bron opnieuw72PG-PASS/4,843s in `/private/tmp/offline-c14-d3b-hook-final-pg-run.log`.

C14d3b2 bewijst echte gelijktijdige klantacceptatie in `test_entity_concurrency.py`:
identieke retry bewaart één mapping/ACK; gewijzigde payload en nieuwe operation met dezelfde
client worden specifiek afgewezen. Een teruggedraaide eerste ondertekenaar laat alleen de
wachtende acceptatie over. Sessieverval en admissionexpiry worden pas na bewezen advisory-
of unieke-indexwacht bereikt; alle acceptorwrites verdwijnen, de legitieme indexwinnaar
blijft exact behouden. Zes bridgechecks PASS/23,4s in
`/private/tmp/offline-c14d3b2-reviewed-bridge-run.log`, twee verse75PG-runs met alle19bronhashes.
Dit zijn echte lockwachten met gecontroleerde klok, geen werkelijk verstreken bewaartermijn.

C14d3c1 accepteert synthetische orders alleen met het accepted klantreceipt voor de exacte
clientalias, tenant/actor/workspace/generatie en beide permanente serveridentiteiten.
Een oudere klant-epoch mag verlopen of verwijderd zijn; de nieuwe order heeft eigen geldig
admission nodig. Order/mapping/audit/receipt/ACK en één blocked effectintentie zijn atomair.
81PG-tests PASS/5,878s in `/private/tmp/offline-c14-d3c-orders-reviewed-pg-run.log`,19bronhashes
bevestigd. Aliasverwisseling, verkeerde voorgangerfamilie/scope, numeriek ID-hergebruik,
afgewezen voorganger, rollback en retry na businessdelete zijn getoetst. Reviewer scherpte
de snapshot vóór klantrollback aan. Orderlockwacht, entityretentie en native entitybrowser-ACK
blijven afzonderlijke vervolgstappen; geen externe actie wordt uitgevoerd.

C14d3c2 bewijst dat een order na echte authority-lockwacht het inmiddels gecommitte
klantreceipt ziet. De order commit eenmaal en behoudt exact dezelfde retrybytes. Een echte
klant-FORUPDATE-lock blokkeert daarnaast de order-FK; sessie/admissionexpiry na die wacht
rolt de gehele order terug en behoudt alle klantbewijzen.83PG-tests PASS/5,949s in
`/private/tmp/offline-c14-d3c2-order-waits-pg-run.log`,19bronhashes en eigen cleanup bevestigd.
Dit bewijst native snapshot/lockgedrag met gecontroleerde klok; entityretentie volgt nog.

C14d3d breidt dezelfde deferred evidenceplicht uit naar klanten/orders. Een eigen
entity-binding-base-v1 bewaart de oorspronkelijke ongebonden client en, voor orders,
klant/predecessor. Hash, acceptatietijd, volledige basis en resultaatmapping worden
gecontroleerd zonder fictieve revisie of actuele projectielookup. Scalar-only setup blijft
zonder identityfuncties werken; capture kiest uitsluitend bij een nieuwe receipt twee vaste
codecqueries. `test_entity_evidence.py` bewijst Unicodebytes, ontbrekend bewijs/attachment,
23 corrupties met volledige rollback en afzonderlijke180dagenretentie per receipt/tenant.
Deadline-1µs en exacte deadline zijn getoetst; daarna bewaart retry originele ACKbytes,
zonder hersigning of bewijsherbouw, ook na businessdelete en bij nieuwe meegegeven bijlage.
87PG-PASS/6,406s in `/private/tmp/offline-c14-d3d-evidence-first-pg-run.log`; zes bridgechecks
PASS/26,1s in `/private/tmp/offline-c14d3d-evidence-bridge-run.log`, twee verse87PG-runs en
alle20bronhashes bevestigd. Geen lokale entityherstelbinding, C16- of echte duurclaim.

C14e4 transporteert twee echte klant/orderacceptaties naar de testbrug als oorspronkelijke
rawACKbytes, PG-commandbytes en geregistreerd entityticket. IDs boven de veilige JS-integergrens
blijven exacte strings; zes aparte codecvectoren bevatten emoji, Unicodevarianten, controle-
en mailstriptekens. De parser vereist een begrensde eigen marker, exact publiek schema,
oorspronkelijke klant/orderrelatie en minimaal87geslaagde PG-tests met20bronhashes.
Node controleert signatures, context, PG-hash en canonicalisatie onafhankelijk. Een afwijking
in de synthetische markerencoder bij U+2028/U+2029 is eerst rood aangetoond en hersteld.
Acht bridgechecks PASS/26,0s in `/private/tmp/offline-c14e4-complete-run.log`, twee verse
87PG-runs en alle20bronhashes bevestigd. De eerste reeks bevatte daarnaast acht geslaagde
native scalarACK-regressies in `/private/tmp/offline-c14e4-first-run.log`.
Native entitycodec/ACK/admission en atomaire lokale ontvangst volgen afzonderlijk.

C14e5 voegt de afzonderlijke native `entity-command.js`-codec toe: exact getypeerde
klant/order-DTO's en vaste UTF8-preimages. Na koude offline herstart komen twee opdrachten
en zes vectoren bytegelijk overeen met verse PostgreSQL-uitvoer; pending en invoer blijven
ongewijzigd. Ruim100ongeldige gevallen toetsen veldgrenzen, identiteit, Unicode en getters.
Een geneste getter liep aanvankelijk toch tijdens structuredClone; twee rode browsertests
bewijzen dit. Primitieve veldtypen worden nu vóór kopiëren via descriptors gecontroleerd.
Zes native checks PASS/30,1s in `/private/tmp/offline-c14e5-getter-fixed-run.log`, twee verse
87PG-runs, alle20bronhashes per run en12geserveerde modulehashes bevestigd.
Dit is een getypte codec, geen raw-JSON-parser, toegangscontrole of ontvangstverwerking.

C14e6 voegt een eigen native entityACK-verifier toe. Originele klant/orderACKs worden na
koude offline start met gecachte publieke trust gecontroleerd en aan exacte commandbytes
gebonden. Beide kind-velden zijn geldig; echte dubbele keys worden per object geweigerd.
Server-ID blijft een positieve bigintstring, zonder Number-conversie. Verkeerde signatures,
betekenis, mapping, context, oorspronkelijke invoer en getallexemen behouden pending.
Snapshots vóór await, eigen verifierbinding en werkelijke byteviewgrenzen zijn getoetst.
Acht native checks PASS/33,6s in `/private/tmp/offline-c14e6-first-run.log`, twee verse87PG-
runs met20bronhashes elk en24geserveerde modulehashes exact bevestigd. Review zonder blokkade.
Geen mappingwrite, lokale ACK-afhandeling of toegang wordt door deze verifier uitgevoerd.

C14e7 voegt expliciete CommandAdmission.createEntity toe met twee vaste interne profielen.
De entityroute werkt koud zonder scalarcodec; bestaande scalarcode vereist geen entityasset.
Een echt geregistreerd entityticket dekt beide oorspronkelijke opdrachten in dezelfde epoch.
Beide schema-crossings met dezelfde geldige key falen; expiry bewaart pending en bewijs.
Geneste trust/contextwaarden falen vóór klonen. Zes native checks PASS/30,2s in
`/private/tmp/offline-c14e7-independent-assets-run.log`;16scalar/packagechecks PASS/1,1min
in `/private/tmp/offline-c14e7-scalar-regression-run.log`. Samen zes verse87PG-runs,
20bronhashes elk en132geserveerde modulehashes exact. Review zonder blokkade.
AdmissionPackage blijft hier scalar; admission is geen toegang of opdrachtacceptatie.

C14e8 voegt AdmissionPackage.createEntity toe met vaste entitycodec, prefix en verifier.
Eén originele klant- of orderopdracht en rawticket vormen exact twee versleutelde records.
Beide soorten herstellen afzonderlijk koud met hun echte PG-hashes; expiry verandert geen
bytes.13geldig opnieuw verzegelde verkeerde pakketten en een verkeerde tenant falen.
Snapshots bewaren callerbuffers; een geldig pakket plus herstelmiddel geeft zonder lease
geen AccessVault-toegang.10native PASS/48,3s in `/private/tmp/offline-c14e8-entity-run.log`;
18gecombineerde scalar/entityPASS/1,3min in `/private/tmp/offline-c14e8-scalar-regression-run.log`.
Zes verse87PG-runs,20bronhashes elk en280modulehashes exact; review zonder blokkade.
Dit pakket bewijst één opdracht, geen complete klant-orderketen, outbox of C09-volume.

C14 is begrensd afgerond als synthetische serveracceptatie-, receipt-, admission- en
identiteitsproef, inclusief native verificatie en pakketbinding. De onafhankelijke
dekkingsreview is aan de code getoetst. Lokale ontvangstverwerking, volledig herstel,
volume en productie-integratie blijven afzonderlijk open.

C15a1 bewaart chains en transports in native IDB. Een verzonden12 behoudt zijn oorspronkelijke
bytes;15is een aparte wachtende intentie zonder transport. Lokale CAS tussen twee tabs laat
één opvolger toe. Beide stores committen samen, inclusief rollback bij een late unieke fout.
Transport-UUID is uniek per tenant, ook over actor/workspace/generatie. De reviewer vond
eerst te smalle scope-uniciteit; native rood bewijs leidde tot de tenantbrede sleutel.
Koude herstart,64intentiesgrens, foutieve invoer en caller-snapshots zijn getoetst.
10native checks PASS/33,5s in `/private/tmp/offline-c15a1-tenant-fixed-run.log`, twee verse
87PG-runs,20bronhashes elk en20geserveerde modulehashes exact bevestigd.
Dit is onversleutelde synthetische opslag; ACK-afhandeling, C11-schrijfpoort en C15 als geheel
blijven open. markSent bewaart alleen lokale status en voert geen netwerkrequest uit.

C15a2 verwerkt een echt scalarACK native met een intern aangemaakte verifier. De ondertekende
opdracht wordt buiten de schrijftransactie gecontroleerd; actuele bytes, scope en intentie
worden daarbinnen opnieuw gebonden. ACK/status en basis committen samen. Een late ACK12
behoudt15uit een tweede tab; een koude duplicate verandert niets. Abort na zowel chain- als
transportwrite bewaart de oude toestand bij herstart; een nieuwe poging kan alsnog slagen.
Consistent gewijzigde opslag tijdens crypto wordt geweigerd zonder nieuwere data te wissen.
20native checks PASS/1,2min in `/private/tmp/offline-c15a2-first-run.log`, vier verse87PG-runs,
20bronhashes elk en40modulehashes exact; review zonder blokkade. Queue-only API blijft werken.
Feed/rebase/tombstones, entitymapping, encryptie en C11-writepoort volgen apart; C15 blijft open.

C15b scheidt synthetische feedupdates van echte bevestigingen. Nieuwere revisies wijzigen
alleen de basis; eigen15en oorspronkelijke transports blijven staan met controlemarkering.
LateACK12bevestigt uitsluitend die intentie en rolt een nieuwere13of verwijdering niet terug.
Tombstones zijn canoniek null; oude feed is no-op, tegenstrijdige gelijke revisie faalt.
Queued oude transports stoppen bij gewijzigde basis; reeds sent bytes blijven exact retrybaar.
Native abort, tab2tijdens crypto, koude tombstone, latere invoer, grensrevisies en ongeldige
scope/getters getoetst.30feed/ACKPASS in `/private/tmp/offline-c15b-feed-first-run.log`;
34uitgebreide feed/queuePASS in `/private/tmp/offline-c15b-feed-complete-run.log`.
Acht verse87PG-runs/20bronhashes elk,128modulehashes exact; read-only review verwerkt.
Dit is een typed feedfixture, geen echt feedkanaal of C07-cursoradapter; C15 blijft open.

C15c1 bereidt15voor met een eigen UUID en basis1 na opnieuw native controleren van het
bewaarde echte ACK12. De actuele basis, voorganger, oorspronkelijke bytes en CAS worden
binnen de schrijftransactie hergebonden. Vaste scope/epoch/effect blijven uit de originele
commandtemplate komen; intentie en nieuw queuedtransport committen samen. Native abort,
UUID-collision, tabraces en koude herstarts behouden alle invoer. Review voegde beschadigde
opgeslagen ACK vóór/tijdens crypto toe zonder revisieverschil; beide falen gesloten.
40prepare/feedPASS en20queue/ACKPASS; na extra koude opslagcontrole16PASS, definitieve
uitgebreide opvolgerproef20PASS in `/private/tmp/offline-c15c1-prepare-final-run.log`.
Twaalf verse87PG-runs/20bronhashes elk en192modulehashes exact. Nog geen B-serveracceptatie,
queued-rebase, volledige64transportenproef, afwijzingsprotocol, encryptie of C11-schrijfpoort.

C15c2 vervangt uitsluitend een nog queued transport na expliciete herbeoordeling van een
nieuwere levende basis. Intentie/waarde/epoch/effect blijven behouden; nieuwe bytes krijgen
een eigen UUID. Oude bytes blijven als superseded historie met wederzijdse verwijzingen.
Drie writes committen samen. Sent, verkeerde scope/CAS en tombstone blijven geblokkeerd.
Twee tabbladen, een markSent/feed-race, native abort op drie writes, late UUID-collision en
62publieke vervangingen naar64transports zijn getoetst; de65ste wist geen historie.
36replace/preparePASS in `/private/tmp/offline-c15c2-replace-first-run.log`;20queue/ACKPASS
in `/private/tmp/offline-c15c2-queue-ack-run.log`. Acht verse87PG-runs/20bronhashes elk en
112modulehashes exact; onafhankelijke review zonder blokkade. Dit bewijst lokale opslag,
geen echte B-serveracceptatie, netwerkzender, versleutelde historie of productie-upgrade.

C15d1 bewijst echte PG A12/basis0 en B15/basis1 onder één geregistreerde oorspronkelijke
epoch. BvóórAfaalt zonder mutatie; daarna precies twee receipts/audits/geblokkeerde intenties/
ACKs. Retry via nieuwe writerconnectie behoudt bytes en hele staat; gewijzigd UUID-hergebruik
faalt. Nieuwe C15D-marker bewaart beide oorspronkelijke PG-preimages en ACKs met eigen trust.
Node controleert onafhankelijk handtekeningen, volledige payloads en bytes; parser blijft
strikt met minimum88PG en20bronbestanden. Bestaande publieke markers blijven ongewijzigd.
Definitief30gecombineerde bridge/opvolgerPASS/1,1min in
`/private/tmp/offline-c15d1-bridge-final-run.log`, vier verse88PG-runs/20bronhashes elk en
40modulehashes exact. Ruff/mypy/radon en review groen. Nog geen native verwerking van ACKB,
concurrente dubbele B-zender, browser-serverroundtrip, versleuteling of productieclaim.

C15d2 sluit native de volledige10naar12naar15-keten af met echte A/B-ACKs uit dezelfde nieuwe
PG-fixture. Beide lokaal voorbereide preimages zijn exact de PG-bytes. Twee koude lokale
ACK-handlers verwerken B eenmaal; beide intenties/ACKs blijven na tweede herstart bevestigd.
ACK15behoudt18uit tab2tijdens crypto. Abort op beide writes, hogere feed vóór/na B en geldig
ondertekende maar verwisselde ACKs behouden de juiste toestand.14nativePASS/38,2s in
`/private/tmp/offline-c15d2-successor-first-run.log`, twee verse88PG-runs/20bronhashes elk en
28modulehashes exact; review zonder blokkade. Geen modulewijziging nodig. Dit is verwerking
van eerdere echte serveracceptatiebytes; geen live roundtrip of dubbele echte B-zender.

C15d3 bewijst twee echte gelijktijdige serverhandlers voor A12en daarna B15. Per ronde
wacht de tweede werkelijk op de eerste: pg_blocking_pids plus transactionid-lock. De observer
ziet tot commit exact de vorige toestand. Beide krijgen bytegelijk ACK; na B zijn er twee
mutaties/receipts/audits/blocked intenties/ACKs en precies twee signer-calls totaal.
Twee native tabs starten vanuit queuedB en krijgen exact dezelfde oorspronkelijke PG-bytes.
16nativePASS/38,5s in `/private/tmp/offline-c15d3-concurrent-run.log`, twee verse88PG-runs,
20bronhashes elk en32modulehashes exact; ruff/mypy/radon en review groen. De concurrentie-
proef gebruikt COMMAND_SCHEMA+SIGNED_SCHEMA; geregistreerde admission staat apart in d1.
Samengesteld native/PG-bewijs, geen gezamenlijke HTTP-roundtrip. Python982regels onder1000.

C15e1 bewaart de uitkomst van een verzendpoging op het actieve transport: laatste poging
geweigerd of uitkomst onbekend. Dit is geen bewijs dat de operatie nooit is uitgevoerd.
Issue en lokale revisie committen samen; bytes, basis en invoer blijven intact. Retry en feed
wissen het issue niet. Alleen een passend echt ACK ruimt zijn eigen issue op; andere
basisconflicten blijven zichtbaar via needsReview. Koude herstart, CAS-races en native abort
op beide writes zijn getoetst. Een rode proef toonde ontbrekende indexverwijzing aan;
inspectie valideert nu ook alle actieve transportkoppelingen zonder opslag te wijzigen.
Definitief 34 issue/opvolgercontroles PASS in `/private/tmp/offline-c15e1-issue-final-run.log`
en 26 historie/wachtrijcontroles PASS in `/private/tmp/offline-c15e1-history-final-run.log`.
Acht verse runs met 88 PG-tests, elk 20 bronhashes, plus 120 modulehashes exact gecontroleerd.
Review zonder blokkade. Lokale diagnose, geen ondertekend NACK of productietoegangscontrole.

C15f1 bewaart klantidentiteit, oorspronkelijk transport en serverkoppeling in drie native
IndexedDB-stores. Reserveringen gelden tenantbreed, ook over actor/workspace/generatie;
clientaliases naar dezelfde serveridentiteit blijven toegestaan. Een echt geverifieerd ACK
schrijft mapping, bevestigde identiteit en ontvangststatus atomair. Naam en mail uit de
opdracht worden geen bevestigde serverprojectie. Exacte duplicates zijn alleen een no-op
als alle drie de rijen consistent zijn. Inspectie verifieert een opgeslagen ACK opnieuw.
22 browsercontroles PASS/42,4s in `/private/tmp/offline-c15f1-customer-complete-run.log`:
koude herstart, twee tabs, bigintstrings, actuele binding tijdens crypto, drie abortpunten,
bestaande mappings, scope-reserveringen, aliassen en beschadigde bevestigde opslag.
Twee verse runs met 88 PG-tests, elk 20 bronhashes, plus 66 modulehashes exact gecontroleerd.
De aliasproef gebruikt een afzonderlijk synthetisch ondertekend bewijs; de gewone klant-
proeven gebruiken het echte PG-ACK. Nog geen afhankelijke order, liveness, versleuteling,
productietoegang of hardcrashbewijs. Bron: entity-chain.js en entity-chain.spec.js.

C15f2a laat een afhankelijke order lokaal klaarzetten als de exacte klantreservering bestaat.
Oorspronkelijke customer_client/predecessor en PG-preimage blijven behouden. MarkSent wacht
op sent of acknowledged klanttransport; dit is uitsluitend lokale transportvolgorde, geen
bewijs van serveracceptatie of bestaan. De order blijft pending; order-ACK is nog gesloten.
Scope, soort, client en voorganger worden bij verzending en inspectie opnieuw gecontroleerd.
Een door review gevonden consistente verschuiving van klantbinding én mapping is eerst rood
bewezen en gerepareerd met een directe binding aan de oorspronkelijke klantidentiteit.
Definitief 40 native controles PASS in `/private/tmp/offline-c15f2a-dependent-final-run.log`,
inclusief koude herstart, twee tabs, originele bytes, latere epoch, vreemde voorgangers/scope,
beide abortpunten, unieke botsingen en beschadigde opslag. Vier verse 88-PG-runs, elk 20
bronhashes, en 120 modulehashes exact gecontroleerd. Module blijft een synthetische proef;
cryptografische ouderverificatie voor orderbevestiging, staged ACK en liveness volgen apart.

C15f2b bewaart een native geverifieerd vroeg order-ACK als oorspronkelijke receivedAck,
zonder de pending identiteit al te bevestigen. Resume leest alleen die opgeslagen bytes,
wacht op klantbewijs en verifieert klant plus order buiten de schrijftransactie. Daarna
worden beide actuele kanten opnieuw gebonden; ordermapping, bevestigde identiteit met
klantrelatie en ACK/status committen samen. Inspectie herverifieert ook opgeslagen bewijzen.
Dubbele ontvangst overschrijft niets. Een aangetoonde race met verwerking in een tweede tab
is hersteld via maximaal één extra snapshot en verificatie, zonder tussentijdse write.
Definitief 46 ontvangst/ordercontroles PASS in `/private/tmp/offline-c15f2b-receipt-final-run.log`
en 22 klantcontroles PASS in `/private/tmp/offline-c15f2b-customer-final-run.log`. Zes verse
88-PG-runs, elk 20 bronhashes, en 204 modulehashes exact gecontroleerd. Koude hervatting,
staging-abort, drie bevestigingsabortpunten, actuele parentcorruptie en twee tabs getoetst.
Nog geen liveness/feed, encryptie of productieauthenticatie. Nieuwe ordervelden hebben geen
migratie vanuit het eerdere proefrecordformaat; dat wordt gesloten geweigerd en niet gewist.

C15f2c0 bereidt de tests voor op een expliciete proefdatabase-upgrade: tien rechtstreekse
open-aanroepen in de drie entity-specs gebruiken de bestaande versie en wijzen openfouten af.
De module en alle inhoudelijke assertions blijven gelijk. De bestaande 46 ordercontroles en
22 klantcontroles slagen in `/private/tmp/offline-c15f2c0-helper-orders-run.log` en
`/private/tmp/offline-c15f2c0-helper-customers-run.log`. Zes verse 88-PG-runs, 20 bronhashes elk,
204 modulehashes exact. Dit is alleen testvoorbereiding; de database blijft nog op versie 1.

C15f2c1 scheidt historische identiteit van waargenomen bestaan. Observe bewaart een exact
getypeerde synthetische feedwaarneming per scope, soort en stabiele serverUUID. Zonder feed
blijft availability unknown, ook na ACK; tombstones blijven permanent. Aliases delen dezelfde
waarneming, numeriek ID-hergebruik met andere UUID niet. Een staged order-ACK kan al de eigen
UUID bewijzen. Availability verifieert native en bindt daarna actuele state opnieuw voordat
zij eigen/klantwaarneming samen leest. NeedsReview duidt tombstones aan; unknown blijft apart.
De proefdatabase krijgt alleen een nieuwe observations-store. Huidige v1-records blijven
behouden; geblokkeerde upgrade wijzigt later niets. Verkeerde namen of native sleutelmetadata
falen gesloten. Een reviewbevinding over metadata is eerst rood bewezen en gerepareerd.
Definitief 50 beschikbaarheid/klantcontroles PASS in `/private/tmp/offline-c15f2c1-availability-final-run.log`
en 46 order/ontvangstcontroles PASS in `/private/tmp/offline-c15f2c1-orders-final-run.log`.
Acht verse 88-PG-runs, elk 20 bronhashes, en 288 modulehashes exact gecontroleerd. Dit voegt nog
geen verzendblokkade bij verwijderde klanten toe; die volgt apart. Geen echt feedkanaal,
productiemigratie, encryptie of fysieke apparaattest bewezen.

C15f2c2 controleert bekende klantverwijdering binnen dezelfde schrijftransactie als de eerste
orderverzending. De gebruikte klant-UUID komt uit native geverifieerd bewijs en wordt aan de
actuele parentpreimage, ACK, identiteit en mapping gebonden. Een klant die nog queued is
blokkeert; een sent klant zonder lokaal ACK blijft pipelining toestaan onder de serverpoort.
Nieuwe parent- of eigen ACK tijdens verificatie krijgt begrensde hercontrole. Reeds sent
transport behoudt exact zijn retrybytes na delete; historische ACK-verwerking wist niets.
Definitief 46 verzend/beschikbaarheidscontroles PASS in `/private/tmp/offline-c15f2c2-send-final-run.log`,
46 order/ontvangstcontroles in `/private/tmp/offline-c15f2c2-orders-first-run.log` en 22 klant-
controles in `/private/tmp/offline-c15f2c2-customers-first-run.log`. Tien verse 88-PG-runs,
20 bronhashes elk en 342 modulehashes exact. Twee tabs, actuele tombstone/binding tijdens
crypto, parentbevestiging na snapshot, nieuwe staged ACK en aliases bewezen. Geen echte
zender, encryptie, productietoegang of hardcrashclaim.

C15g0 kalibreert een native dialoogbarrière vóór echte crashinjectie. Na de eerste of tweede
write-success pauzeert een unieke alert; Node wacht 120 ms en dismisses. Nog in
dezelfde callback wordt een nieuw verzoek op de transactie geaccepteerd, waarna native abort
beide stores terugrolt. Vier controles PASS in `/private/tmp/offline-c15g0-calibration-final-run.log`,
ook na koude offline herstart; vier geserveerde modulehashes exact. Chromium 156.0.8078.4,
WebKit 27.2, Node v25.6.1. Alleen kalibratie in deze configuratie; geen proceskill, hardcrash,
commitduurzaamheid, PostgreSQL-run of fysieke apparaattest in deze stap.

C15g1 bestuurt uitsluitend één zelf gestarte proefbrowser via een eigen Node-worker. De
controller controleert gepinde Playwright-bronnen, exact één launcher, actuele parent/PID/
procesgroep/uid en echte exit plus browserdisconnect. Alleen deze aantoonbaar eigen groep
krijgt SIGKILL. IPC kent vaste acties en begrensde berichten; cleanup raakt alleen de eigen
worker en diens geregistreerde browser. Vier controles PASS in
`/private/tmp/offline-c15g1-owned-first-run.log`: normale sluiting en echte SIGKILL in Chromium
156.0.8078.4 en WebKit 27.2, gevolgd door koude offline start met exact de gecommitteerde
marker en nul serverrequests. Vier procesbewijzen en twintig bronhashes exact gecontroleerd.
Geen kill midden in een ketentransactie, machinecrash, powerloss of volledige telling van
alle browserhulpprocessen bewezen. C15 blijft open voor echte mutatie-crashproeven.

C15g2 breekt de eigen browser werkelijk af tijdens verwerking van het oorspronkelijke PG-
antwoord op A12, terwijl B15 lokaal pending blijft. Beide write-successpunten moeten koud
exact de oude toestand teruggeven; na native complete moet de gehele bevestiging blijven.
Dezelfde originele ACK verwerkt daarna eenmaal of is een no-op. Nieuwere invoer15 blijft
in alle gevallen. Fasebewijs, unieke nonce, terminale evaluatieafloop, SIGKILL en disconnect
zijn gebonden; een te vroege crashaanvraag en vrijgegeven pauze mogen geen crashclaim geven.
Twaalf controles PASS in `/private/tmp/offline-c15g2-arming-final-run.log`: acht ACK-controles
en vier procesregressies. Twee verse 88-PG-runs/20 bronhashes elk, 16 geserveerde modulehashes,
tien procesbewijzen/50 runtime- en bronhashes exact. Geen testabort in de crashroute. Dit
bewijst scalar ACK-procescrashes, geen powerloss, HTTP-roundtrip of overige C15-overgangen.

C15g3a bewijst browsercrashes bij scalar start, append en markSent, na iedere afzonderlijke
write-success en native complete. Veertien controles PASS in
`/private/tmp/offline-c15g3a-mutations-first-run.log`; twaalf ACK/procesregressies PASS in
`/private/tmp/offline-c15g3a-ack-regression-run.log`. Koud worden alle ruwe records én sleutels
exact getoetst. Geen halve reservering of verloren/verdubbelde intentie; postcommit weigeren
start en oude append-CAS hun herhaling, markSent geeft dezelfde bytes zonder nieuwe write.
Vier verse 88-PG-runs/20 bronhashes elk, 44 modulehashes en 24 procesbewijzen/120 bronhashes
exact. Review zonder bevinding. Voorbereiden/vervangen, feed/issue en entities blijven open.

C15g3b bewijst harde browsercrashes bij prepare en replaceQueued, op alle twee respectievelijk
drie write-successpunten en native complete. Veertien controles PASS in
`/private/tmp/offline-c15g3b-successors-first-run.log`; 22 scalarregressies PASS in
`/private/tmp/offline-c15g3b-mutation-regression-run.log`. Koud blijven ACK A, eigen B15 en
alle oorspronkelijke bytes behouden. Een vervanging bewaart oude B als superseded en krijgt
een nieuwe UUID op de actuele basis; geen halve historie. Ruwe records en sleutels exact,
oude CAS na commit geweigerd. Zes verse 88-PG-runs/20 bronhashes elk, 72 modulehashes en
34 crashbewijzen/170 bronhashes exact. Review zonder bevinding; feed/issue/entities blijven open.

C15g3c bewijst crashes bij feed-delete en recordIssue, op alle write-successpunten en native
complete. Tien controles PASS in `/private/tmp/offline-c15g3c-review-first-run.log`; 28 eerdere
scalarcontroles PASS in `/private/tmp/offline-c15g3c-seed-regression-run.log`. Ruwe records en
keys blijven exact oud of volledig nieuw; A12/B15 blijven pending. De tombstone blijft null,
ook bij een laat echt ACK op dezelfde revisie. Een issue bewaart oorspronkelijke transportbytes;
oude CAS faalt na commit, dezelfde reden met actuele CAS is een no-op. Zes verse 88-PG-runs,
20 bronhashes elk, 76 modulehashes en 38 crashbewijzen/190 bronhashes exact. Hiermee hebben
alle acht scalar-datamutaties begrensd crashbewijs; entity- en schemaovergangen blijven open.

C15g4 bewijst echte browsercrashes bij orderreservering, verzendmarkering en duurzame vroege
ontvangst. Veertien controles PASS in `/private/tmp/offline-c15g4-entity-first-run.log`;
22 scalarregressies PASS in `/private/tmp/offline-c15g4-scalar-regression-run.log`. Koud zijn
alle vier stores, sleutels en records exact oud of nieuw. Order-send gebruikt een native
bevestigde klant; staged orderbewijs blijft pending zolang het klantbewijs ontbreekt.
Een compacte seed-digest bewaakt de volledige voorstaat zonder rawACKs door begrensde IPC.
Zes verse 88-PG-runs/20 bronhashes elk, 86 modulehashes en 34 crashbewijzen/170 bronhashes
exact. Review zonder bevinding. Klantacceptatie, orderbevestiging en observatiecrashes volgen;
schemaovergangen en de volledige C15-afronding blijven open.

C15g5 voegt crashes toe bij klantacceptatie, order-resume en orderverwijderwaarneming. De
uitgebreide matrix geeft 34 PASS in `/private/tmp/offline-c15g5-entity-first-run.log`, inclusief
de veertien eerdere gevallen; acht scalarregressies PASS in
`/private/tmp/offline-c15g5-scalar-regression-run.log`. Twintig nieuwe afbreekpunten bewaren
originele ACKs, idmapping, klantrelatie en beide tombstones. Resume gebruikt uitsluitend
opgeslagen receivedAck; late bevestiging maakt niets live. Vier verse 88-PG-runs/20 bronhashes
elk, 118 modulehashes en 40 crashbewijzen/200 bronhashes exact. Review zonder bevinding.
De zes entity-datamutaties hebben nu begrensd crashbewijs, naast de acht scalarovergangen.
Schema-aanmaak/upgrades blijven open; dit is nog geen volledige C15- of productieafronding.


C15g7a kalibreert native schemawijzigingen vóór echte schema-crashes. Acht controles PASS/
9,4s in `/private/tmp/offline-c15g7a-calibration-first-run.log`: nieuw 0→1 en bestaand 1→2,
na store- of indexaanmaak, in beide engines. Na 120 ms Node-pauze zijn store, index en put
nog native toegestaan; alleen deze kalibratie doet daarna expliciet abort. Alle oude
metadata/keys/records blijven warm en koud exact; een ontbrekende DB wordt niet geopend.
Acht fase-/timingrapporten en modulehashes exact, review zonder bevinding. Gemeten hold
121-129,7 ms; geen native complete. Geen proceskill of applicatiemigratie in deze stap.


C15g7b bewijst echte crashes bij alle schema-aanroepen en native complete van scalar 0→1,
entity 0→2 en entity 1→2. Definitief 28 PASS/1,0min in
`/private/tmp/offline-c15g7b-catalog-first-run.log`: 22 crashes plus zes negatieve vrijgaven;
42 eerdere scalar/entitycontroles PASS/1,9min in
`/private/tmp/offline-c15g7b-data-regression-run.log`. Zes verse 88-PG-runs/20 bronhashes elk,
258 modulehashes, 62 crashbewijzen/310 hashes en 54 koude inspecties exact gecontroleerd.

De eerste run had 21 PASS/7 FAIL: Chromium gaf in de catalogus soms nog een ongecommitteerde
versie, terwijl native open reeds de oude staat las. De inspector meet beide afzonderlijk;
alleen een aantoonbaar lege oldVersion0-probe mag expliciet worden afgebroken. Geen abort
in het echte crashpad. Alle bestaande metadata, indexen, keys en oorspronkelijke bytes
blijven exact; opgeslagen orderantwoord hervat eenmaal na upgrade. Reviews zonder blocker.

C15 is hiermee begrensd afgerond als synthetische keten-/mappingproef: 10→12→15, late ACK,
feed vóór/na ontvangst, echte PG-deduplicatie, onafhankelijke takken, onveranderlijke sent
bytes, queued vervanging met nieuwe identiteit en behoud na eigen browser-SIGKILL. Alle
acht scalar- en zes entity-datamutaties plus drie schemaovergangen zijn afgedekt. Dit
volgt de eerdere open tussenstanden op. Geen gezamenlijke HTTP-roundtrip, powerloss,
C09-volume/encryptie, C11-productie-integratie of volledige offline backoffice geclaimd.


C09h1 voegt `vault-pages.js` toe: een volledige gepagineerde cryptoscan boven de ongewijzigde
C10-primitieven. Tien native controles PASS/31,1s in
`/private/tmp/offline-c09h1-pages-strengthened-run.log`, dertig modulehashes exact. Beide
engines verifiëren koud 257 records van 40 KiB, samen 10.526.720 bytes, twee leaves en
260 opgeslagen rijen. Er komt uitsluitend een bevroren samenvatting vrij na volledige
controle; iedere eigen plaintextbuffer is gewist vóór de volgende decryptie. Geen plaintext-
leeshandle, toegangsrecht of activatie. Native cursoraudit met positieve controle gemeten.

Ontbrekend, extra, verwisseld, corrupt, foutief hertekend, andere scope/generatie/collectie,
gewijzigde headerbinding, niet-canonieke UTF-8 en afbreken bij laatste decrypt blijven dicht.
Native bronrevision detecteert vervanging met hetzelfde aantal rijen, zowel vóór volgende
get als bij eind-count. Getters worden niet uitgevoerd; gedeelde invoerbomen zijn begrensd.
Reviews leidden tot scherpere lengte- en raceproeven, alle daarna groen. C09 blijft open
voor echte domeinrecords/relaties, twee versleutelde bases, pending/receipts, export en update-
reserve. Dit verifieert een gelezen snapshot, geen actuele activatie of C11-toegang.


C09h2 voegt `vault-pages-writer.js/spec` en native append-CAS toe. Definitief 32 native
controles PASS/1,0min in `/private/tmp/offline-c09h2-writer-fixed-run.log`, inclusief tien
h1-regressies; 118 modulehashes exact. Twee generaties van ieder 257×40KiB blijven koud
volledig verifieerbaar. Een falende derde kandidaat behoudt beide eerdere kopieën. Root
komt pas na alle duurzame writes en exact het verwachte aantal én bytetotaal; daarna moet
de volledige scan de eigen rootHash en laatste revision bevestigen. Geen activatie.

Review vond en rood bewees twee fouten: wachten op hangende producer-next/return hield de
sessie vast, en een verkeerd gekoppelde native partitie kon succes melden. Nu onderbreekt
abort het wachten, sluit de sessie vóór producentcleanup en bindt iedere native append
de volledige selectie binnen dezelfde transactie. Twee schrijvers mengen niets; late
append-abort houdt revision en row samen oud. Bytetotaal, caller-mutatie en echte offset-
inhoud zijn apart bewezen. Alleen begrensde huidige-recordkopieën, geen één-bufferclaim
voor schrijven. Domeinverpakking, echte receipts, export en assetreserve blijven open.


### C16a1: onafhankelijk herstelrecord en native gate

De geïsoleerde proef krijgt een apart controlvolume, vaste lock-inode en strict gevalideerd
controlrecord. Gewone toegang houdt shared vast; herstel houdt exclusive, publiceert eerst
nieuwe UUID/teller/restoring en geeft pas na manifestbevestiging en normale bodyafloop ready.
Alleen expliciete lege bootstrap mag initialiseren. Attach, beschadiging en ontbrekende
bestanden herstellen zichzelf nooit. Resume bindt dezelfde poging en verhoogt niet opnieuw.
De vaste runnerstand `--restore-control` verandert het standaard oraclemanifest niet.

Publicatie gebruikt tempfile, file-fsync, replace en directory-fsync. Een bodyexception
laat restoring staan, ook na een ready-aanroep binnen die body. Een fout tijdens de laatste
directorysync kan na gecontroleerde body een leesbare ready achterlaten; dat is een fout
in bevestigde duurzaamheid, geen bewijs van een ongecontroleerde restore. Zes native tests
PASS/0,041s in `/private/tmp/offline-c16-control-a1-final-pg-run.log`; alle 22 bronhashes exact.
Ook 88 standaardproeven PASS/7,047s in `/private/tmp/offline-c16-a1-default-final-pg-run.log`,
exact twintig bronhashes en vier publieke markers. Resume herpubliceert dezelfde generatie
volledig vóór de body, ook na eerdere directorysyncfout. Een onafhankelijke subprocess kan
geen exclusive krijgen tijdens beide shared gates. Review, Ruff, mypy en formatter groen.
Echte PG-acceptatie volgt in C16a2, echte backuprestore in C16b.


### C16a2: generatiegate om volledige PostgreSQL-acceptatie

`apply_guarded` kopieert de oorspronkelijke opdracht vóór lockwacht en houdt de shared
gate vast om de hele bestaande `apply_signed`, inclusief principalchecks, signing en
echte commit of rollback. Een verschil in externe UUID of teller weigert vóór die handler,
ook voor bekende retries. De proef roteert alleen control; SQL-authority blijft bewust oud.
Tests pauzeren na de receiptwrite en toetsen onafhankelijke observerstaat, native EX,
commit/rollback, oorspronkelijke ACK en caller-mutatie tijdens wachten. Geen DB-restoreclaim.

Tien tests PASS/0,212s in `/private/tmp/offline-c16-control-a2-first-pg-run.log`, 23 bronnen
exact. Zes controlregressies plus vier echte PG-tests bewijzen commit, rollback, weigering
vóór SQL en commandkopie. De 88 standaardtests PASS/6,808s in
`/private/tmp/offline-c16-a2-default-regression-pg-run.log`, twintig bronhashes/vier markers
exact. Native EX is aantoonbaar geblokkeerd na receiptwrite; herstel ziet pas de volledig
gecommitteerde of teruggedraaide staat. Onafhankelijke review zonder blocker.


### C16b1: echte backuprestore met oorspronkelijke opdrachtbewijzen

Een vaste hostrunner laat de eigen PG16-container dumpen en terugzetten. De proofcontainer
houdt de exclusieve controlgate en krijgt geen Docker-socket. A vóór backup blijft na
restore bestaan; B met behouden ACK en C met bewust verworpen antwoord verdwijnen uit SQL.
Alle originele opdrachten blijven vóór gewone retry geblokkeerd. Exacte tabellen en
sequence worden vóór actuele authoritypromotie vergeleken. Native tools, drie fasen en
bewijsbehoud vormen één proef; protocolfouten/crashes en providerreconciliatie volgen apart.

Twee tests PASS/0,662s; log `/private/tmp/offline-c16-database-b1-typed-pg-run.log`, 23 bronhashes exact; dump24.488bytes. Tien controlregressies en 88 standaardtests eveneens PASS.


### C16b2: uitgevoerde provideractie en verdwenen serverbevestiging

Een lokale providerfake bewaart fysieke uitvoeringen los van beschikbare receipts, buiten
SQL-backup en controlmap. B/C voeren uitsluitend in de arrangefase elk één fake-effect uit;
SQL-effectreceipts worden daarna vastgelegd. Restore verliest die serverreceipts echt.
Na opnieuw openen bewijst B's onafhankelijke receipt eerdere uitvoering; C zonder receipt
blijft onbekend. Beide verbieden uitvoering, met een spy tegen onbedoelde dispatch.
Oude opdrachten blijven origineel; alleen een expliciete nieuwe D met generatie2 mag
weer normaal worden geaccepteerd en idempotent bevestigd. Geen echte provider wordt benaderd.

Drie tests PASS/0,639s in `/private/tmp/offline-c16-database-b2-hook-pg-run.log`, 24 bronhashes
exact; tien SQL-tabellen en sequence hersteld uit 25.494 archivebytes. Twee fake-uitvoeringen
blijven bestaan, nul dispatch na restore, één bekend/één onbekend resultaat. D plus retry
laat exact twee commandreceipts en één oorspronkelijke geblokkeerde intentie achter.
Standaard 88 PASS/7,218s in `/private/tmp/offline-c16-b2-default-regression-pg-run.log`,
twintig bronnen/vier markers exact; onafhankelijke review zonder blocker.


### C09h3: volledige basisrecords in begrensde cryptobatches

`domain-batches.js` bewaart alle {id,data}-velden, met gettervrije begrensde kopieën, exacte
UTF-8, tenant/revisie en contigue IDs per soort. Basisrelaties verwijzen binnen die
inventaris; documentRefs worden alleen tegen gedeclareerd documentCount getoetst, nog
niet tegen aanwezige documentbytes. Maximaal 256 records en 1MiB per frame; grote rijen
worden expliciet geweigerd. Een basis zonder rijen krijgt alleen een domeinmanifest.

Plan- en schrijfpassage moeten dezelfde volledige framehashketen, totalen en soortaantallen
opleveren. Pas na de tweede volledige passage volgt het domeinmanifest; de bestaande writer
publiceert daarna zijn cryptoroot. Een wijziging van gelijke lengte krijgt dus geen root.
Decoder valideert één frame/context/ordinal, en verleent geen toegang of datasetvrijgave.
Native S wordt koud volledig vergeleken; M-codec vergelijkt iedere rij met een onafhankelijke
generator zonder alle records tegelijk te bewaren. Native M-opslag en reserve blijven open.

Definitief zeven PASS/16,7s en één bewuste overslag van de dubbele Node-proef in
`/private/tmp/offline-c09h3-domain-final-run.log`: dertig browsermodulehashes en twee Node-
bronhashes exact. M: alle 720.032 rijen, 2.813 databatches plus manifest, 121.024.173 framebytes
voor de writer. Beide engines lezen koud twee bases van 424 volledige records en een lege
basis uit ciphertext. Een inhoudswijziging van gelijke lengte geeft geen manifest/root.
Twee onmogelijke first/index-combinaties zijn rood aangetoond en gesloten; 21 negatieve
gevallen per engine. Beide onafhankelijke reviews zonder resterende blocker.


### C09h4: oorspronkelijk lokaal werk naast nieuwe basisversies

Een begrensd werkprofiel bewaart zes versleutelde records: twee oorspronkelijke C14D
opdrachten, één gedeeld admissionticket, beide oorspronkelijke ACK-envelopes en de native
klant-/ordertoestand. Het profiel bindt het vaste synthetische cryptoaccount expliciet aan
de oorspronkelijke servercontext. Nieuwe basisgeneratie 2 herschrijft die context niet.
De klant blijft confirmed; de verzonden order blijft pending met ontvangen bewijs.
Inspectie bevestigt niets automatisch. Ticketexpiry bewaart de bytes en blokkeert alleen
nieuwe eerste indiening volgens het bestaande admissioncontract.

Zes browserproeven PASS/32,0s in `/private/tmp/offline-c09h4-work-final-run.log`: twee verse
PG-runs van elk 88 tests/twintig exacte bronnen; 78 geserveerde modulehashes exact.
Beide engines lezen na volledige browserexit en serverstop de eigen kluis en beide bases;
alle vijf oorspronkelijke bytebuffers en lokale toestanden zijn exact, nul serverrequests.
Twaalf geldig opnieuw versleutelde verkeerde relaties plus een vreemd verwacht account
worden geweigerd per engine. Callerwijziging tijdens crypto verandert de eigen kopieën niet;
een getter wordt geweigerd zonder uitvoering. De bestaande kluis blijft bytegelijk.

Dit bewijst een quiescente export van twee lokale entiteiten, geen gezamenlijk snapshot
van concurrerende schrijvers. De oorspronkelijke EntityChain-bron is nog onversleuteld.
Basisvoorbereiding en werkpakket leven in afzonderlijke databases; activatie, terugimport,
C11-toegang, scalarwerk en native M-reserve blijven open. C09 is nog niet afgerond.

Read-only review vond uitsluitend cleanupgaten in de proeffixture; deze zijn gesloten.
De definitieve bron is opnieuw getest; geen resterende reviewblocker.


### C20: tussenstand, geen afsluiting

Stand 2026-11-08, gescheiden naar soort:

- **UI-akkoord:** alleen de mockup van de compacte status naast het belletje. Er is geen productierender.
- **Geslaagde technische proeven:** C06 tot en met C17, begrensd zoals in `BESLUIT.md`.
- **Lopend:** C18, de echte duurproef. Het startjournaal is geslaagd; de eerste dagcheck volgt via launchd. Vroegste finish 2026-11-15.
- **Niet gebouwd:** alle productiemodules en domeinen uit `VERVOLG_DEKKING.md`.

Tracker: er is geen backlogitem op Done gezet of aangemaakt. Er staat een projectnote in de vault (in-progress) en een geheugenregel. De bewijsfase blijft onvoltooid tot de duurmeting is verwerkt en C19 is herzien.


### C19: voorlopig bewijsbesluit

`docs/research/backoffice-offline/BESLUIT.md` legt per proef het besluit vast. Voor de richting
is het GO: de fundering mag als productiespecificaties worden uitgewerkt. Voor de uitrol is het
NO-GO zolang de echte zevendaagse duurproef, Safari/iPad, een echte HTTP-server,
stroomuitval, de volledige writerdekking en de domeinen ontbreken. C18 loopt sinds
2026-11-08; na `finish` wordt het besluit herzien. Geen enkele module is hiermee vrijgegeven.


### C18a: duurproef klaargezet

Voor de verplichte zevendaagse duurtest staat een bevroren meetscript met draaiboek klaar
(`docs/research/backoffice-offline/DUURPROEF.md`). De zelftest bewijst dat het meten werkt
en dat te vroeg, een verzette klok of gewijzigde bestanden nooit tot een geslaagde duurproef
leiden. Er is nog geen enkele echte dag gemeten; C18 en de zevendagenbelofte blijven open.


### C17e: verouderde gegevens vragen na 24 uur aandacht

De productowner koos op 2026-11-08 een drempel van 24 uur. Vanaf precies 24 uur oud vraagt de knop
aandacht en zegt het paneel "Ga online om bij te werken."; één milliseconde eerder niet.
Is de ouderdom onbekend terwijl er een versheidsbron is, dan vraagt de knop ook aandacht.
Acht versheids- en conflicttests PASS/9,2s in `/private/tmp/offline-c17e-stale-run.log`;
veertien status- en toegangstests PASS/18,5s in `/private/tmp/offline-c17e-status-regression-run.log`
en tien downloadtests PASS in `/private/tmp/offline-c17e-downloads-regression-run.log`.
Mutatie zonder drempel is rood in `/private/tmp/offline-c17e-mut-stale-run.log`.


### C17d: conflicten zichtbaar in de compacte status

Komt er een nieuwe basis binnen terwijl er lokale wijzigingen wachten, dan vergelijkt de proef
per wijziging de rij waarop hij gemaakt is met de rij in de nieuwe basis. Wijkt die af (online
gewijzigd, verwijderd of aangemaakt), dan toont het paneel "1 conflict vraagt een keuze; je
lokale invoer blijft bewaard" en vraagt de knop aandacht. Gelijke gegevens in een andere
sleutelvolgorde zijn geen conflict; een object dat alleen lokaal bestaat ook niet. Een leesfout
geeft "Conflicten: onbekend" met aandacht. Wachtende wijzigingen blijven exact staan, ook na
een koude offline start; het conflictscherm met oorspronkelijk, lokaal en online volgt later.

Vier tests PASS/4,9s in beide engines in `/private/tmp/offline-c17d-conflicts-run.log`.
Mutaties zonder gesorteerde vergelijking en zonder conflictaandacht zijn rood. Volledige
standaardsuite als regressie in 750 PASS/4 bekende skips/22,8 min,
`/private/tmp/offline-c17d-full-regression-run.log`.


### C17c: gegevensouderdom uit een getekende snapshotverklaring

Het statuspaneel toont nu van wanneer de lokale gegevens zijn, bijvoorbeeld "Gegevens van
8 november om 07:00 (3 uur oud)". De bron is een door de server getekende verklaring die
native wordt geverifieerd en exact aan de actieve basis (generatie en cursor) gebonden is.
Na een nieuwe basis geldt de oude verklaring niet meer. Elke afwijking, een vreemde sleutel,
een andere tenant, een niet-exacte payload of een tijd in de toekomst geeft "Gegevensouderdom:
onbekend". Offline werkt dit zonder netwerkverkeer. Er is bewust geen leeftijdsdrempel met
aandacht verzonnen; die keuze ligt nog niet vast.

Vier tests PASS/3,6s in beide engines in `/private/tmp/offline-c17c-freshness-run.log`.
Mutaties zonder basisbinding en zonder klokgrens zijn rood. `storage.js` kreeg alleen een
leesmethode `head()`; volledige standaardsuite 746 PASS/4 bekende skips/23,1 min in
`/private/tmp/offline-c17c-full-regression-run.log`. Geen echte server- of Safari-claim.


### C17b: compacte status toont offline toegang uit de getekende lease

Het statuspaneel toont nu tot wanneer offline werken is toegestaan, bijvoorbeeld "Offline
toegang tot 22 november om 10:00 (nog 13 dagen)". De bron is uitsluitend een native
geverifieerde C11-lease; de bereikbaarheidsprobe zegt hier niets over. Onder zeven dagen
vraagt de knop aandacht met "Ga online om te verlengen". Verlopen, een teruggezette klok,
een vervalste of vreemde lease of een ontbrekende lease geven "Offline toegang niet geldig"
met aandacht. Een geldige lease bij onvolledige voorbereiding vraagt ook aandacht. Een late
oudere controle overschrijft geen nieuwere uitkomst en na afsluiten verschijnt niets meer.
Invoer en lokaal werk blijven bij verloop staan; offline vraagt dit geen netwerkverkeer.

Vier tests PASS/4,3s in beide engines in `/private/tmp/offline-c17b-access-final-run.log`;
veertien status- en toegangstests PASS/17,9s in
`/private/tmp/offline-c17b-status-regression-run.log`. Mutaties zonder leaseaandacht en
zonder volgordecontrole zijn rood. Render op 375 px in beide engines bekeken: paneel past.
Gegevensouderdom blijft onbekend tot er een getekende bron voor is; geen online toegangs-,
Safari- of iPadclaim.


### C17a: compacte status met echte opslag- en verbindingsuitkomsten

De synthetische status staat naast het belletje. Uitval toont Offline; het paneel opent
alleen door bediening. Niet-bewaarde invoer en opslagfouten krijgen zichtbare aandacht;
fouten staan ook bij de invoer. Alleen een voltooide native IndexedDB-transactie mag lokaal
bewaren bevestigen. Nieuwe invoer blijft onbevestigd wanneer een oudere save later terugkomt.
Voorbereiding, pending en bereikbaarheid zijn afzonderlijke bronnen; een leesfout wordt
onbekend. Gegevensouderdom, online toegang en volledige synchronisatie blijven onbekend.

Tien tests PASS/14,5s in `/private/tmp/offline-c17a-status-final-run.log`; dertig bestaande
harnasregressies PASS/20,9s in `/private/tmp/offline-c17a-harness-regression-run.log`.
Vijftig geserveerde hashes exact. Native rollback, koude pending, late reads over scopewissel,
echte serveruitval binnen 2s met navigator online, foutieve/hangende antwoorden en draft-race
zijn getoetst. Beide engines hebben visueel gecontroleerde renders op 375/768/1280px;
44px knoppen, focus, Escape, buitenklik inclusief bel en geen horizontale overflow.

Alleen deze proef krijgt expliciet inline style-toestemming in de harnas-CSP; productie
blijft ongewijzigd. De oude localStorage-save is geen bron van de nieuwe indicator.
C17 blijft open voor echte toegangsduur, versheid, globale wijzigingen/conflicten en volledige
C09-gereedheid. Dit is geen productrender of fysiek iPad-/Safari-bewijs.


### C16c: herstelprotocol wijst gedeeltelijke en mislukte uitvoering af

De replycontrole verlangt nu een echte integer-ID. Python-gelijkheid liet daarvoor ook
True en 1.0 toe als ID 1; beide zijn eerst rood aangetoond. Een zelfstandige native
procesproef toetst halve antwoorden, EOF, falende versie-/dump-/restoretools en een proces
dat na complete evidence alsnog met exit 7 eindigt. Geen van deze fouten telt als succes.

Drie tests met dertien vaste scenario's PASS/2,646s in
`/private/tmp/offline-c16c-protocol-observed.log`, twee bronhashes exact, host Python 3.12.12.
De tools zijn lokale fakes; dit bewijst procesframing en afwijzing, geen extra PG-restore.
Review wees op een kind dat pipes openhoudt nadat zijn ouder stopt. Ook dat scenario is
nu native getoetst: de eigen groep wordt bij timeout opgeruimd en de timeout blijft een fout.
Ruff, Black-opmaak, mypy en complexiteitscontrole zijn geslaagd. C16 blijft open voor echte
herstel-fasecrashes en overdracht naar een andere origin/installatie met toegangsbinding.


### C09h5a: scalaropdrachten behouden hun eigen geregistreerde admissionticket

De bestaande C15D-proef exporteert nu ook ticketbytes, publieke admissiontrust en uitgiftetijd
uit dezelfde gecontroleerde registryrij. De oorspronkelijke A/B-opdrachten en ACKs blijven
ongewijzigd; er wordt geen extra ticket uitgegeven. De brug toetst signature, volledige
payload, context, epoch, opdrachtsoort en de dertigdagentermijn onafhankelijk in Node.

Tien brugtests PASS/27,5s in `/private/tmp/offline-c09h5a-ticket-first-run.log`; twee verse
PG-runs van elk 88 tests en twintig exacte bronhashes. Negatieven toetsen negentien extra
DTO-fouten, verkeerde sleutel en een cryptografisch geldig ticket voor een verkeerde epoch.
Pythonbestand 989 regels, onder de bestaande harde grens; read-only review zonder blocker.
Dit is PG/Node-bewijs. Native scalararchivering volgt; C15D en C14D blijven afzonderlijke
resetfixtures met eigen sleutels en overlappende operatie-UUIDs, geen gezamenlijke namespace.


### C09h5b: nieuwere scalarinvoer blijft naast oorspronkelijke bewijzen behouden

WorkProfile.createScalar bewaart een afzonderlijk pakket met A12 lokaal bevestigd, B15
verzonden maar nog pending, en nieuwere lokale intentie 18 zonder verzonnen transportopdracht.
Beide oorspronkelijke raw ACKs worden native opnieuw gecontroleerd. Alleen inspecteren
bevestigt B niet en verandert de zichtbare 18 of bevestigde basis 12 niet.

Tien profieltests PASS/1,1 min in `/private/tmp/offline-c09h5b-profiles-first-run.log`:
vier verse PG-runs van elk 88 tests/twintig exacte bronnen; 110 browsermodulehashes exact.
Beide engines herstellen de volledige scalarstaat en vijf oorspronkelijke byteblokken koud;
ticketexpiry behoudt de gegevens. Veertien opnieuw verzegelde verkeerde staten worden
geweigerd. De bestaande entityproeven blijven groen na hergebruik van de pakketbouw.
Read-only review zonder blocker. Het scalarprofiel betreft precies drie intenties en lokale
revisie 5; geen algemene conflictexport, terugimport, C11, gezamenlijke fixture of M-volume.


### C09h6: vier grote versleutelde gegevensbases blijven koud volledig intact

Beide browsers bewaren twee tenantbases in elk twee generaties gelijktijdig. Alle
2.880.128 oorspronkelijke rijen worden na volledige browserexit en serverstop batchgewijs
met onafhankelijke Node-iterators vergeleken. Geen volledige datasetarray, nul serverrequests.
De bestaande root-/leafverificatie en revisiecontrole blijven per basis actief.

Twee native tests PASS/8,1 min in `/private/tmp/offline-c09h6-encrypted-first-run.log`;
veertien geserveerde modulehashes exact. Bestaande volumefixturetests zes PASS/1,1s.
De browser rapporteert ongeveer 978 MB gebruik in Chromium en 980 MB in WebKit. Permanente
opslag is in beide niet toegekend. Dit is geen garantie voor behoud gedurende zeven dagen.
De zware proef draait alleen bij expliciete selectie; de bestaande zware volumetest ook.

Documentbytes en lokale werkprofielen ontbreken nog in deze grote proef. De 11.304
cryptorijen zijn record-, leaf- en rootwaarden, niet alle fysieke databaseentries.
Read-only review zonder blocker; volledige reserveruimte, activatie en C09 blijven open.


### C09h7: volledige bestanden in het versleutelde pagina-archief

DocumentFrames bewaart per bestand de oorspronkelijke identiteit, eigenaarverwijzing,
brondocument, MIME, grootte en hashes, gevolgd door raw chunks van maximaal 1 MiB.
Iedere chunk en het volledige bestand worden gecontroleerd. Alleen een volledig juiste
collectie krijgt een eindmanifest en de schrijver kan daarna zijn root publiceren.
Geheugen is begrensd per bestand tot 256 MiB plus kopieën; het M-profiel gebruikt 1 MiB.

Zes native tests PASS/7,2s in `/private/tmp/offline-c09h7-documents-budget-run.log`;
dertig modulehashes exact. Beide engines lezen twee volledige PNG-bestanden, drie chunks
en een lege collectie koud terug. Alle 1.114.149 oorspronkelijke bytes zijn onafhankelijk
in Node vergeleken; beide afbeeldingen worden native gedecodeerd. Geen serverrequests.
Drieëntwintig negatieven per engine weigeren verkeerde inhoud of bindingen. Een verkeerde
fullhash publiceert geen nieuwe root en laat de eerdere versleutelde collectie intact.

Dit is een afzonderlijke bestandsproef, nog geen grote M-belasting of basisactivatie.
De eigenaarverwijzing blijft behouden; bestaan van die eigenaar in de domeinbasis wordt
hier niet bewezen. Inspectiecallbacks zijn voorlopig totdat de volledige inspectie slaagt.


### C16d1: echte procescrashes tijdens publicatie van de herstelgeneratie

Een eigen proces wordt op tien vaste grenzen werkelijk gestopt en met SIGKILL beëindigd.
Vóór de eerste vervanging van het controlrecord blijft de oude ready-generatie bruikbaar;
de herstelbody is dan nog niet gestart. Daarna blijft de nieuwe generatie gesloten totdat
herstel volledig is geverifieerd en ready wordt gepubliceerd. Hervatten behoudt exact
hetzelfde herstel-ID, generatie-UUID, teller en manifesthash.

Eén native test met tien scenario's PASS/1,095s in
`/private/tmp/offline-c16d1-control-identity.log`; twee actuele bronhashes exact.
Elke stilstaande child houdt aantoonbaar de exclusieve gate; de ouder observeert SIGSTOP,
killt de eigen PID, reap volgt en die PID is verdwenen. Verkeerde resumes worden geweigerd.
Review versterkte het behoud van de identiteit over beide publicaties. Control zelf bleef
ongewijzigd. Dit is hostbewijs op Python 3.12.12, geen database-restore of stroomuitvaltest.


### C16d2: coördinatorcrash terwijl de echte SQL-restore nog loopt

De coördinator publiceert `restoring`; daarna wacht een echte PostgreSQL 16-restore (een
hostproces) midden in zijn transactie, met al gedane wijzigingen. Dan stopt SIGKILL de
coördinator. Opdrachten blijven geweigerd, ook met de nieuwe generatie, en een verkeerde
hervatting ook. De juiste hervatting sluit eerst de oude uitvoering af (eigen databaserol mag
niet meer inloggen, verbinding beëindigd), ziet dat diens transactie volledig is teruggedraaid,
herstelt opnieuw exact en publiceert pas dan `ready`. Zonder die afsluiting werd de test rood:
de oude restore committeerde alsnog. Geen stroomuitval- of clusterbewijs; origin-overdracht
volgt nog. Details en logs in het bewijscontract.

### C16e1: overdrachtsticket wordt precies eenmaal gebruikt

De proefserver geeft een ondertekend overdrachtsticket uit (bron, doel, manifest, generatie,
10 minuten geldig) en registreert het gebruik duurzaam op schijf. Precies één import kan een
ticket gebruiken, ook als twee processen het tegelijk proberen. Wie dezelfde import opnieuw
meldt, bijvoorbeeld na een kwijtgeraakt antwoord, krijgt exact dezelfde ondertekende
bevestiging terug, ook na verloop van het ticket. Een andere import, installatie, origin of
manifest wordt geweigerd. Voltooiing kan pas na gebruik en is ook idempotent. Dit is alleen
de serverkant.

### C16e2: overdracht naar een andere origin in de browser

Een bronprofiel op `localhost` exporteert twee versleutelde collecties als download. Een
ander profiel op `127.0.0.1` accepteert alleen een geldig ticket voor de eigen origin,
tenant, installatie en precies deze bundel. Het zet de bundel in lege staging, controleert
alles met het herstelmiddel, laat het gebruik registreren en activeert dan in één stap.
Nogmaals activeren verandert niets; een andere import of een verkeerd ticket wordt geweigerd
zonder iets te wissen. Chromium en WebKit groen.

### C16e3: echt werk naar een andere origin, met wedloop, crash en lease

3.000 echte opdrachten met 2.000 ACK's plus een blobcollectie gaan via een download van
`localhost` naar `127.0.0.1`. Twee doelprofielen proberen tegelijk te importeren: precies één
krijgt de bevestiging. Het winnende browserproces stopt na de bevestiging en vóór activatie;
na herstart vraagt het dezelfde import opnieuw aan, krijgt exact dezelfde bevestiging en
activeert pas met een geldige lease (een verlopen lease wordt geweigerd). Alle opdrachten en
ACK's komen bytegelijk terug, zonder netwerk. De bron bewaart zijn data tot de voltooiing is
geregistreerd. Daarmee zijn de herstel- en overdrachtsproeven van C16 begrensd rond; dit is
geen fysieke Safari/iPad-, stroomuitval- of productieclaim.

### C09h8: vier volledige M-bases plus 4 GiB bestanden koud in één profiel

Vier versleutelde M-domeinbases staan samen met vier aparte documentcollecties van ieder
1.024 PNG's (1 GiB) in één browserprofiel: 2.880.128 basisrijen en 4.096 bestanden, ruim
9,58 GB IndexedDB. Na een koude herstart leest iedere engine alle bases en alle bestanden
terug; ieder bestand wordt in Node opnieuw gegenereerd en bytegelijk vergeleken, het eerste
en laatste bestand per collectie ook als beeld gedecodeerd. Geen serverrequests.

WebKit PASS/23,3 min in `/private/tmp/offline-c09h8-combined-first-run.log` (budget 30 min).
Chromium haalde daar de 30 min net niet; de herhaalrun met alleen een ruimer budget van
45 min PASS/30,0 min in `/private/tmp/offline-c09h8-chromium-rerun-run.log`. Het mislukte
eerste Chromium-artefact telt niet mee. `/private/tmp/c09h8-evidence.py` groen.

Persistente opslag werd op geen van beide engines toegekend. Werk, export en de reserve
voor een updatepiek zijn nog niet meegenomen; dit is geen activatie- of productieclaim.


### C09h9a: volledige M-werkbelasting met echte oorspronkelijke serverbewijzen

De afzonderlijke bulkmodus maakt voor twee tenants ieder 10.000 objecten met drie vooraf
unieke opdrachten. A en B worden werkelijk geaccepteerd; C blijft niet ingediend. Daardoor
zijn er precies 40.000 ondertekende receipts en 20.000 pending opdrachten. Alle 60.000
preimages zijn vóór acceptatie opgeslagen en blijven exact behouden, evenals alle ACKs.

Eén native PostgreSQL-proef PASS/90,370s in `/private/tmp/offline-c09h9a-bulk-cast.log`.
Volledige joins onderscheiden geaccepteerde en pending opdrachten, naast tenantisolatie,
retries en ingetrokken rechten. Uitgaande effecten blijven blocked. Onafhankelijke review
versterkte de eindvergelijking van alle oorspronkelijke bytes met begrensde cursorhashes.
Dit is serverbewijs. Native werkopslag, de streamingbrug en volledige reserve blijven open;
de kleine bestaande profielen en hun limieten zijn ongewijzigd.
De 88 bestaande serverproeven slagen ook (8,587s); 21 bulkbronnen en twintig
regressiebronnen zijn exact gecontroleerd. Gepinde opmaak/lint, mypy en complexiteit groen.


### C09h9b1: oorspronkelijk M-werk verlaat de server exact als exportbestand

De bulkproef schrijft na alle controles één framed exportbestand: per opdracht tenant, fase,
de oorspronkelijke opdrachtbytes en, behalve bij de 20.000 pending opdrachten, de
oorspronkelijke ACK-bytes. De runner kopieert dat bestand eenmalig naar een nieuw lokaal pad.
Node controleert de bestandshash uit het serverbewijs, de volgorde, iedere canonieke opdracht,
iedere ES256-handtekening en beide hashes over alle invoer en ACK's.

PASS/1,2 min in `/private/tmp/offline-c09h9b1-export-run.log`; 45.344.739 bytes, 21 bronnen
exact. De invoerhash is gelijk aan die van C09h9a. Negen afwijkingen worden geweigerd, ook als
de bestandshash wordt bijgewerkt. De standaardregressie blijft groen (88 tests). Dit is nog
geen browseropslag: het werk staat pas in een volgende stap versleuteld in de kluis.


### C09h9b2: oorspronkelijk M-werk versleuteld in de browser, koud exact

Iedere engine haalt een verse serverexport op en bewaart per tenant 30.000 oorspronkelijke
opdrachten met 20.000 ACK's in een eigen versleutelde collectie. De browser controleert
iedere opdracht en iedere ACK zelf met ES256, ook opnieuw na een koude herstart. Alle 60.000
opdrachten en 40.000 ACK's komen bytegelijk terug; 20.000 opdrachten blijven pending.

Chromium en WebKit PASS/3,5 min in `/private/tmp/offline-c09h9b2-work-final-run.log`;
bouwen ca. 11 s en koud lezen ca. 7,5 s per tenant, ruim 61 MB versleuteld werk. Zes
afwijkingen worden geweigerd, waaronder een vervalste handtekening in een opgeslagen frame.
Een mutatietoets zonder ACK-controle werd rood. Nog niet samen met bases en documenten in
één profiel gemeten en geen reserve voor tweede basis, export of updatepiek.


### C09h9c: alles samen in één profiel, met gemeten reserve

Eén browserprofiel bevat tegelijk vier versleutelde M-bases (twee tenants, huidige en tweede
basis), vier documentcollecties van 1 GiB, het volledige werk (60.000 opdrachten, 40.000
ACK's), een versleutelde export van de 20.000 wachtende opdrachten en twee versies van de
echte statics (475 bestanden, 24 MB) als assetupdatepiek. Na een koude herstart zonder
netwerk komt alles bytegelijk terug.

De export gaat als echte browserdownload naar schijf (ca. 7 MB per tenant, zonder leesbare
opdrachten). Een leeg ander profiel importeert dat bestand met alleen het herstelmiddel en
leest alle wachtende opdrachten exact terug. Een gewijzigd teken in het bestand en het
herstelmiddel van de andere tenant worden geweigerd.

Gemeten opslag (Chromium / WebKit): basisset 4,79 GB, tweede basisset 4,79 GB, werk 124 /
123 MB, exportstaging 12 / 14 MB, iedere assetversie 24 MB; totaal ca. 9,8 GB. De begroting
vooraf (2x basis + werk + export + update) komt op 9,74 GB en past in de gemeten ruimte.
Chromium meldt maximaal 10 GiB extra beschikbaar, WebKit 10,8 GB. Persistentie is in beide
engines geweigerd. PASS Chromium 29,9 min en WebKit 21,1 min in
`/private/tmp/offline-c09h9c-full-run.log`; twee mutatietoetsen werden rood.

Dit is een meting op deze Mac, geen bewijs voor een iPad of Safari. De echte zevendaagse
duurtest blijft nodig; offline is niet productiegereed.
