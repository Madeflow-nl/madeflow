# Een broodje als cadeautje

**Status:** live v2.92.0 (26 sep 2026) bij Korenschoof, campagne 1 actief. De
uitgestelde specs uit de MVP-cut (26, 27, 33-36, 39, 40) en het bewijs 46-48 zijn gebouwd
op branch `feature-cadeau-rest` en wachten op release (zie het hoofdplan). De secties "Gebouwd in ..." hieronder zijn de bouwgeschiedenis; waar een
latere sectie iets vervangt, staat dat erbij.

**Sinds v2.98.0 (1 okt 2026):** aanmelden gaat in twee stappen, eerst een bevestigmail en pas
na de klik de cadeaumail met code. Zie "Aanmelden in twee stappen" hieronder; plan
`docs/plans/archive/PLAN_NIEUWSBRIEF_BEVESTIGMAIL.md`.

## Live (26 sep 2026)

- Release: merge `50876addc`, release `c21e4519c`, tag `v2.92.0` op secrets-commit `b9ba085b6`.
- Prod: tenant 1 (korenschoof), campagne 1 actief (`gift_campaign_activated`), product 2786
  "Broodje als cadeautje" (`hide_from_webshop`, geen kassaprijs), plafond 1.000.000,
  looptijd 1 jaar. Webshophost `bestellen.korenschoof.example`.
- Mail: Postmark prod-server 19722374. Cadeaumail via broadcast-stream
  `bakkerij-berichten`; doorgeven via `outbound` (transactioneel).
- Website Korenschoof live (website-merge `c4df2be`, secrets `16167ce`); de eerste live-aanmelding
  via korenschoof.example, de private gateway en de cadeaumail is op 26 sep afgeleverd.
- Feature-server-E2E (26 sep): aanmelden, klik-bevestiging, EUR 0-bestelling met cadeau
  gekoppeld, doorgeefmail precies één keer na "ophalen", mail aan een vriend zonder
  nieuwsbriefinschrijving.
- Bewust open (besluit van de productowner): juridische/providercheck van de mail aan een derde, en een
  kassaprijs voor het cadeauproduct.

Bronnen: hoofdplan,
commit-specs en
klikvoorbeeld.
Voortgang en werkelijk testbewijs leven in het hoofdplan; onderstaande matrix
beschrijft de nog te bouwen en te toetsen afspraken.

## Overeengekomen gedrag

Een bezoeker meldt zich op de website van Korenschoof aan voor berichten over
het hele erf. Sinds de ombouw van 30 sep 2026 krijgt die eerst een bevestigmail en pas
na de klik daarin de mail met de persoonlijke cadeaucode (zie "Aanmelden in twee stappen").
De code werkt in de gewone webshop, ook bij handmatige invoer. Geen accountplicht
of verplichte aankoop naast het cadeau. De eerste versie ondersteunt afhalen.

- Per tenant, campagne en genormaliseerd e-mailadres bestaat hoogstens één
  deelname met één eigen cadeaurecht en één doorgave naar een nieuwe ontvanger.
  Aanmelden én ontvangen levert dus geen twee rechten op. Dit bewijst geen unieke mens.
- Iedereen krijgt hetzelfde vaste cadeaubrood, één producteenheid per recht.
  Het concrete product-ID is nog niet gekozen. Extra aantallen, producten en opties
  blijven betaald; de server bepaalt de prijs en de korting is nooit hoger dan de basisprijs.
- Iedere code is **90 dagen vanaf uitgifte** geldig, met een eigen vastgelegde
  vervaldatum. Een nieuw ontvangen cadeau krijgt zijn eigen termijn. Resend,
  opnieuw aanvragen of een productwissel verlengt of vervangt een bestaand recht niet.
- De gever houdt zijn eigen broodje en mag **precies één cadeau doorgeven**.
  De ontvanger kan op dezelfde manier bestellen en eenmaal doorgeven; er is geen
  aparte grens aan de ketendiepte. Campagneplafond en capaciteit begrenzen de uitgifte.
- De gever vult het adres van de ontvanger in en ziet vooraf de volledige mail,
  met voorbeeldwaarden voor persoonlijke codes en links. De gevraagde route is
  rechtstreeks e-mailen; de vrijgave daarvan is nog een activeringsvoorwaarde.
- Zelfgift, een bestaande deelnemer en een tweede doorgave leveren geen nieuw
  recht op. Een geweigerde ontvanger verbruikt geen ongebruikte doorgave.
  Een retry na mailproblemen blijft bij dezelfde uitnodiging en hetzelfde recht.
- Campagne staat **standaard uit**. Pauze of stoppen van nieuwe uitgifte laat
  bestaande geldige rechten bruikbaar, met hun oorspronkelijke product en vervaldatum.
  Afmelden voor nieuws trekt het cadeau evenmin in.
- **Melding aan de bakker** (besluit van de productowner, 26 sep 2026): elke nieuwe aanmelding
  (nieuw recht, dus niet bij herhaalde invoer) geeft na commit één mail met voornaam,
  adres en tijdstip naar `tenant.notification_email`, anders `BAKERY_NOTIFICATION_EMAIL`.
  Zelfde patroon als de workshop-aanvraag; de melding komt vóór de klik-bevestiging, en
  een mislukte melding raakt de aanmelding niet. Code: `gifts/services/signup_notice.py`.

## Aanmelden in twee stappen (besluit van de productowner, 30 sep 2026)

Aanleiding (prod, 30 sep): van de eerste aanmeldingen was minder dan de helft bevestigd. De bevestiging zat
verstopt in de bestelknop van de cadeaumail, dus wie het broodje (nog) niet bestelde, bleef
pending en kreeg nooit berichten.

Nieuwe volgorde:

1. Aanmelden geeft het recht uit en zet de aanvraag op pending, zoals eerder. Er gaat één
   **bevestigmail** uit (`templates/emails/gift_signup_confirm.html`/`.txt`, renderer
   `render_gift_confirm_mail` in `gifts/services/mail_content.py`): geen code, geen
   afmeldknop (nog niet aangemeld), een persoonlijk vakje van de bakker en de knop
   "Bevestig mijn aanmelding". De link is `/cadeau/aangemeld/#bevestig=<token>`
   (`gift_confirm_path` in `gifts/services/links.py`); het token zit in het fragment,
   komt dus nooit in serverlogs, en heeft purpose `confirm`.
2. De klik opent de bedankpagina (`gifts/views/participant.py` `signup_confirmed`,
   `templates/webshop/gifts/signup_confirmed.html`). De GET rendert alleen. `gift-link.js`
   haalt `#bevestig=` meteen uit de adresbalk (vóór telemetrie) zonder zelf te bevestigen;
   `gift-confirm-page.js` doet één POST naar `/cadeau/bevestig/` en toont "Dank je wel, je
   bent aangemeld". Middenweg tegen linkscanners die JavaScript draaien: meldt de browser
   zich als geautomatiseerd (`navigator.webdriver`), dan eerst de knop "Ja, ik meld me aan"
   en alleen een echte klik bevestigt; een verborgen tabblad wacht tot het zichtbaar is.
   Een 4xx toont "Deze link werkt niet meer" met de weg naar opnieuw aanvragen, een 5xx
   "Dat lukte niet" met opnieuw proberen. Herladen gebruikt het token uit de tab.
3. Pas na bevestigen vertrekt de cadeaumail met code. Die mail bevat geen bevestigzin en
   geen confirm-token meer.

Verzending: bevestigmail en cadeaumail delen `GiftDelivery`; de sleutel bepaalt het
mailtype (`gift:confirm...` = `gift_signup_confirm`, `gift:initial:<id>` = `gift_signup`,
`gifts/services/mail_dispatch.py` `gift_mail_type`). De guard vlak vóór de provider is het
vangnet: de bevestigmail alleen bij pending, de cadeaumail van een eigen aanmelding alleen
na bevestigen (of na een latere afmelding, dan zonder nieuwsbriefeffect); geen consentrij
betekent niets versturen. De bevestigmail gaat zonder campagneroute, dus transactioneel.
Herhaald aanmelden plant niets; herhaald bevestigen ook niet (unieke sleutel). Wie bij
aanmelden al bevestigd lezer is, of zich eerder afmeldde, krijgt meteen de cadeaumail en
blijft wat hij was (besluit van de productowner 30 sep: afmelden trekt het cadeau niet in en een aanvraag
meldt niet stil opnieuw aan). Het antwoord
op het formulier is "Kijk in je mail en bevestig je aanmelding. Daarna sturen we je
cadeaubroodje."

Na "opnieuw sturen" staat een neutrale tekst ("Is dit adres bij ons bekend, dan sturen we
de mail opnieuw."), niet de aanmeldtekst. "Opnieuw sturen" (`request_gift_resend`) volgt de status: een eigen aanmelding die nog
pending is krijgt de bevestigmail opnieuw (`gift:confirm-resend:<id>:<request>`), anders de
cadeaumail (`gift:resend:...`). De cadeaumail zegt niets meer over bevestigen of afmelden en
de bestellink draagt alleen het checkouttoken (`gift_order_path`). De webshopteksten zeggen
"Je mail opnieuw ontvangen", omdat het ook de bevestigmail kan zijn.

Eenmalig (besluit van de productowner 30 sep 2026, hij neemt het risico): de pending aanvragen van vóór
de ombouw gaan op de lijst zonder klik, met bron `handmatig_bakker` en tekstversie
`handmatig-2026-09-30`, historie en audit, zonder mail. Command:
`python manage.py confirm_legacy_newsletter_pending --tenant-slug korenschoof --requested-before
<moment van de deploy>` toont eerst gemaskeerd adres plus aanvraagmoment; pas `--apply`
schrijft. Selectie (`gifts/services/signup_legacy.py`): alleen wie de oude cadeaumail echt
kreeg (verzonden `gift:initial`), daarbinnen status pending met bron `gift_signup` van vóór
het moment. Wie een bevestigmail kreeg (nieuwe route, of een oude aanmelder via "opnieuw
sturen") valt er altijd buiten, ook bij een te laat gekozen moment: die bevestigt zelf en
krijgt dan zijn code. Afgemelde adressen blijven afgemeld.

Klikt iemand die zich intussen afmeldde toch op de bevestiglink, dan antwoordt de server 409
en zegt de bedankpagina "Je had je eerder afgemeld" (geen stille herinschrijving). Het token
bewijst de mailbox, dus die status mag de houder zien.

Overgang: een oude aanmelder die de cadeaumail al kreeg, nog pending is en via "opnieuw
sturen" een bevestigmail krijgt, ontvangt na die klik de cadeaumail nog een keer
(`gift:resend:<id>:bevestigd`). Een klik op de oude bestelknop zelf stuurt niets dubbel.
De cadeaumails van vóór de ombouw bevatten `#bevestig=` in de bestellink; die
blijven werken tot de codes verlopen (`gift-link.js`). De nog oudere GET-route
`/cadeau/bevestigen/<token>/` geeft de bevestiging zelf door in de redirect. De tekst van de bevestigmail noemt de bakker bij naam;
dat is bewust, want de campagne bestaat alleen bij Korenschoof.

### Limiet telt alleen bevestigde aanmeldingen (BakteamROOD okt 2026, B9)

Een onbevestigde aanmelding verbruikte de `issuance_limit` en bleef 90 dagen staan,
dus verzonnen adressen konden de campagne vol zetten voor echte aanmelders. Nu heeft
elk recht `confirmed_at` (migratie `gifts/0008`, additief; bestaande rechten krijgen
`issued_at`, behalve eigen aanmeldingen waarvan de nieuwsbrief nog op bevestiging
wacht) en telt `confirmed_grant_count` alleen bevestigde rechten. Bevestigd is: de
bevestigklik, een bestaande lezer (cadeaumail meteen) of een doorgegeven cadeau
(share-token bewijst de gever). Bij de klik valt het besluit onder de campagne-lock
(zelfde lock-volgorde als aanmelden): is de limiet dan vol, dan geen recht, geen
nieuwsbriefbevestiging en geen cadeaumail; het endpoint geeft 410 en de pagina toont
"De cadeaubroodjes zijn op" met een uitnodiging om contact op te nemen (`data-state="full"`). De admin-kolom "Uitgegeven" telt net als de limiet alleen bevestigde rechten. Onbevestigde aanmeldingen ruimt
`run_cron cleanup_unconfirmed_gift_grants` (dagelijks 03:10, `scripts/crontab`) na 24 uur
op via `gifts/services/unconfirmed_cleanup.py`: alleen eigen aanmeldingen zonder
`confirmed_at`, bestelling of doorgegeven cadeau; hun bevestigmail-registraties gaan mee.
De 90-dagen-constraint en bevestigde rechten blijven ongemoeid.

## Toestemming en persoonlijke toegang

Een nieuwsbriefaanvraag begint als **pending**, met bron, tekstversie, adres en
aanvraagmoment. Alleen een bewuste formulieractie met geldige, gecontroleerde
mailboxcontext bevestigt die aanvraag en legt het bevestigingsmoment vast.
Een GET, mailopening, scanner of handmatig ingevuld adres bevestigt niets.

Een cadeauontvanger krijgt het cadeau **zonder nieuwsbriefinschrijving**. De aparte
nieuwsbriefkeuze is optioneel en staat uit. Bewust kiezen vanuit gecontroleerde
mailboxcontext vraagt geen extra bevestigingsmail. Codebezit alleen bewijst geen
mailboxbezit en activeert geen consent. Bestaande klantvlaggen of oude mailinglijsten
worden niet omgezet in bewezen toestemming; een losse aanvraag heft een bestaande
afmelding of suppression niet op.

Afmelden werkt zonder account of eerdere bestelling. Lokale en providerafmelding
moeten dezelfde doelgroepuitkomst hebben, ook vóór een queue-retry. Dit schakelt
noodzakelijke bestelberichten of voorkeuren voor andere orders niet stil uit.

Een cadeaucode geeft uitsluitend het prijsrecht. Persoonlijke deelname, doorgeven
en herstel van een order vragen hun eigen geldige toegangscontext. Een code, publiek
ordernummer of ingevuld adres onthult nooit ontvangergegevens, orderdetails of een
bestaande betaallink. Preview aan de gever onthult geen geheim van de ontvanger.

## Bestellen en precies twee normale mails

Het cadeau wordt een echte productbestelling met afhaaldatum en locatie. Voorraad,
capaciteit, cutoff en productbeschikbaarheid blijven gelden. Bij twee dezelfde
broodjes blijft één eenheid betaald; aantallen, btw en productie blijven correct.
Bij EUR 0 is er geen betaalkeuze, providerconfiguratie of Payment-record nodig.
Betaalde extra's volgen de gewone betaalregels, inclusief toegestaan op rekening.

Het recht wordt maximaal aan één order gekoppeld. Toepassen van de code verbruikt
niets; definitief bestellen controleert opnieuw en legt recht, prijs en order samen
vast. Een verloren response herstelt voor de bevoegde gebruiker dezelfde order.
Annulering of mislukte betaling geeft de code niet automatisch vrij. Herbestellen
gebruikt actuele gewone prijzen; herhalen, wijzigen en splitsen dupliceren geen cadeau.

| Moment in de normale levensloop | Bericht |
|---|---|
| Zelf aanmelden | Eén bevestigmail 'Bevestig je aanmelding' zonder code; na de klik één cadeaumail met foto, code en concrete uiterste besteldatum. |
| Een cadeau ontvangen | Eén ontvangersmail met foto, code en concrete uiterste besteldatum. |
| Cadeau bestellen | Eén bestaande bestelbevestiging met ordernummer, broodje, afhaalmoment en locatie, zonder doorgeefblok. |
| Twee dagen na het ophalen | Eén doorgeefmail 'Een klein gebaar kan verder rijzen' met 'Geef een broodje door', alleen als doorgeven nog kan (zie 'Doorgeven als aparte mail'). |

De betaalroute kiest de gewone bevestiging of de bestaande bevestiging op rekening,
nooit beide. Sinds sep 2026 bevatten cadeaumail en bestelbevestiging geen doorgeefblok
meer; doorgeven heeft een eigen mail na het ophalen. Renderen maakt geen recht aan.

Voor deze order vervallen routine-bakherinnering en reviewuitnodiging (de klaar-mail
gaat sinds het besluit van 26 sep 2026 wél, zie "Besluit klaar-mail"),
ook in directe services, herverzending en bestaande queue-items; in plaats daarvan komt
de doorgeefmail. Eén bron: `gifts/services/mail_policy.py` (zie 'Mailbeleid voor
cadeauorders', specs 33-36). Geen accountwelkom, losse codemail, extra
doorgeefherinnering of vaste-bestellingaanbieding toevoegen. Andere orders behouden
hun gedrag. De mails zijn het normale procescontract, geen absolute garantie
op precies één aflevering door een externe mailprovider.

**Benoemde uitzonderingen:** noodzakelijke wijzigings-, annulerings- en
betaalprobleemberichten, een uitdrukkelijk gevraagde factuur, zelf gevraagde resend
en latere nieuwsbrieven. Een EUR 0-factuur toont niets te betalen, zonder fictieve
betaling, betaallink of aanmaning. De factuurkeuze staat niet standaard aan.

## Technische uitwerking en nog open voorstellen

Dit zijn bouwafspraken en ontwerprichtingen, geen beschrijving van bestaande cadeaucode:

- Smalle nieuwe `gifts/`-app voor campagne, deelname, rechten en orderbinding;
  afzonderlijke consenthistorie bij `customers`. Tenant-scoping, databaseconstraints
  en gerichte locks borgen uniciteit en plafond ook bij gelijktijdige verzoeken.
- Eén DRF Serializer-pad voor publieke formulier- en JSON-input, ook zonder JS.
  Services bewaken dezelfde meerveldregels; views blijven dun. Eigen scoped tokens,
  maximale tokenleeftijd, onvoorspelbare codes, digest en waar nodig versleutelde opslag.
- Gedeelde serverberekening voor quote en checkout; één gratis en één betaalde
  orderregel bij twee gelijke broodjes. Querybudget als ontwerpdoel: maximaal vier
  extra queries voor cadeaucontrole en twee voor mailcontext, ongeacht ketendiepte.
- Mail enqueue na databasecommit, stabiele doelgebonden sleutels en uitsluitend
  identifiers in queuecontext. Codes en tokens ontbreken in logs en telemetrie;
  persoonlijke routes zijn niet cachebaar en beperken referrers.
- Website blijft een afzonderlijke repo. Een beperkte private proxy gebruikt vaste
  upstream, webshophost en tenantbinding per omgeving, expliciete anonieme CSRF,
  exacte origin en vertrouwde client-IP-keten. Browserinput autoriseert deze nooit.
- UI volgt het klikvoorbeeld en de bestaande webshop/mailstijl. Exacte plaatsing in
  de productiecheckout krijgt vóór die bouwstap een afzonderlijk akkoord.
- **Besloten op 2026-09-25:** bestaande nieuwsbrieflezers mogen eenmaal deelnemen.
  Geldige afhaalcadeauorders zijn vrijgesteld van de minimumaankoop, ook met betaalde
  extra's. Normale orders behouden hun grenzen. De productowner heeft beide keuzes bevestigd.

## Activeringsvoorwaarden

Nieuwe uitgifte en campagneverzending blijven uit totdat alle voorwaarden aantoonbaar
zijn ingevuld. Deze documentatie vult geen ontbrekende configuratie of toestemming in.

| Voorwaarde | Stand na COMMIT_01 | Bewijs vóór activering |
|---|---|---|
| Product en looptijd | Vast brood en 90 dagen besloten; product-ID en campagnevenster open. | Tenantcorrect catalogusproduct, zichtbare voorwaarden en vaste expiry per recht. |
| Plafond en capaciteit | Geen aantal of budget afgesproken. | Bewust ingesteld plafond; beschikbaarheid en laatste-plek-race getest. |
| Eerste vriendmail en doorgeefblok | Grondslag, mailclassificatie, providerafspraken en bewaartermijnen niet vrijgegeven. | Inhoudelijk getoetste route en preview; ontbrekende toestemming laat alleen het wervende orderblok weg. Geen juridische conclusie uit deze spec afleiden. |
| Nieuwsbriefroute | Vault noemt Korenschoof-stream `bakkerij-berichten`; actuele providerconfiguratie niet gecontroleerd. | Juiste tenant/server/stream, werkende afmelding en consumer die uitsluitend bewezen lezers selecteert. Geen oude lijstimport of stil herstel van suppressions. |
| Private verbinding en privacy | Omgevingsconfiguratie en runtimebewijs ontbreken. | Begrensde routes, CSRF/origin/Host/IP-isolatie, no-JS-pad en code-/tokenredactie in beide gateways en browsercapture. Test bereikt nooit productie als fallback. |
| Functioneel en visueel bewijs | Nog geen cadeau-applicatietests, renders of feature-server-E2E. | Onderstaande matrix, PostgreSQL-races, volledige maillevensloop, telefoon/desktoprenders en gebruikerscontrole. |
| Release en herstel | Geen activeringsopdracht of release uitgevoerd. | Draaiboek met GO/NO-GO, expliciete uitvoeropdracht en rollback die bestaande rechten/orders respecteert. |

De directe vriendmail is de gewenste route. Een alternatief waarbij de gever zelf
een link deelt is geen genomen besluit. Juridische/providercontrole blijft open;
nieuwsbrieftoestemming alleen geeft geen vrijgave voor de eerste mail aan een derde.

## Toetsmatrix en eigenaar per vervolgspec

Elke rij wijst de verantwoordelijke bouw-/bewijsstap aan. **Vanaf 10 staan de controles
nog open.** Bestandsnamen en testcommando's staan in de gekoppelde specs;
na uitvoering worden echte paden en resultaten in deze feature-doc en het plan bijgewerkt.

| Eigenaar | Te bewijzen afspraak |
|---|---|
| 02 | Campagne standaard uit; verplicht product/plafond, twee tenants, additieve migratie. |
| 03 | Eén deelname/doorgave/order; vaste product- en expirygegevens blijven bij pauze/productwissel. |
| 04 | Tenantgescheiden consenthistorie; geen conversie van oude klantvlaggen. |
| 05 | Pending/GET is geen opt-in; bewuste bevestiging, suppression en afmelden zonder cadeauverlies. |
| 06 | Tenant/scope/expiry; code is geen persoonlijke toegang; vlak vóór/op/na verval. |
| 07 | Laatste plafondplek onder PostgreSQL-race; heraanvraag, rollback en resend zonder verlenging. |
| 08 | Herhaald aanmelden/bevestigen is idempotent; geen accountmail of impliciete herinschrijving. |
| 09 | Eén doorgave onder race; gever behoudt broodje, ontvanger kan verder geven; configguard. |
| 10 | HTML/tekst, branding, escaping, dezelfde code/einddatum en desktop/telefoonrender. |
| 11 | Enqueue na commit; rollback/retry creëert geen tweede recht of automatisch bericht. |
| 12 | Anonieme CSRF, juiste tenant/Host/Origin en betrouwbare afzonderlijke IP-limieten. |
| 13 | JSON en no-JS gebruiken één serializer; fallback bouwt CSRF op zonder bestaande cookies. |
| 14 | GET muteert niets; gecontroleerde POST, veilige preview/redirects en mobiel/toetsenbord. |
| 15 | Direct en queued dezelfde juiste broadcast-route; noodzakelijke ordermail intact. |
| 16 | Lokale/providerafmelding gelijk; onbekende tenant/stream weigeren; retry idempotent. |
| 17 | Afmelden zonder Customer/order/login; scanner doet niets, cadeau blijft. |
| 18 | Alleen bewezen, niet afgemelde lezers eenmaal naar de juiste broadcastconsumer. |
| 19 | Prijsrefactor behoudt btw, korting, opties, teksttoeslag, afronding en querybudget. |
| 20 | Regelwriter behoudt aantallen, prijs-/btwsnapshots, relaties en querybudget. |
| 21 | Betaalvalidatierefactor behoudt permissies, providerchecks en gewone foutpaden. |
| 22 | Eén basisbrood gratis, extra's betaald; expiry opnieuw toetsen; maximaal vier extra queries. |
| 23 | Recht/orderbinding atomisch onder PostgreSQL-race, correcte aantallen en volledige rollback. |
| 24 | Geldig EUR 0 zonder provider of Payment; betaald saldo behoudt normale checks. |
| 25 | Bevoegd herstel van dezelfde order; geen gegevenslek, recurring of tweede cadeau na annulering. |
| 26 | Gratis/betaald identiek brood wordt één unieke mandregel, aantal 2 tegen gewone prijs. |
| 27 | Edit/split/HTTP/directe service dupliceren of bevrijden geen recht; gewone orders intact. |
| 28 | Checkoutrefactor behoudt drawer/bedragen/CTA en laat het bestaande grote bestand krimpen. |
| 29 | Codeveld, fout/verwijderen, EUR 0-knop, toegankelijkheid en gelijke desktop/stickybedragen. |
| 30 | Oude quote verliest bij mandwijziging; dubbelklik/netwerkfout veilig, Safari 14 en cartbehoud. |
| 31 | Eén read-only mailcontext, actueel doorgave-/consentbeleid, maximaal twee extra queries. |
| 32 | Gewone bevestiging met voorwaardelijk blok; dezelfde mailguard/key, render/retry/resend. |
| 33 | Dezelfde afspraken voor bevestiging op rekening, inclusief betaalde extra's. |
| 34 | Directe bak/review/klaar-services respecteren cadeaupolicy; noodzakelijke uitzonderingen blijven. |
| 35 | Routine-selectie/enqueue slaat cadeauorder over; andere orders van dezelfde klant blijven. |
| 36 | Ook eerder queued routines worden bij render/retry onderdrukt. |
| 37 | Productie/pakbon/afhalen tellen echte aantallen; EUR 0-factuur zonder betaling/aanmaning. |
| 38 | Tenantveilig beheer weigert onvolledige activering; pauze behoudt verzilvering. |
| 39 | Canary-code/token ontbreekt in serverevents/accesslogs, ook encoded/query/referrer. |
| 40 | Browsercapture bewijst geen geheim in analytics, autocapture, errors en breadcrumbs. |
| 41 | Backendgateway lokaal gevalideerd; vaste tenant, twee client-IP's, geen live fallback. |
| 42 | Eigen websiteworktree en private verbinding tussen beide gateways lokaal bewezen. |
| 43 | Alleen toegestane routes, CSRF/no-JS zonder cookies, veilige storing en redactie. |
| 44 | Homepage tegen anker op 320/375/390/1365 px; focus, 44px-acties, geen horizontale scroll. |
| 45 | Succes/fout/time-out/pauze, invoerbehoud, laadstatus en no-JS/Safari 14. |
| 46 | Volledige keten, eigen 90 dagen, consent, pauze/rollback en PostgreSQL-races. |
| 47 | Beide betaalroutes tot afgehaald: twee normale mails; uitzonderingen afzonderlijk bewijzen. |
| 48 | GO/NO-GO en herstel met echte feature-E2E/renderbewijzen; open voorwaarde betekent niet live. |
| 49 | Docs/tracker/geheugen tegen echte hashes en resultaten per repo; geen fictieve afronding. |

## Bestaande aansluitpunten en verificatie van COMMIT_01

Op baseline `d449d006f797f2f4ad3b681dd3660170c7bffb91` nagelezen:

- [Customer](../../customers/models.py): `monthly_update_enabled` staat standaard
  aan; e-mail is hoofdletterongevoelig uniek per tenant. Geen campagneconsentbewijs.
- [Webshopcheckout](../../orders/services/webshop_checkout.py):
  `resolve_and_validate_checkout()` controleert betaalconfig vóór de latere
  `settle_zero_amount_order()`-tak. Cadeauafhandeling moet hier nog worden aangesloten.
- [Orderstatus](../../orders/services/order_status.py) en
  [enqueue](../../orders/services/_order_confirmation_email.py): de bestaande guard
  kiest gewone of op-rekeningbevestiging; enqueue volgt na commit.
- [Queue-renderers](../../notifications/email_queue/_renderers.py): afzonderlijke
  `render_order_confirmation()` en `render_order_confirmation_on_account()` lezen de
  actuele order en controleren tenantbinding. De gedeelde cadeaucontext bestaat nog niet.

COMMIT_01 verifieert documentclaims, lokale links, volledige matrix en pre-commit;
er wijzigt geen applicatiegedrag, dus geen nieuwe regressietest, migratie of UI-render.
Dit is geen bewijs voor de bovenstaande toekomstige controles. Latere tests gebruiken
`MadeFlowTestCase`/`TwoTenantTestCase`, `FrozenTimeMixin`, geïsoleerde databases en
mailcapture; gelijktijdigheid vereist PostgreSQL. Feature-server-E2E en smaakcontrole
blijven vóór merge vereist. Echte verzending, deployment en migraties buiten de lokale
testomgeving vereisen hun eigen expliciete opdracht.

## Gebouwd in COMMIT_02

- `gifts/models/campaign.py::GiftCampaign`: tenant, slug, naam, beschermd product,
  actief (default uit), verplicht positief uitgifteplafond, 90 dagen codegeldigheid
  en verplichte start/einddatum. Een code kan later langer geldig blijven dan het
  campagnevenster; dit venster begrenst nieuwe uitgifte, niet bestaande rechten.
- Modelvalidatie op gewone saves weigert producten van een andere tenant;
  databaseconstraints bewaken plafond, termijn, tijdsvolgorde en unieke tenant/slug.
  Uitgifte en beheer moeten dezelfde tenantbinding later opnieuw controleren.
- `gifts/migrations/0001_campaign.py` is uitsluitend een nieuwe tabel met constraints;
  geen bestaande klanten/configuratie geconverteerd. App geregistreerd in settings;
  tenantmodelregistratie bijgewerkt naar 92, zonder de querybewaker te verruimen.
- `gifts/tests_campaign.py`: acht tests voor defaults, ontbrekende/foute configuratie,
  tenantgrenzen, databaseconstraints en pauzeren. Lokale SQLite-schema-upgrade en
  installatie op een lege testdatabase gecontroleerd; PostgreSQL-races volgen bij uitgifte.

## Gebouwd in COMMIT_03

- `gifts/models/grant.py::GiftGrant` combineert deelname en cadeaurecht. Mailadres
  wordt gestript/verkleind; een functionele unieke campagne/adresconstraint vangt
  ook ORM-bulkupdates met andere hoofdletters. Hetzelfde adres mag bij een andere
  campagne/tenant onafhankelijk meedoen.
- Eén nullable `referred_by`-relatie staat maximaal één uitgaande doorgave toe;
  een nullable orderrelatie koppelt hoogstens één recht aan één bestelling. Beide
  relaties zijn beschermd tegen verwijdering. Bron en ouderrelatie moeten kloppen.
- Product en tijdstippen staan op het uitgegeven recht zelf; expiry is exact 90 dagen
  na uitgifte. Campagnewijzigingen volgen niet automatisch. Gewone saves weigeren
  identiteits-/termijnwijzigingen of het vrijmaken van een bestaande orderbinding.
  Directe bulkupdates zijn geen beheeringang; komende services blijven fail-closed.
- `gifts/migrations/0002_grants.py` is additief; de tenantregistratie telt nu 93 modellen.
  `gifts/tests_grant_constraints.py` toetst uniciteit, doorgave, orderbinding, foutieve
  tenant/relaties, snapshots en expiry. Nog geen uitgifteservice of echte codes;
  geïndexeerde digestlookup volgt met veilige codeopslag in COMMIT_06.

## Gebouwd in COMMIT_04

- `customers/models.py::NewsletterConsent` bewaart een genormaliseerde mailbox per
  tenant, optionele klantrelatie, pending/confirmed/unsubscribed-status, bron,
  tekstversie en aanvraag-/bevestigings-/afmeldtijd. Default is pending; confirmed
  vereist bevestigingstijd, bron en tekstversie. Mailbox/tenant kunnen niet wijzigen.
- `NewsletterConsentEvent` bewaart afzonderlijke historische status/bron/tekstversie
  en tijd. Gewone saves kunnen een bestaand event niet overschrijven. De volgende
  commit laat de service status en event samen schrijven; dit model alleen bewijst
  nog geen gecontroleerde mailboxactie.
- `customers/migrations/0017_newsletter_consent.py` voegt uitsluitend tabellen en
  constraints toe; geen conversie van bestaande klantvoorkeuren. De tenantregistratie
  telt 95 modellen. `customers/tests_newsletter_consent_model.py` controleert defaults,
  tenantgrenzen, uniciteit, bewijsvelden en historiebehoud, ook zonder Customer.

## Gebouwd in COMMIT_05

- `customers/services/newsletter_consent.py` centraliseert pending, bevestigen en
  afmelden. Status, eventhistorie en identifier-only activitylog zijn atomisch;
  herhaling maakt geen nieuw event. Een aanvraag heractiveert geen afmelding;
  herinschrijving vereist geldig bewijs én expliciet opnieuw kiezen.
- `MailboxContext` draagt een ondertekende interne verklaring met tenant, mailbox,
  actiescope en eigen salt; maximale leeftijd 60 seconden. De service controleert
  de echte handtekening. Afmeldbewijs geeft geen bevestigingsbevoegdheid. Deze
  module heeft geen issuer die een willekeurig adres tot bewijs promoveert.
- COMMIT_06 gaat context uitsluitend na echte gift-tokenverificatie uitgeven;
  latere afmeld-/provideradapters moeten hun eigen ingang eerst controleren.
  Dit is nog geen aangesloten of bewezen complete mailflow. GET mag nooit een
  muterende consentservice aanroepen. Geen account, extra mail of cadeauwijziging.
- `customers/tests_services_newsletter_consent.py` gebruikt echt ondertekende
  fixtures en toetst manipulatie, verval, scope/tenant, idempotentie, expliciete
  herinschrijving, rollback, privacy in audit en behoud van cadeau/klantvoorkeuren.

## Gebouwd in COMMIT_06

- `gifts/services/credentials.py` bewaart één onvoorspelbare cadeaucode
  versleuteld; een tenantgebonden SHA-256-digest ondersteunt handmatige lookup.
  **Codeformaat (sep 2026):** 8 tekens uit `23456789ABCDEFGHJKMNPQRSTUVWXYZ` (geen
  0/O/1/I/L), getrokken met `secrets.choice`, opgeslagen als `XXXX-XXXX`. Weergave
  in mail via `display_code()`: `<order_prefix>-XXXX-XXXX`
  (bijv. `Korenschoof-7KQ4-M2XP`), zonder prefix `XXXX-XXXX`. Invoer is tolerant voor
  hoofd-/kleine letters, spaties, streepjes en het eigen bestelvoorvoegsel; wat
  daarna geen exact 8 alfabettekens zijn is ongeldig (fail-closed). De digest gaat
  over die 8 tekens. Botsing op de unieke `(tenant, code_digest)` trekt opnieuw,
  maximaal 5 keer, daarna `InvalidGiftCredential`. Quote (30/m) en bestellen
  (10/m) blijven gerate-limit; invoervelden accepteren maximaal 32 tekens.
  Herhaald ophalen verandert code of vervaldatum niet. Een code geeft geen
  persoonlijke toegang en vormt geen nieuwsbriefbewijs.
- Ondertekende confirm/share/checkout-tokens hebben elk hun eigen salt en scope,
  tenantbinding, maximale leeftijd en controle tegen de vaste vervaldatum.
  Ze bevatten geen mailbox of cadeaucode. Deze interne functies zijn geen routes.
- Alleen een geldig confirm-token kan intern mailboxbewijs voor de centrale
  consentservice opleveren, met het adres uit het gecontroleerde recht. Tokenlezen
  wijzigt zelf geen consent; de bewuste formulieractie volgt in latere commits.
- `gifts/migrations/0003_credentials.py` voegt code/digest en constraints toe.
  Acht credentialtests bewijzen opslag, herhaling, tenant/scope, manipulatie,
  maximumleeftijd, exact vervalmoment en de echte interne bewijsverbinding.
  Alle 44 gerichte cadeau-/consenttests slagen op lokale PostgreSQL; 93 gerichte
  SQLite-/architectuur-/tenanttests slagen. Mypy en migratiecontrole zijn groen.

## Gebouwd in COMMIT_07

- `gifts/services/issuance.py` maakt onder een campagnegebonden rijlock één recht,
  credentials en een auditregel met identifiers aan. Plafond, actief venster en
  tenantcorrect actief product worden binnen dezelfde transactie gecontroleerd.
- Dezelfde genormaliseerde mailbox houdt haar oorspronkelijke recht, ook bij een
  vol plafond, pauze of verval. Er volgt geen verlenging of tweede uitgifte.
  Deze interne service geeft geen publieke adreslookup, consent of mail.
- Twaalf servicetests bewijzen snapshots, privacy, tenant-/configgrenzen en rollback,
  inclusief directe aanroepen van de herbruikbare uitgiftebouwstenen.
  Drie echte PostgreSQL-concurrencytests bewijzen de laatste plek, hetzelfde adres
  en onafhankelijke voortgang bij een gelockte campagne van een andere tenant.
  Alle vijftien slagen; SQLite plus architectuur/tenant: 92 geslaagd, drie PostgreSQL-
  tests bewust overgeslagen. Geen bestaande query- of testbewaker uitgezet.

## Gebouwd in COMMIT_08

- `gifts/serializers/signup.py` en `gifts/services/signup.py` verbinden aanvraag,
  bewuste bevestiging en expliciete resend met de bestaande uitgifte-/consentservices.
  De publieke antwoordtekst is altijd neutraal; uitsluitend de private resultaatstructuur
  bevat grant-ID en een stabiele doelgebonden sleutel voor de latere mailqueue.
- Herhalen geeft geen extra mailintentie; resend vraagt een expliciete keuze en UUID.
  Beide behouden code en expiry. Bevestigen vereist intentie plus confirm-token;
  de leesfunctie wijzigt geen consent. HTTP-/CSRF-aansluiting volgt in 12-14.
- Bestaande lezers mogen eenmaal meedoen. Afmelding blijft behouden totdat iemand
  geverifieerd én expliciet herinschrijft. De vaste toestemmingstekst heeft een serverversie.
  Geen Customer, accountmail of echte verzending wordt aangemaakt.
- `GiftGrant.first_name` en migratie `0004_signup_name` bewaren de optionele voornaam
  uit het goedgekeurde formulier; een publieke heraanvraag overschrijft die niet.
  Tien service- en drie serializertests bewijzen ook neutraliteit, rollback, verval,
  scope en tenantgrenzen. Queue en volledige HTTP-flow zijn nog niet aangesloten.

## Gebouwd in bundel A (specs 09-14)

- `gifts/services/referral.py` controleert share-token en expliciete verzendintentie,
  lockt campagne vóór gever en gebruikt de gedeelde uitgiftewriter. Zelfgift, bestaande
  deelnemer en tweede ontvanger worden geweigerd; retry naar dezelfde ontvanger houdt
  dezelfde doorgave en mailsleutel. De gever behoudt zijn eigen cadeau.
- Elke nieuwe ontvanger kan eenmaal verder geven, met een eigen termijn van 90 dagen.
  Er ontstaat geen nieuwsbriefconsent. Migratie `0005_giver_name` bewaart de gevernaam
  als vaste mailsnapshot; de private resultaatstructuur onthult geen ontvangercode.
- `GIFT_REFERRAL_ROUTES` moet per `tenant-ID:campagne-ID` een getoetste
  `approval_reference`, provider, sender_domain, stream en classification bevatten.
  Alleen een expliciet gebonden Postmark-route met providerconfig is voorbereid.
  Ontbrekende of afwijkende configuratie blokkeert ook directe serviceaanroepen.
  Deze instelling staat standaard afwezig; een tekstverwijzing is geen juridische toets.
- Service-/serializertests bewijzen de keten, retry, afscherming en rollback; een echte
  PostgreSQL-race levert één ontvanger op. Er is geen echte mailvrijgave gegeven.

- `gifts/services/mail_content.py` rendert beide varianten vanuit bestaande rechten,
  merkgegevens en de goedgekeurde strikfoto (`static/img/gifts/`). HTML en platte tekst
  tonen dezelfde code/expiry; de preview geeft geen echte ontvangercapability uit.
  **Opmaak (sep 2026)** volgt het klikvoorbeeld (`docs/plans/…`):
  kicker ("Een warm welkom" / "Een klein gebaar voor jou"), titel, groet, foto, dan de
  code in een vakje met gestippelde accentrand (monospace, `white-space: nowrap`, op
  375 px één regel). Sinds de bestelflow uit de mail (zie onderaan) staat in het
  vakje alleen de code; de uiterste besteldag staat eronder als datum zonder tijd.
  Onderwerpen: "Een broodje als cadeautje, voor jou!" en "{gever} geeft je een broodje
  als cadeautje". Alleen tabellen en inline stijlen; tekstversie in dezelfde volgorde.
- `GiftDelivery` (`0006_delivery`) bewaart de stabiele mailintentie. De bestaande queue
  krijgt na commit alleen identifiers als context. De verzending lockt de delivery en
  controleert tenant, ontvanger, verval, actuele referralvrijgave en lokale afmelding.
  Succes krijgt een blijvende sent_at; bij fout blijft retry mogelijk. Een provider die
  accepteert vóór een procescrash kan nog steeds dupliceren; geen exactly-onceclaim.
- `gifts/http_security.py`, `gifts/views/` en `gifts/urls.py` leveren publieke configuratie,
  CSRF-bootstrap, aanmelden/resend en persoonlijke bevestig-/doorgeefpagina's. Het host-
  gebonden `GIFT_PUBLIC_CAMPAIGNS` bepaalt tenant/campagne/origins. Alleen expliciete
  `GIFT_TRUSTED_PROXY_NETWORKS` mogen `X-Gift-Client-IP` doorgeven. Ontbrekende config
  sluit de route; IP plus gehashte mailbox/grant worden begrensd.
- JSON en native formulieren gebruiken dezelfde serializers en expliciete CSRF-controle.
  GET/scanners wijzigen geen consent. Doorgeven toont eerst de complete voorbeeldmail en
  vraagt daarna expliciete verzendintentie. Referralnieuwsbriefkeuze staat uit.
  De checkoutlink bewaart het bestaande mandje en geeft alleen een checkouttoken in het
  fragment mee; de consumer in de checkout volgt in bundel D.
- Antwoorden zijn no-store; `strict-origin` verstuurt nooit pad/query als referrer.
  De browserproef vond dat `no-referrer` bij native POST `Origin: null` geeft.
  Daarom is de privacyheader gecorrigeerd, met behoud van exacte origin- en CSRF-validatie.
  Zie [browsergedrag](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Referrer-Policy).
- Bundelcontrole: 206 tests op geïsoleerde PostgreSQL16 groen, inclusief echte uitgifte-
  en doorgaveraces, queue-regressie, architectuur, tenant- en auth-entrypointchecks.
  Mypy voor gifts en migratiecheck groen. Geen echte mail, deployment of activering.
- Chromium-rendercontrole van beide mails, signup, bevestigen en doorgeven op
  320/375/390/1365 px: geen horizontale overflow, aanmeldknop 48 px. Native signup
  in een verse context met JavaScript uit slaagt. Screenshots onder `/private/tmp/`
  als `gift-{signup,signup-mail,referral-mail,confirm,share}-{breedte}.png` en
  `gift-nojs-success.png`; testfixture `/private/tmp/render_bundle_a.py`.
  Na de headercorrectie slagen alle 14 HTTP-/beveiligingstests opnieuw.
  Feature-server-E2E en smaak-akkoord blijven vereist vóór merge.
- Reviewcorrecties: een bekende afmelding blokkeert doorgave vóór uitgifte; het recht
  van de gever blijft ongebruikt. Ook de aanmeldmail gebruikt de vrijgegeven stream
  wanneer zij het doorgeefblok bevat. Bij afmelding of ontbrekende vrijgave blijft
  de gevraagde cadeaumail beschikbaar zonder dat blok. Rendering gebeurt binnen de
  delivery-lock. Na deze correcties: 118 cadeau-/queuetests groen op SQLite, vier
  PostgreSQL-races bewust overgeslagen; gerichte mypy en ruff groen.
- Pagina's staan in `templates/webshop/gifts/`, omdat zij de bestaande webshopbasis
  en haar CSS laden. De class-gate voor backoffice is daardoor niet van toepassing;
  geen guard of allowlist aangepast. Benoemde Django-URL's voor alle interne links.

## Gebouwd in bundel B (specs 15-18)

- `notifications/mail_routing.py` en `notifications/services/broadcast.py` bewaken
  dezelfde expliciete broadcastclassificatie voor directe mail en queue. Verplichte
  `NEWSLETTER_BROADCAST_ROUTES` bindt tenant aan Postmark, sender_domain, stream en
  server_id. Ontbrekende route, bewijs of HTML-/tekstafmeldlink stopt verzending.
  Een gewone noodzakelijke transactiemail houdt haar bestaande route.
- Iedere broadcast krijgt ontvanger-/tenantmetadata en List-Unsubscribe. Queue-
  pacing, retry en dead-letterherstel bewaren de classificatie en consent-ID in
  context_ids; afmelding wordt opnieuw gecontroleerd vóór verzending.
- De eerste uitnodiging en het optionele rijzen-blok hebben afzonderlijke vrijgave:
  `GIFT_REFERRAL_ROUTES` en `GIFT_SHARE_BLOCK_ROUTES`. Beide moeten op dezelfde
  expliciete providerroute passen voordat één mail ze combineert. Broadcast-routes
  vereisen ook server_id. Geen grondslag of echte configuratie vastgesteld.
- `BroadcastDelivery`, migratie `notifications.0009_broadcast_delivery`, bewaart het
  echte providerbericht-ID met tenant, ontvanger, server en stream. De bestaande
  geauthenticeerde Postmark-webhook accepteert alleen passende afmeldingen.
  Gebeurtenistijd wordt duurzaam verwerkt; een oude retry kan een latere expliciete
  herinschrijving niet terugdraaien. Providerreactivering is nooit opt-inbewijs.
- `customers/services/newsletter_links.py` maakt beperkte afmeldlinks zonder account
  of Customer; voor een cadeau-uitnodiging is een eigen gift-afmeldscope beschikbaar
  zonder vooraf nieuwsbriefconsent aan te maken. `/account/mail/afmelden/nieuwsbrief/`
  heeft read-only GET en een expliciete POST met CSRF en serializer, op de echte
  shoprouter. Bestaande klantafmeldlinks en providerafmelding gebruiken dezelfde
  centrale statusmachine; overige klantvoorkeuren en het cadeau blijven intact.
- `newsletter_audience()` selecteert alleen expliciet bevestigde lezers.
  `send_newsletter_to_reader()` is de geteste adapter voor een afzonderlijk
  geautoriseerde nieuwsbriefverzending en controleert de status opnieuw.
  **De bestaande consumer is nog extern:** `een extern klantmailscript`
  gebruikt `--to` en stuurt rechtstreeks naar Postmark. Dat script is niet gewijzigd
  of aangesloten; vóór activering moet het deze doelgroep/adapter gebruiken. Geen
  werkende productieaansluiting, lijstimport of algemene nieuwsbriefeditor geclaimd.
- Providergevallen zonder MessageID/tenantmetadata blijven gesloten en loggen alleen
  de ontbrekende binding. Hun verwerking moet vóór activering operationeel worden
  vastgesteld; nooit op alleen een mailbox de tenant raden. De vorm is gecontroleerd
  tegen de geïnstalleerde Anymail-adapter en de [Postmark-webhookdocumentatie](https://postmarkapp.com/developer/webhooks/subscription-change-webhook).
- Verificatie: 1.369 tests op geïsoleerde PostgreSQL groen (gifts, customers,
  notifications, bestaande voorkeurservices, architectuur, tenant en auth). Na de
  gescheiden blokvrijgave en eventvolgordecorrectie: 28 gerichte tests groen, één
  PostgreSQL-race bewust overgeslagen op SQLite. Alle mail was lokale testcapture.
  Twaalf Chromium-renders (mails/afmeldpagina op320/375/390/1365 px) hebben geen
  horizontale overflow; toetsenbordfocus zichtbaar. Artefacten `/private/tmp/b-*`.
  Feature-server-E2E is op 26 sep 2026 gedaan en de feature is live in v2.92.0 (zie
  "Live"). De externe nieuwsbriefconsumer (het losse klantmailscript, laatst gewijzigd
  3 sep 2026) gebruikt `newsletter_audience()` nog niet; die aansluiting staat open.

## Gebouwd in bundel C1 (specs 19-21)

Alleen verplaatsing, geen gedragswijziging. De cadeauquote uit spec 22 kan nu dezelfde bedragen rekenen als de orderregelschrijver, zonder een tweede prijsberekening.

- `orders/services/order_line_pricing.py`: prijsresolutie, opties, teksttoeslag en btw-afronding. `_price_product_line()` levert één `LinePricing` die een quote en een orderregel allebei gebruiken.
- `orders/services/order_line_writer.py`: `_create_order_line()` en `_create_order_lines()` schrijven exact die `LinePricing` weg. `order_create` re-exporteert de oude helpers voor bestaande callers.
- `orders/services/checkout_payment_validation.py`: `validate_checkout_payment()` doet dezelfde fail-closed betaalchecks als voorheen inline in `resolve_and_validate_checkout`, op een al opgeloste prijscategorie en locatie.

Bewijs: 16 karakteriseringstests (`orders.tests_services_order_line_pricing`, `_order_line_writer`, `_checkout_payment_validation`) met vaste bedragen voor B2C, B2B, opties, teksttoeslag en klantkorting. Brede lokale run shop, orders, recurring_orders plus architectuur en tenant: 5349 tests groen. Twee tests in `shop.tests_location_period_lists` hebben in een worktree zonder `.env` `ALLOWED_HOSTS` nodig; los van deze branch.

## Gebouwd in bundel C2 (specs 22-27)

**Productkeuze van de productowner (2026-09-25):** het cadeau is een eigen product "Broodje als
cadeautje" (foto `static/img/gifts/broodje-gouden-strik.webp`), als `GiftCampaign.product`
met `hide_from_webshop=True`. Zonder geldige code weigert de checkout dat product al in
beide lagen (serializer `_validate_no_kassa_only_products`, service `_block_kassa_only`);
ook een handmatig product-ID in de payload. Met een geldige code zet de server er exact
één stuk voor EUR 0 bij; het cadeauproduct zelf als mandregel (tweede stuk) wordt ook mét
code geweigerd. Extra's zijn andere producten en blijven betaald. Plafond: bij activering
een hoog getal, geen modelwijziging.

- **Quote (22).** `gifts/services/quote.py`: `resolve_gift_grant()` (code of checkouttoken,
  tenant, verval, ongebruikt, actief product; maximaal twee queries), `build_gift_quote()`
  met `price_gift_unit()` voor de gratis eenheid en `_price_product_line()` plus
  `compute_totals()` voor de rest, dus dezelfde rekenweg als de order. Alleen afhalen en
  consumentenprijzen (`display_incl_vat`); B2B, bezorgen en boekingen worden geweigerd.
  Uitkomst zonder persoonsgegevens, met mandjevingerafdruk. `POST /cadeau/prijs/`
  (`gifts/views/quote.py`, serializer `GiftQuoteSerializer`) is readonly, no-store,
  hostgebonden en rate-limited. Een oude quote is geen prijsrecht.
- **Atomisch verzilveren (23).** `GiftGrant.order_line` (migratie `0007_order_line`) wijst
  de ene gratis productregel aan. `create_order(gift=...)` telt de cadeau-eenheid mee voor
  beschikbaarheid, cutoff en capaciteit; binnen de ordertransactie lockt
  `redeem_gift_into_order()` het recht, toetst opnieuw, schrijft de regel via
  `create_gift_order_line()` en bindt recht, regel en order vóór finalisatie en mail
  (`log_activity` `gift_redeemed`, alleen ID's). Alleen dan vervalt het minimumbedrag.
  Een fout daarna rolt alles terug; de binding is onveranderlijk.
- **EUR 0 vóór betaalcontrole (24).** `OrderCreateSerializer` accepteert `gift_code` of
  `gift_token`; met cadeau mogen `lines` en `payment_method` leeg zijn.
  `gifts/services/checkout.py::prepare_webshop_gift()` rekent eerst, en controleert
  betaalwijze en provider alleen bij een positief saldo (gewone regels, ook op rekening).
  Bij EUR 0: `payment_method` leeg, geen Payment-record, `settle_zero_amount_order()`
  binnen dezelfde transactie. Wijkt het ordertotaal af van nul/positief uit de voorcontrole,
  dan 409 en volledige rollback. `resolve_checkout_price_context()` deelt de prijscontext.
- **Niet gebouwd, bewust:** nieuwsbriefkeuze in de checkout. Fail-closed: er is geen
  opt-in via de order; die volgt pas met een gecontroleerde mailboxcontext (bundel D).

Bewijs: `gifts.tests_services_quote`, `gifts.tests_serializers_quote`,
`gifts.tests_quote_http`, `gifts.tests_services_checkout`,
`orders.tests_services_gift_checkout` en de PostgreSQL-race
`gifts.tests_services_redemption_concurrency`: 44 tests groen op lokale PostgreSQL16.
- **Replay en herhaling (25).** `replay_webshop_order(gift=...)` geeft een cadeauorder
  alleen terug bij dezelfde bestelsleutel én hetzelfde cadeau (`gift_replay_refusal()`);
  een andere of ontbrekende code, of een code bij een gewone order, geeft 409 zonder
  ordergegevens. Een nieuwe sleutel met een gebruikte code geeft alleen "al gebruikt".
  Een EUR 0-cadeauorder die na een verloren response nog pending staat, rondt de replay
  idempotent af (`settle_replayed_gift_order()`). Herhaalwens op een cadeauorder faalt in
  serializer, replay en `save_checkout_intent()` (opgeslagen binding telt). Annulering of
  een mislukte betaling geeft de code niet vrij; een tweede cadeauorder faalt.
- **MVP-cut (productowner, 2026-09-25):** specs 26 (herbestellen samenvoegen) en 27
  (mutatiebescherming bij wijzigen) volgen later. Minimaal vangnet nu: herbestellen slaat
  de cadeauregel over (`shop/services/reorder.py`), splitsen van een cadeauorder wordt
  geweigerd (`OrderSplitService.validate_split_allocation`).
  Bewijs: `orders.tests_services_gift_replay` (10 tests).

## Gebouwd in bundel D (specs 38-41)

MVP-cut op 2026-09-25: specs 38 (minimaal) en 41 gebouwd; 39 en 40 (log- en
browserredactie) zijn op 2026-09-26 gebouwd, zie "Tokenredactie (specs 39 en 40)".

### Campagnebeheer (spec 38, minimaal)

- `/admin/gifts/giftcampaign/` in de bestaande platform-admin (alleen superusers),
  altijd binnen `request.tenant` van de backofficehost. Zonder tenant-host ziet en
  wijzigt het beheer niets. Productkeuze is beperkt tot niet-gearchiveerde,
  gewone producten van dezelfde bakkerij. Verwijderen kan niet.
- `gifts/forms.py::GiftCampaignAdminForm` (buitendeur) en
  `gifts/services/campaign_admin.py::save_campaign` (vangnet) weigeren actief
  zetten zolang `campaign_activation_problems()` iets meldt: actief gewoon product,
  plafond, einddatum in de toekomst, een `GIFT_PUBLIC_CAMPAIGNS`-binding voor
  precies deze tenant en campagne, en een geldige `NEWSLETTER_BROADCAST_ROUTES`-route.
  Een nieuwe campagne sla je dus eerst uitgeschakeld op. Aanmaken, activeren,
  pauzeren en wijzigen loggen `gift_campaign_*` via `log_activity` met oude/nieuwe
  waarden, zonder codes.
- Pauzeren stopt alleen nieuwe uitgifte; bestaande rechten en codes blijven werken.
  Productwissel geldt alleen voor nieuwe rechten (snapshot op het recht).
- `/admin/gifts/giftgrant/` is alleen-lezen en toont nooit code of digest.
- Tests: `gifts.tests_admin` (7), `gifts.tests_forms` (4) en
  `gifts.tests_services_campaign_admin` (6), inclusief andere tenant, geen tenant,
  niet-superuser en pauze met behoud van een uitgegeven code. Standaard Django-admin
  zonder eigen template; geen aparte screenshot gemaakt.

### Private gateway (spec 41): contract voor de website

Config in `Caddyfile` (listener `:8090`) en `docker-compose.{prod,staging}.yml`
(commit "test voor deploy"); Django-kant in `gifts/config.py` en settings.

Sinds BakteamROOD okt 2026 (B2) heeft het gatewaynetwerk een vast subnet
(prod `10.241.51.0/28`, staging `10.241.52.0/28`) en weigert de publieke ingang
`:80` dat subnet: de website-stack kan alleen `:8090` gebruiken, niet `:80` met
een zelfgekozen `CF-Connecting-IP`. **Deploy (rood):** een bestaand docker-netwerk
krijgt geen nieuw subnet; het netwerk moet één keer opnieuw worden aangemaakt.
Les uit de prod-deploy van v2.119.0 (23 okt 2026): `docker network rm` faalt
zolang `bakkerij-site-web-1` er nog aan hangt (dan ligt Caddy stil tot het netwerk
weg is), en compose maakt Caddy niet opnieuw aan als zijn config niet wijzigt,
zodat Caddy het nieuwe netwerk mist. Volgorde die werkt: `docker network
disconnect -f madeflow-gifts-gateway bakkerij-site-web-1`, `docker network rm`,
deploy, dan `docker network connect --alias madeflow-gifts-gateway
madeflow-gifts-gateway bakery-platform-caddy-1` (als Caddy er niet aan hangt) en
`docker network connect madeflow-gifts-gateway bakkerij-site-web-1`.
In de `Caddyfile` is `@gift_gateway_net` de eerste handle van `:80` (`respond
403`). Lokaal bewezen met de prod-Caddy-image (22 okt 2026): verzoek uit
`10.241.51.0/28` gaf 403, van een ander netwerk niet; op prod geverifieerd 23 okt.

Prod heeft geen cloudflared: Cloudflare verbindt rechtstreeks op host-poort
`8080`, en de firewall van de hostingprovider laat daar alleen de Cloudflare-ranges door. Daarom
blijft `8080:80` publiek gebonden (een loopback-bind legt de site plat). Een
container kon via die hostpoort wel bij Caddy `:80` komen, langs de 403 heen, met
een zelfgekozen `CF-Connecting-IP`. Dat dicht een host-firewallregel: `DOCKER-USER`
dropt verkeer vanaf elke docker-bridge (`br-+`, `docker0`) met oorspronkelijke
doelpoort 8080. Vastgezet als systemd-unit `madeflow-blok-8080.service` (script
`/usr/local/sbin/madeflow-blok-8080.sh`, idempotent, na `docker.service`). Op prod
bewezen 23 okt 2026: vanuit `bakkerij-site-web-1` gaf `:8080` eerst 404 van Caddy, na de
regel een timeout; webshop en `/cadeau/` bleven 200. De VPS-unit staat niet in de
repo; bij een serververhuizing opnieuw plaatsen.

| Onderdeel | Afspraak |
|---|---|
| Netwerk | MadeFlow maakt het interne docker-netwerk `madeflow-gifts-gateway` (staging: `madeflow-staging-gifts-gateway`). De website-stack sluit daarop aan als `external: true`. Geen gepubliceerde poort, geen internetroute, geen omweg via Cloudflare. MadeFlow eerst deployen, anders bestaat het netwerk niet. |
| Upstream | `GIFTS_UPSTREAM=madeflow-gifts-gateway:8090` (prod en feature-host), `madeflow-staging-gifts-gateway:8090` (staging). Verplicht per omgeving, geen default; staging kan de prodalias niet resolven. |
| Routes | Alleen `GET /cadeau/config/`, `GET /cadeau/csrf/`, `POST /cadeau/aanmelden/` (JSON of form, antwoord JSON) en `GET/POST /cadeau/` (servergerenderde fallback). Methoden GET/HEAD/POST. Al het andere, ook `/cadeau/opnieuw/` en persoonlijke links, geeft 404. Body maximaal 16 KB (anders 413). |
| Host en tenant | De gateway zet `Host` vast op `GIFT_GATEWAY_SHOP_HOST` (bijvoorbeeld `bestellen.korenschoof.example`). `GIFT_PUBLIC_CAMPAIGNS_JSON` koppelt precies die host aan tenant, campagne en toegestane origins. Leeg = ongeldige host, Django weigert. Browserinput kiest nooit host, tenant of upstream. |
| Client-IP | De website zet `X-Gift-Client-IP` zelf, overschrijvend, uit `CF-Connecting-IP` van haar eigen Cloudflare-ingang. Zonder geldige header 404. Django vertrouwt de header alleen van het vaste subnet `gifts_internal` (prod `10.241.41.0/29`, staging `10.241.42.0/29`, door compose gezet). De publieke MadeFlow-ingang gooit de header weg. Limieten: config/csrf 60 per minuut, aanmelden 20 per minuut per IP, plus 3 per minuut per mailbox. |
| CSRF en origin | Eerst `GET /cadeau/csrf/`: antwoord `{"csrf_token": ...}` plus `Set-Cookie: csrftoken` (host-only, doorgeven aan de browser). POST stuurt de cookie en `X-CSRFToken` (JSON) of `csrfmiddlewaretoken` (form) mee, met de ongewijzigde browser-`Origin`. Die moet exact in de origins van `GIFT_PUBLIC_CAMPAIGNS_JSON` staan. De gateway laat alleen de `csrftoken`-cookie door en gooit `Authorization`, `CF-Connecting-IP` en `X-Forwarded-Host` weg. |
| Antwoorden | Alle cadeau-antwoorden zijn `no-store`, `Referrer-Policy: strict-origin`, `noindex`. 403 = campagne dicht, verkeerde host/origin, CSRF of limiet; 404 van de gateway = route of client-IP niet toegestaan. |

MadeFlow-omgeving (sops-env van prod en feature): `GIFT_GATEWAY_SHOP_HOST`,
`GIFT_PUBLIC_CAMPAIGNS_JSON`, `NEWSLETTER_BROADCAST_ROUTES_JSON`,
`GIFT_REFERRAL_ROUTES_JSON` en `GIFT_SHARE_BLOCK_ROUTES_JSON` (vorm in
`bakery_backoffice/settings/base.py`). Web, worker en mail-worker laden het hele
env_file; compose hoeft deze vier niet apart door te geven. Zonder de twee
routevariabelen staan doorgeven en het doorgeefblok dicht. Voorbeeld (één regel in de
sops-env, sleutel `"<tenant_id>:<campaign_id>"`):

```
GIFT_REFERRAL_ROUTES_JSON={"3:1": {"approval_reference": "productowner-2026-09-26", "provider": "postmark", "sender_domain": "mail.korenschoof.example", "stream": "outbound", "classification": "transactional"}}
GIFT_SHARE_BLOCK_ROUTES_JSON={"3:1": {"approval_reference": "productowner-2026-09-26", "provider": "postmark", "sender_domain": "mail.korenschoof.example", "stream": "outbound", "classification": "transactional"}}
```

`transactional` hoort bij stream `outbound`; `broadcast` vraagt een eigen stream plus
`"server_id": "123"`. Het blok moet provider, domein, stream en classificatie van de
referralroute delen, en de tenant moet op die Postmark-provider en dat
verzenddomein staan. De getallen hierboven zijn een voorbeeld, geen echte ID's.
`GIFT_TRUSTED_PROXY_NETWORKS` niet in de
sops-env zetten: compose zet hem gelijk aan het subnet. Ongeldige JSON of een breed of
publiek netwerk wordt genegeerd met een STARTUP WARNING; de route blijft dan dicht.

Let op voor de website: de fallbackpagina `/cadeau/` gebruikt de webshopbasis met
relatieve `/static/`- en brandkit-URL's. Die zitten niet in de allowlist. Link voor
bezoekers zonder JavaScript liever rechtstreeks naar `https://<webshophost>/cadeau/`
en neem die origin op in `origins`.

Bewijs: `caddy validate` (Caddy 2.11.3) en `docker compose config` voor prod en
staging groen. Runtimeproef met de echte Caddyfile, een echo-upstream en drie
docker-netwerken: 24 controles PASS (allowlist, vaste Host, peer uit het interne
subnet, gestripte headers, alleen csrftoken-cookie, geen gespoofde XFF, 404 zonder
of met ongeldig client-IP, 413 bij te grote body, publieke ingang strip
`X-Gift-Client-IP`, gatewayalias niet vindbaar buiten het gatewaynetwerk,
CSRF-token niet in het gatewaylog). `tests.test_gift_gateway_config` (6) bewaakt
drift; `gifts.tests_gateway_http` (7) bewijst via de volledige middleware twee
bezoekers met eigen limiet, binding aan de vaste tenant, foute origin/CSRF/host
en een publieke ingang die geen limietidentiteit kan kiezen. Niets op een server
gestart of gewijzigd.

### Tokenredactie (specs 39 en 40)

`/cadeau/bevestigen/`, `/cadeau/doorgeven/` en het checkoutfragment `#cadeau=` staan in de
tokenprefixen van de login- en afmeldlinks (`core/sentry_filter.py::_TOKEN_URL_PREFIXES`).

- **Serverlogs (39).** `core/log_redaction.py::TokenRedactionFilter` op de stdout-handlers
  in `deploy.py` (ook `django.request`, gunicorn-accesslog via Django-logging,
  `page_url`/`document_uri` van js-error- en CSP-rapporten en tracebackteksten). Scrubt
  tokenpaden (ook URL-gecodeerd), code-/tokenquerywaarden en cadeaucodes in het
  uitgifteformaat.
- **Sentry-server (39).** Hele event door dezelfde scrub; geheime sleutels `[redacted]`;
  geen frame-vars bij een `gifts.`-frame of een tokenpad. Een getypte code bereikt de
  server alleen als JSON-body van `/cadeau/prijs/` of de order-API; bodies gaan nooit naar
  Sentry of de logs.

- **Browser (40).** `static/js/telemetry-scrub.js` voor Sentry (webshop en backoffice) en
  PostHog: hele event, breadcrumbs, replay-events en -spans; geen replay op pagina's met
  een token (`/cadeau/...` en de andere tokenprefixen); PostHog-`/flags`-call uit. Getypte
  code in `#gift-code-input`: PostHog legt invoer niet vast, Replay maskeert hem.
- **Caddy-accesslog (39).** URI, Referer en redirect-Location (ook `#cadeau=` van de oude
  bevestiglink) via `multi_regexp`; zie `docs/features/observability.md`, Access-logs.

Bewijs met canarytoken en canarycode per mechanisme in `core.tests_gift_token_redaction`
(frame-vars, codepatroon, querywaarden, traceback en fail-closed stripping
mutatiegetoetst), `core.tests_telemetry_scrub` (snippets met de echte scrubber, pariteit
browser/server, laadvolgorde) en `tests-browser/unit/gift-privacy.spec.js` (echte bundles,
netwerkcapture). Bewust niet: een code in kleine letters in vrije tekst (vals-positief op
productslugs); geldt alleen voor wat iemand zelf in een URL of foutmelding typt.

## Gebouwd in bundel C3 (specs 28-30)

- **Ruimte in de checkout (28).** `mobileCartDrawer` staat ongewijzigd in
  `static/js/webshop/checkout-drawer.js`; de gedeelde knoptekst is een expliciet contract
  in `checkout-payment-label.js`. `checkout.js` kromp van 1131 naar 943 regels.
- **Cadeaucode in de gewone checkout (29).** `templates/webshop/checkout/_gift.html`:
  bovenaan het formulier eerst alleen de link "Heb je een cadeaucode?"; openklappen geeft
  een veld met label, Toepassen, foutmelding via `aria-describedby` en een `aria-live`
  status. Toegepast wordt het een kaart met de foto van het cadeaubrood, "1 × Broodje als
  cadeautje, Gratis", geldig-tot-datum en Verwijderen. Dezelfde partial (`part="line"`)
  zet de gratis regel in de desktopsamenvatting en de mobiele mandjelade. De quote geeft
  daarvoor ook de productfoto terug (`image`, leeg zonder foto). Met een cadeau verdwijnen
  de keuze afhalen/bezorgen (cadeau is alleen afhalen) en de vaste bestelling. Bij EUR 0:
  stap 3 heet "Bestellen", tekst "Je hoeft niets te betalen.", geen Mollie-blok, knop
  "Bestel mijn cadeaubroodje" (in de smalle mobiele onderbalk "Bestel mijn broodje").
  Stijl in `static/webshop/css/pages/_checkout-gift.css`, alleen tenant-tokens.
- **Koppeling aan de serverquote (30).** `checkout-gift-state.js` is een Alpine-store
  `gift` plus mixins op `checkout()` en `mobileCartDrawer()`, dus formulier, samenvatting
  en onderbalk tonen hetzelfde bedrag. Het script leest `#cadeau=<token>` direct bij het
  laden (vóór Sentry/PostHog) en haalt het met `history.replaceState` uit de URL. Code of
  token staan alleen in het geheugen en in `sessionStorage` van dit tabblad (zodat
  "Verder winkelen" het cadeau niet kwijtraakt); nooit in querystring, localStorage of
  console. Wissen bij Verwijderen, bij een ongeldige/gebruikte code en na een geplaatste
  order. Quote bij Toepassen en gedebounced bij wijziging van mandje, locatie of
  afhaalwijze; nooit per toets. Een late oudere respons wordt genegeerd (volgnummer).
  Zolang een quote loopt of het cadeau ongeldig is, zijn alle bestelknoppen uit. Een lege
  mand met cadeau stuurt niet meer terug naar de winkel. Bij EUR 0 gaat de order zonder
  `payment_method` met `gift_token`/`gift_code`; de server rekent alles opnieuw.
  Idempotency: zonder zeker antwoord (netwerkfout of 5xx) houdt `checkout.js` dezelfde
  bestelsleutel, zodat een nieuwe poging de bestaande order via replay teruggeeft in
  plaats van een tweede te maken; bij een zeker 4xx-antwoord een nieuwe sleutel.
- **Bewust niet:** nieuwsbriefvakje in de checkout. Er is geen serverpad voor en een
  ingetikte code of checkouttoken is geen mailboxbewijs; fail-closed.

Bewijs: `tests-browser/unit/checkout-gift.spec.js` (11 tests; race en sleutelbehoud met
mutatietest rood bewezen), `checkout-payment-choice.spec.js` (knoptekst beide
componenten), `shop.tests_gift_checkout_template` (6). Lokale render op 375 en 1365 px in
Chromium en WebKit (alleen cadeau, cadeau plus extra, ongeldig, verlopen, gebruikt) en
een lokale EUR 0-order via deeplink: order zonder betaalwijze, recht gekoppeld; na een
lokale 5xx gaf de tweede klik via replay dezelfde order en de bevestigingspagina.
Feature-server-E2E en smaakakkoord van de productowner staan nog open.

- **Wijzigblokkade (27-mini).** `gifts/services/order_policy.py`, opgeslagen binding telt.
  Klant: regels wijzigen en wijzigingsbetaling geweigerd (serializer
  `OrderLineUpdateSerializer` nette 400, service `update_order_lines_for_customer` en
  `create_modification_payment` vóór Mollie); de editpagina toont de producten vast,
  zonder "Herhaal automatisch". Afhaaldatum/-punt verzetten en annuleren blijven kunnen.
  Bakkerij (backoffice `lines/update`, kassa-afhaalbewerking): betaalde regels bewerken
  mag, de cadeauregel moet blijven met hetzelfde aantal en EUR 0, anders 400/409 met
  uitleg in plaats van een `PROTECT`-fout. `add_order_line` voegt nooit samen met de
  cadeauregel. Een cadeauorder is geen bron voor een vaste bestelling
  (`_validate_schedule_inputs`). Bewijs: `gifts.tests_services_order_policy` (15 tests,
  mutatiegetoetst). Volledige spec 27 (herprijzen bij wijzigen) blijft uitgesteld.

## Gebouwd in bundel C3 (specs 31-32, 37; MVP)

- **Cadeaucontext voor ordermails (31).** `gifts/services/order_mail_context.py`:
  `build_gift_order_mail_context(order, offer_share=...)` leest binding, doorgave en
  afmeldstatus in één query en maakt niets aan. `build_order_confirmation_context`
  roept hem aan voor beide routes (queue en directe herverzending); de cadeauregel
  krijgt het label "(cadeau)", EUR 0 toont "Betaling: Niets te betalen", geen
  account- of herhaalpromotie, onderwerp "Je cadeaubroodje is besteld". Op rekening
  (spec 33): zie 'Mailbeleid voor cadeauorders'.
- **Doorgeefblok (32), vervallen sep 2026.** Vervangen door de losse doorgeefmail
  (zie 'Doorgeven als aparte mail'); onderstaande beschrijving is historie.
  `templates/emails/_gift_forward.html` in
  `order_confirmed_pickup.html`, alleen in de eerste bevestiging uit de queue
  (`render_order_confirmation` via `add_gift_share_block`). Voorwaarden: nog niet
  doorgegeven, gever niet afgemeld, campagne actief binnen haar periode, en de
  vrijgave in `GIFT_SHARE_BLOCK_ROUTES` is **transactioneel** (stream `outbound`),
  omdat de bestelbevestiging via de gewone transactiestroom gaat. Een broadcast-
  vrijgave of ontbrekende config laat het blok weg; de orderinformatie blijft.
  Codevrije persoonlijke link `/cadeau/doorgeven/<token>/`, nooit de cadeaucode.
  Herverzending (`send_order_confirmation`) en wijzigingsmail tonen het blok niet.
  Bewijs: `gifts.tests_services_order_mail_context` (8) en
  `notifications.tests_gift_order_confirmation` (4, ook precies één
  bevestigingsevent bij EUR 0). Renders (HTML, tekst, PNG 375/1365 px zonder
  horizontale overflow) in `/private/tmp/cadeautje-mail/`.
- **Bakkerijdocumenten en EUR 0 (37).** `Order.needs_no_payment` (EUR 0 zonder
  betaalwijze) is de ene bron: `is_paid` is dan waar, pakbon en orderdetail tonen
  "Niets te betalen", de betaalwijze leest "Geen betaling nodig"
  (`payment_method_label`, ook in quickview, klantaccount en bakkersmail), en de
  publieke statuspagina toont betaald in plaats van wachten. Een gevraagde factuur
  op zo'n order is bij aanmaak voldaan (`create_invoice_for_order`), zonder
  Payment, betaallink, herinnering of boekingsbetaling; de automatische factuur
  wordt alleen gemaild. Met betaalde extra's blijft alles zoals bij een gewone
  order. De cadeauregel heet in documenten gewoon "Broodje als cadeautje" voor
  EUR 0; alleen de klantmail krijgt het label "(cadeau)". Bewijs:
  `orders.tests_gift_readside` (6, mutatiegetoetst).

## Bestelflow vanuit de mail (sep 2026, na de eerste feature-server-test)

Besluit van de productowner: geen persoonlijke cadeaupagina meer ("100 knoppen"). De mailknop
"Bestel mijn cadeaubroodje" opent de gewone bestelflow met het cadeau al in het mandje.

- **Link.** `gifts/services/links.py::gift_order_path()` maakt
  `/bestellen/start/#cadeau=<checkouttoken>`; alleen een eigen aanmelding krijgt er
  `&bevestig=<confirm-token>` bij. Een ontvanger van een doorgegeven cadeau nooit.
  `#cadeau=` staat vooraan, dus de bestaande telemetrieredactie wist alles erna.
- **Fragment.** `static/js/webshop/gift-link.js` staat synchroon bovenin elke
  webshoppagina (vóór beacon, Sentry en PostHog), leest het fragment, bewaart beide
  tokens alleen in sessionStorage van de tab en haalt het meteen uit de adresbalk.
  Het cadeau reist zo mee door locatie, moment, assortiment en checkout; gewist bij
  verwijderen, ongeldig/verlopen/gebruikt en na de order (bestaande store).
- **Bevestigen zonder linkscanner.** Nooit op een GET. Pas bij de eerste echte
  handeling van een mens in een zichtbare pagina (`pointerdown`/`touchstart`/`keydown`
  met `isTrusted`) volgt één `POST /cadeau/bevestig/` (JSON, exacte origin plus CSRF;
  een `GET` daar zet alleen de cookie). `confirm_gift_signup()` is fail-closed:
  ontvanger weigeren, eerdere afmelding blijft staan, herhaling idempotent, bron
  `gift_mail_click`, `log_activity` `gift_signup_confirmed`. Onzeker antwoord (netwerk,
  5xx, 429) houdt het token voor een volgende handeling; ander antwoord wist het.
  Limieten: 20/min per IP, 3/min per recht. Bewuste afweging: een scanner die de
  pagina echt rendert en JavaScript draait, klikt of tikt niet, en bevestigt daarom
  niet; wie de pagina opent en niets aanraakt, bevestigt ook (nog) niet.
- **Mandje.** `gift-cart.js` toetst het cadeau op bestelstart en assortiment via de
  readonly quote (alleen afhalen, consumentenprijzen). `_gift_cart_line.html` is één
  vaste regel in zijbalk, lade en checkoutsamenvatting: foto, naam, "Gratis", geen
  aantalknoppen, "Verwijderen". Vervalt het cadeau, dan verdwijnt de regel en toont
  `_gift_notice.html` één melding. De kopteller telt het cadeau mee.
- **Oude links.** `GET /cadeau/bevestigen/<token>/` muteert niets en stuurt door
  naar `gift_order_path()`; ongeldig geeft `webshop/gifts/invalid.html` (404).
  `participant.html` is weg.
- **Doorgeven.** `webshop/gifts/share.html` in webshopstijl, telefoon eerst: per stap
  één primaire knop (formulier "Bekijk de cadeaumail", voorbeeld "Verstuur naar
  {naam}", de knop is de expliciete keuze). Fix: het voorbeeld-iframe bleef leeg omdat
  de al veilige mail-HTML het `srcdoc`-attribuut afbrak; nu `force_escape`.
- **Datum.** Mail en checkout tonen dezelfde "tot en met"-dag: de laatste hele lokale
  dag vóór de vervaldatum (`last_order_day()`), zodat de belofte de hele dag klopt.

Bewijs: `gifts.tests_participant_http`, `gifts.tests_services_signup`,
`gifts.tests_services_mail_content`, `gifts.tests_quote_http`,
`shop.tests_gift_order_flow_template`, `shop.tests_gift_checkout_template` en
`tests-browser/unit/gift-link.spec.js` (trusted-event en ontvangersweigering
mutatiegetoetst). Lokale render (Chromium en WebKit, 375 en 1365 px) in
`/private/tmp/cadeau-flow-v3/`. Feature-server-E2E en smaakakkoord staan open.

## Doorgeven als aparte mail (sep 2026, na de feature-server-test)

Besluit van de productowner: het blok 'Een klein gebaar kan verder rijzen' met 'Geef een broodje
door' staat niet meer in de cadeaumail (aanmelding en ontvanger, html en tekst) en
niet meer in de bestelbevestiging van een cadeauorder. Die mails zijn daarmee korter.
`build_gift_order_mail_context(order)` levert alleen nog `gift_order`, `gift_line_id`
en `gift_product_name`; `add_gift_share_block` en `_gift_forward.html` zijn weg. De
routing van de cadeaumail zelf (stream, afmeldlink bij broadcast) is ongewijzigd.
Doorgeven vanaf de doorgeefpagina blijft zoals het was.

**Doorgeefmail.** `gifts/services/forward_mail.py`, templates
`emails/gift_forward.html` en `.txt` (zelfde opbouw als de cadeaumail: kicker "Nog
één cadeautje over", kop en onderwerp "Een klein gebaar kan verder rijzen", groet,
strikfoto, één knop "Geef een broodje door" naar `/cadeau/doorgeven/<share-token>/`,
daaronder "Doorgeven kan tot en met <laatste dag van het recht>"). Nooit de code.

- **Timing en selectie.** Cron `send_gift_forward_mails` elke dag 10:05
  (`scripts/crontab`, vlak na `send_review_requests` om 10:00), zelfde patroon:
  order op `ready_pickup`/`ready_shipping`/`completed`, `pickup_date <= vandaag - 2`
  (lokale datum), geen split parent. Daarnaast: recht nog geldig, nog niet
  doorgegeven, eigenaar niet afgemeld, campagne actief binnen haar periode en de
  vrijgave `GIFT_SHARE_BLOCK_ROUTES` (die `GIFT_REFERRAL_ROUTES` vereist) open.
  Geen ondergrens op de afhaaldatum: een gemiste cronrun haalt de volgende dag in.
- **Drie toetsen.** `forward_candidates` (laag 1, query), `schedule_forward_mail`
  (laag 2, onder de grant-lock via `forward_block_reason`) en `gift_forward_guard`
  (vlak vóór de provider, onder de delivery-lock). Geannuleerd, doorgegeven,
  afgemeld of vrijgave dicht na het plannen: er gaat niets uit (`MailPermanent`).
- **Precies één keer per recht.** Markering is een `GiftDelivery` met sleutel
  `gift:forward:<grant-id>` (bestaande unieke sleutel per tenant, dus geen nieuwe
  migratie). Na succes `sent_at`; een tweede run of een tweede transport doet niets.
  Een dichte vrijgave laat géén markering achter; gaat zij later open, dan volgt de
  mail alsnog (zolang de andere voorwaarden gelden).
- **Verzending.** Bestaande queue, mailtype `gift_forward` (`_renderers_gifts.py`),
  routing volgens de vrijgave: transactioneel via `outbound`, broadcast met eigen
  stream, List-Unsubscribe en afmeldlink in html en tekst. De initiële cadeaumail-
  renderer weigert een doorgeef-delivery. Geen `log_activity`: cron, geen
  gebruikersactie (gemarkeerd). Doorgeven zelf logt zoals voorheen `gift_shared`.
- **Cron-omgeving.** De cron ziet alleen de whitelist in `entrypoint.cron.sh`;
  `GIFT_REFERRAL_ROUTES_JSON`, `GIFT_SHARE_BLOCK_ROUTES_JSON` en
  `NEWSLETTER_BROADCAST_ROUTES_JSON` staan daar nu in (aparte commit, test vóór deploy).

Bewijs: `gifts.tests_services_forward_mail` (dag 1 niets, dag 2 één, tweede run
niets, geannuleerd/doorgegeven/afgemeld/vrijgave dicht/campagne uit/split parent/
andere tenant niets, hercontrole bij verzending, inhoud en token; referral- en
statusguard mutatiegetoetst), `gifts.tests_services_mail_content` en
`notifications.tests_gift_order_confirmation` (geen doorgeefblok meer).

## Doorgeefklacht uitzoeken (okt 2026)

Aanleiding: een klant meldde dat haar doorgegeven broodje nooit aankwam (31 okt 2026,
grant 22). Er bestond geen doorgegeven recht en de reden was nergens terug te vinden:
de pagina toont bij elke weigering dezelfde zin. Sindsdien laat elke POST op de
doorgeefpagina een spoor na in `core_activitylog` (`target_type='gift_grant'`,
`target_id` = het recht van de gever, `actor` leeg):

| Actie | Betekenis |
|---|---|
| `gift_share_preview` | De gever bekeek de voorbeeldmail (stap 1 van 2). |
| `gift_share_failed` | Versturen of invoer geweigerd; `changes.reason` zegt waarom. |
| `gift_shared` | Gelukt (bestond al); `changes.recipient_grant_id` is het nieuwe recht. |

Redencodes (`SHARE_FAILURE_REASONS` in `gifts/services/referral.py`, plus
`ISSUANCE_REASONS` in `gifts/services/issuance.py`):

| Code | Betekenis |
|---|---|
| `invoer_ongeldig` | Formulier niet compleet; `changes.velden` noemt de velden (`send_requested` = op versturen gedrukt zonder de voorbeeldstap). |
| `niet_bevestigd` | Geen expliciete verstuurkeuze (directe aanroep). |
| `naam_ongeldig` | Naam leeg of langer dan 80 tekens. |
| `adres_ongeldig` | E-mailadres ongeldig. |
| `ontvanger_heeft_cadeau` | Het adres heeft al een recht in deze campagne (ook het eigen adres). |
| `ontvanger_afgemeld` | Het adres heeft zich afgemeld voor berichten. |
| `al_doorgegeven_ander_adres` | Deze gever gaf al door, aan een ander adres. |
| `geen_vrijgave` | De doorgeefvrijgave (`GIFT_REFERRAL_ROUTES`) is dicht of klopt niet. |
| `campagne_dicht` | Campagne inactief, buiten haar periode, product weg of vol. |
| `onbekend` | Vangnet: een code buiten de vaste lijst. |

Het adres van de ontvanger staat nooit leesbaar in het log, wel als
`changes.ontvanger`: `salted_hmac("gift-share-recipient-v1", adres, algorithm="sha256")`
(`recipient_fingerprint()`). Noemt de klant een adres, dan toets je dat in de
prod-container (productowner draait de regel) met
`recipient_fingerprint("<adres>")` en vergelijk je de uitkomst. Bewaartermijn: die van
het activiteitenlog (12 maanden, `cleanup_old_activity_logs`). Een GET van de pagina
schrijft niets (linkscanners); een ongeldig of tenantvreemd token ook niet.

Uitzoeken, alleen lezen via `claude-ro.sh`:

```sql
SELECT g.id FROM gifts_giftgrant g WHERE g.tenant_id = 1 AND g.email = '<adres gever>';
SELECT action, created_at, changes FROM core_activitylog
WHERE tenant_id = 1 AND target_type = 'gift_grant' AND target_id = <grant-id>
ORDER BY created_at;
```

Geen regels na de doorgeefmail = de gever opende de pagina hooguit, verstuurde niets.
Alleen `gift_share_preview` = afgehaakt vóór "Verstuur naar".

Bewijs: `gifts.tests_services_referral` (redencode per weigering, fail-closed vangnet,
spoor zonder leesbaar adres) en `gifts.tests_participant_http` (voorbeeld, invoerfout en
weigering in volgorde, gelukt alleen `gift_shared`, GET en vreemd token niets; de
redenoverdracht in de view is mutatiegetoetst).

## Gegevens vooraf ingevuld (sep 2026, feature-server-test)

Vraag de productowner: wie via de persoonlijke maillink bestelt, hoeft naam en e-mailadres niet
opnieuw te typen; op de doorgeefpagina staat de eigen voornaam al als "Jouw naam".

- **Checkout.** `build_gift_quote()` geeft `GiftQuote.contact` (e-mailadres en voornaam
  van het recht) alleen bij een checkouttoken; `POST /cadeau/prijs/` zet die dan als
  `contact` in het antwoord (no-store, hostgebonden, bestaande limiet). Geen nieuwe
  route, dus geen wijziging aan de private gateway of Caddy. Een ingetikte code geeft
  nooit `contact`: codebezit is geen mailboxbewijs. Verlopen, gebruikt, ander doel of
  andere tenant geeft de gewone neutrale 400 zonder gegevens.
- **Browser.** `checkout-gift-state.js` haalt `contact` uit de quote vóór die in de store
  komt, houdt hem alleen in het geheugen en biedt hem één keer per pagina aan (alleen bij
  een token). `applyGiftContact()` vult uitsluitend lege velden Naam en E-mailadres; wat
  de klant typte of wat uit het ingelogde account komt blijft staan. Niets in
  sessionStorage, localStorage, console of telemetrie. Velden blijven bewerkbaar.
- **Doorgeefpagina.** De view zet `form_data.giver_name` op de voornaam van het recht (het
  share-token bewijst de mailbox). Na een POST telt alleen wat er gestuurd is, ook een
  bewust leeg veld.

Bewijs: `gifts.tests_quote_http` (`GiftQuoteContactPrefillTests`: token, code, ander doel,
andere tenant, verlopen, gebruikt; codegrens mutatiegetoetst),
`gifts.tests_services_quote`, `gifts.tests_participant_http` (voornaam als initial, leeg
blijft leeg) en `tests-browser/unit/checkout-gift.spec.js` (alleen token, één keer, niets
in opslag, eigen invoer en accountgegevens blijven; mutatiegetoetst). Lokale render op
375 px in `/private/tmp/prefill/`.

## Gebouwd na livegang: specs 26-27

Productbesluit gaat voor de spectekst: het cadeau is een eigen verborgen product
(`GiftCampaign.product`, `hide_from_webshop`), precies één stuk gratis en alleen via
code of token. "Eén gratis en één betaald identiek brood" (spectekst 26) bestaat in
de webshop dus niet meer: een tweede stuk van het cadeauproduct wordt geweigerd.

- **Herbestellen (26).** `shop/services/reorder.py` laat de gratis cadeauregel stil
  weg en slaat ook een los betaald stuk van een cadeauproduct over (bijvoorbeeld door
  de balie aangeslagen; telt als `skipped`, reden `gift_product` in het beslislog).
  Welk product een cadeauproduct is, komt uit elke campagne van de tenant (ook
  gepauzeerd of afgelopen), in dezelfde query als de regels (`Exists`-annotatie, geen
  extra query per order in het bestellingenoverzicht). Regels met dezelfde
  `cart_key` (product, opties, tekst) worden één mandregel met opgeteld aantal tegen
  de actuele gewone prijs; andere opties of tekst blijven apart. Er gaat nooit een
  code, recht, korting of gratis snapshot mee; de nieuwe bestelling is een gewone.
  Bewijs: `shop.tests_reorder.GiftReorderTests` (5; overslaan en samenvoegen
  mutatiegetoetst).
- **Wijzigen, toevoegen en splitsen (27, volledig).** Keuze per pad (veiligste
  variant die de bakkerij niet hindert; annuleren en afhaaldatum/-punt verzetten
  blijven overal kunnen):

  | Pad | Keuze | Waarom |
  |---|---|---|
  | Klant, webshop-API regels | Blokkeren op een cadeauorder (27-mini, blijft) | Een EUR 0-cadeauorder heeft geen betaalwijze; het klantpad zou betaalde extra's zonder betaling doorvoeren. Annuleren en herbestellen dekt de wens. |
  | Klant, gewone order | Cadeauproduct erbij of hoger geweigerd (`GIFT_NO_EXTRA`); stuk dat de balie aansloeg mag blijven of omlaag | Het cadeauproduct is alleen via code of token te krijgen. |
  | Wijzigingsbetaling | Zelfde twee regels vóór Mollie; bij de promote opnieuw | Er ontstaat nooit een betaling voor een cadeau of een extra cadeaubroodje. |
  | Backoffice `lines/update`, kassa-afhaalbewerking | Herprijzen van betaalde regels mag; cadeauregel blijft 1 stuk EUR 0 (27-mini) | De bakkerij bepaalt zelf prijzen; het totaal telt alleen de betaalde regels. |
  | Backoffice toevoegen, kassa-upsell | Cadeauproduct zonder prijs geweigerd (`GIFT_PRODUCT_UNPRICED`, nette 400, upsell rolt helemaal terug); met prijs mag de bakkerij het los verkopen | `add_order_line` rekende een product zonder prijs stil als EUR 0: dat zou een tweede gratis broodje zijn. |
  | Splitsen | Blijft geweigerd (service, dus ook preview en execute via HTTP: 400 met uitleg) | Geen zinvolle verdeling van één gratis eenheid; nooit dubbel. |

  Centraal in `gifts/services/order_policy.py`: `gift_product_ids`,
  `ensure_no_extra_gift_product`, `ensure_customer_lines_allowed` (serializer
  `OrderLineUpdateSerializer` plus service `update_order_lines_for_customer` en
  `create_modification_payment`) en `ensure_unpriced_product_is_no_gift`
  (`add_order_line`, alleen als er geen prijs is, dus geen extra query op het
  gewone pad). Geen nieuwe gebruikersactie: alleen weigeringen, geen `log_activity`.
  Bewijs: `gifts.tests_services_gift_mutations` (19; elke guard mutatiegetoetst) en
  de PostgreSQL-race `gifts.tests_services_gift_mutation_concurrency` (2: regel-
  bewerking plus upsell tegelijk laat precies één gratis regel; drie gelijktijdige
  pogingen tot een tweede gratis broodje worden alle drie geweigerd). Vondst,
  niet cadeaugebonden: backoffice-regelbewerking en kassa-upsell tegelijk op één
  order kunnen elkaar op PostgreSQL deadlocken (andere lockvolgorde order/regel);
  één transactie wordt afgebroken en teruggedraaid.

## Mailbeleid voor cadeauorders (specs 33-36, sep 2026)

Contract: een cadeauorder krijgt in de normale levensloop twee mails, de
bestelbevestiging en de doorgeefmail twee dagen na het ophalen. Specs 33-36 zijn
geschreven vóór twee besluiten van de productowner (geen doorgeefblok in de bevestiging;
twee normale mails) en zijn daartegen getoetst.

- **Op rekening (33).** Een cadeauorder met betaalde extra's op rekening krijgt de
  bestaande bevestiging op rekening (`order_confirmation_on_account`, nooit ook de
  gewone). `build_order_on_account_context` past dezelfde cadeaucontext toe als de
  gewone bevestiging (`_apply_gift_context`, één query): onderwerp "Je cadeaubroodje
  is besteld", de cadeauregel "(cadeau)" voor EUR 0, het betaalde deel "Op rekening"
  met betaaltermijn, afhaalgegevens, en bij de wijzigtekst alleen afhaaldatum of
  locatie. Geen doorgeefblok (besluit a; het "hergebruik doorgeefblok" uit de spec is
  daarmee vervallen). Zo'n order telt voor de doorgeefmail zoals elke cadeauorder
  (`forward_candidates` filtert niet op betaalwijze). Queue en directe route
  (`accounts.services.send_order_confirmation_on_account`) delen de context.
  Bewijs: `notifications.tests_gift_on_account_confirmation`; render (html, tekst,
  375/1365 px zonder horizontale overflow) in `/private/tmp/cadeau-blok3/`.
> Let op: de klaar-mail (`ready_for_pickup`) is op 26 sep 2026 uit deze lijst gehaald, zie "Besluit klaar-mail" verderop. Onderstaande tekst beschrijft de stand bij de bouw van specs 34-36.

- **Directe mailservices (34).** Eén bron: `gifts/services/mail_policy.py`
  (`order_gets_mail`, `gift_suppresses_mail`). Vaste lijst per mailtype
  (`baking_reminder`, `ready_for_pickup`, `review_google`, `review_rating`), gelezen
  op de opgeslagen binding, tenantgebonden, nooit op onderwerp; elk ander type gaat
  door zonder query. Een los bestand naast `order_policy.py` (spec noemde die) om het
  parallelle wijzigwerk aan `order_policy.py` niet te raken. Toegepast in de directe
  services (`send_baking_reminder`, `send_review_google`/`_rating`,
  `send_ready_for_pickup`: `False`, geen mail), de herverzendknop (serializer plus
  `resend_order_email`, `ResendNotAllowed`) en de dead-letter-resend
  (`resend_block_reason`). Bevestiging (ook herverzonden), wijziging, annulering en
  betaalprobleem blijven; klantvoorkeuren worden niet aangeraakt. Bewijs:
  `gifts.tests_services_mail_policy`, `notifications.tests_gift_direct_mail_policy`
  (elke guard mutatiegetoetst).
- **Routineselectie en enqueue (35).** Bakherinnering: `send_baking_reminders`
  selecteert geen cadeauorder (`gift_grant__isnull=True`, zelfde patroon als
  `send_review_requests`; de service-guard uit 34 is laag 2). Klaar-melding:
  `enqueue_ready_for_pickup` zet voor een cadeauorder niets in de queue (toets in de
  on_commit-callback: actuele binding, geen extra query in de statustransactie, het
  bestaande querybudget blijft 10 per 5 orders); de status gaat gewoon naar klaar (de doorgeefmail hangt daaraan). Andere orders van dezelfde klant
  en van andere tenants houden hun mail. `order_shipped` (bezorging) valt bewust buiten
  het beleid. Bewijs: `notifications.tests_gift_routine_selection` (baking-, review- en
  enqueueguard mutatiegetoetst; selectie in één query).
- **Queue en retries (36).** `send_email_task` toetst vlak vóór verzending opnieuw
  (`_gift_routine_suppressed` in `_deliver_message`), dus ook bij een autoretry, een
  pacing-herplanning, een dead-letter- of bounce-herhaling en een klaar-melding die al
  in de queue stond vóór de binding of vóór deze release. Gevolg: niets verstuurd, log
  `email_queue_gift_routine_suppressed`, geen dead-letter. Het `order_id` komt uit de
  vertrouwde payload; een routinemail zonder geldig `order_id` is fail-closed
  (`MailPermanent`). Andere types: geen extra query. Bewijs:
  `notifications.tests_gift_routine_retry` (guard en order_id-check mutatiegetoetst).

Besluit klaar-mail (productowner, 26 sep 2026): een cadeauorder krijgt wél "klaar om op te
halen" (`ready_for_pickup`), ook zonder betaalde extra's, want ook die klant moet weten
dat het broodje klaarligt. `ready_for_pickup` staat daarom niet meer in
`GIFT_SUPPRESSED_MAIL_TYPES`; bakherinnering en review blijven weg. De klaar-mail toont
geen prijzen of betaaltekst. Levensloop nu: cadeaumail, bestelbevestiging, klaar-mail,
doorgeefmail.

## Bewijs keten en gelijktijdigheid (spec 46, sep 2026)

Getoetst tegen het huidige gedrag (eigen verborgen cadeauproduct, bestelknop uit de
mail, bevestigen pas bij de klik, doorgeefmail twee dagen na ophalen). Alle mail loopt
door de echte queue (eager) naar lokale capture; codes en tokens komen uit de mails.

- **Keten** (`gifts.tests_campaign_journey`, ook op SQLite): Sam meldt zich aan (dubbele
  submit: één recht, één mail), bevestigt met de klik, bestelt voor EUR 0 zonder Payment,
  haalt op en krijgt op dag twee de doorgeefmail. Hij geeft door aan Anne; een tweede
  doorgave en hetzelfde token op de andere tenant leveren niets op. Anne typt haar code
  (kleine letters werken, andere tenant niet), bestelt met een betaalde extra en geeft
  door aan Noor. Ieder recht heeft eigen 90 dagen vanaf de eigen uitgifte; Anne en Noor
  krijgen geen nieuwsbriefinschrijving. Pauze stopt nieuwe uitgifte (neutraal antwoord,
  geen mail) maar een uitgegeven code blijft werken; na hervatten werkt aanmelden weer.
  Een mislukte order laat het recht vrij; na 90 dagen weigert de checkout.
- **Races** (`gifts.tests_campaign_concurrency`, alleen PostgreSQL, overgeslagen op
  SQLite): drie gelijktijdige aanmeldingen met hetzelfde adres (één recht, één consent,
  één mail); laatste plek tussen aanmelding en doorgave (nooit allebei; wie mist krijgt
  geen mail en een geweigerde doorgave verbruikt niets); drie gelijktijdige doorgaven
  (één ontvanger, dubbelklik naar dezelfde is dezelfde doorgave); dezelfde code in twee
  checkouts (één order, één bevestiging, geen Payment). Mutatie: zonder de campagnelock
  worden aanmelding en laatste plek rood.
- **Vondst, niet cadeaugebonden:** twee gelijktijdige checkout-POSTs met dezelfde
  `idempotency_key` geven één order en één mail, maar de tweede krijgt een 500
  (`IntegrityError` op `unique_idempotency_key_per_tenant`) in plaats van de replay (200).
  Niet aangepast (buiten scope); de test legt beide uitkomsten vast.

## Bewijs levensloop en bakkerijkant (spec 47, sep 2026)

Spec 47 sprak van "precies twee normale mails"; getoetst is het huidige contract uit
`gifts/services/mail_policy.py`: cadeaumail, bestelbevestiging en de doorgeefmail
twee dagen na het ophalen. De orders ontstaan via `POST /api/orders/` met het token
of de code uit de cadeaumail; de klok is gefixeerd en de echte cron-commands draaien
(`send_baking_reminders` do 18:00, `send_review_requests` 10:00 en
`send_gift_forward_mails` 10:05 op za, zo en ma), mails via de echte queue naar locmem.

- **Mails** (`notifications.tests_gift_lifecycle`): EUR 0-order en order met betaalde
  extra's (rembours) krijgen elk precies die drie mails, in die volgorde; geen bak-,
  klaar- of reviewmail. Een gewone controle-order van een andere klant krijgt in dezelfde
  week wel bakherinnering, klaar-melding en reviewverzoek (bewijs dat de routes in de
  opzet werken), en de tenant heeft een Google-plaats zodat de reviewcron niet om een
  andere reden overslaat. Na doorgeven komt er geen tweede doorgeefmail; de ontvanger
  krijgt alleen haar cadeaumail.
- **Bakkerij** (`orders.tests_gift_lifecycle`): productie (`get_order_quantities`) telt
  1 cadeaubroodje (plus de extra's), de pakbon-pdf noemt het broodje en "Niets te
  betalen" (met extra's: "Te voldoen bij afhalen"), de status-API geeft `paid` zonder
  `checkout_url` (met extra's `cod`), de factuur is EUR 0 en meteen voldaan; nergens een
  Payment.
- Niet gebouwd uit de spec: de Playwright-journey `gift-checkout-journey.spec.js`
  (bedrag in de stickybar tegen de server). De browserunits `checkout-gift.spec.js` en
  `gift-link.spec.js` dekken de checkoutkant; feature-server-E2E blijft open.

## Beheer en herstel (spec 48, sep 2026)

Operationeel draaiboek: [`docs/runbooks/cadeaucampagne.md`](../runbooks/cadeaucampagne.md).
GO/NO-GO vóór activeren, aanmaken/activeren/pauzeren/verlengen via de admin, de
doorgeefmail-run controleren met `send_gift_forward_mails --dry-run`, rollback (eerst
pauzeren; het cadeauwerk na v2.92.0 heeft geen migraties) en wat te doen bij een lek.
Belangrijk voor herstel: een gearchiveerd of inactief cadeauproduct laat elke bestaande
code weigeren; pauzeer de campagne in plaats daarvan.

## Per bakkerij instelbaar (open-source-voorbereiding, 14 nov 2026)

- De toestemmingszin bij aanmelden noemt `tenant.name` (`newsletter_text(tenant)` in
  `gifts/services/signup.py`). Voor de eerste bakkerij is de zin letterlijk gelijk gebleven;
  `NEWSLETTER_TEXT_VERSION` is ongewijzigd, zodat bestaande toestemmingen hun bewijslabel houden.
- Het blok "Van mij, voor jou" in de bevestigmail toont `GiftCampaign.persoonlijke_alinea`
  (admin, campagne). Leeg = geen persoonlijk blok. Na de deploy vult de beheerder dit veld met de
  oude zin, dan is de mail voor de eerste bakkerij weer letterlijk gelijk.
- Het veld `persoonlijke_alinea` staat in het campagneformulier van de admin; de renderer
  (`render_gift_confirm_mail`) laadt de campagne mee en geeft de getrimde tekst door.

## Betaalde cadeauorder aanvullen (26 nov 2026)

Spec 27 zette alle producten van een cadeauorder vast voor de klant. Dat blijft zo voor een
cadeauorder zonder betaling en voor een kortingsorder. Bij een met Mollie betaalde bestelling
(`gifts/services/order_policy.py::customer_may_add_to_gift_order`) mag de klant de andere regels
wijzigen: er is een betaalweg (contant verschil onder de grens, anders de wijzigingsbetaling) en
verlagen weigert het Mollie-pad al. De cadeauregel blijft precies staan: `ensure_customer_lines_editable`
eist hem met hetzelfde aantal in de nieuwe regels (`GIFT_LINE_LOCKED`), en het wijzigscherm toont
hem zonder knoppen. Een vaste bestelling maken van een cadeauorder blijft geweigerd.
Tests: `gifts/tests_services_cadeau_aanvullen.py`.

## Na bevestigen: de laatste nieuwsbrief (15 dec 2026)

`confirm_gift_signup` plant, na de cadeaumail, nog één losse mail met de laatst verstuurde
nieuwsbrief (alleen bij de overgang naar bevestigd). Opslag, commando's en dedupe: zie
[afmelden-een-klik.md](afmelden-een-klik.md), sectie "De laatste nieuwsbrief voor nieuwe lezers".
