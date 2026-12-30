# Meertaligheid

**Status:** webshop en klantmails zijn vertaald (173 tekstbatches); backoffice en kassa zijn nog Nederlands en volgen per scherm. Vrijgave per bakkerij met `manage.py release_languages`; standaard blijft een bakkerij Nederlands.
**Besluit:** [ADR-0016](../adr/0016-meertaligheid.md).

## Gedrag en grenzen

MadeFlow wordt bruikbaar in NL/EN/DE/FR voor webshop, backoffice, kassa, mails en documenten.
Nederlands blijft bron en beschikbare taal. EN/DE/FR worden per tenant samen vrijgegeven,
uitsluitend na volledige tekst-, inhouds- en taakcontrole. Een medewerker hoeft geen
vertalingen te maken voordat hij het systeem kan gebruiken; er komt geen vertaalknop.

Klantvoorkeur en medewerkerstaal zijn onafhankelijk. Orders, vaste bestellingen,
communicatie-events en facturen leggen hun taal op het betreffende ontstaansmoment vast.
Historische namen/taal blijven bewijs; profielwijziging herschrijft die niet. Checkout
controleert getoonde bron-/vertaalversies, met herbevestiging bij gewijzigde productuitleg.
NL-only legacy blijft herkenbaar, zonder verzonnen historische reconstructie.

Nieuwe interactieve keuze gebruikt de tenantvrijgave. Voorbereide inhoud en historische
communicatie gebruiken ondersteunde talen, eigen tenant, actor en bron/eventidentiteit.
Intrekken van nieuwe taalkeuze verwijdert geen catalogi, snapshots of bestaande documenten.
Bedragen, BTW, tijdzone, IDs, technische exports en rechten blijven gelijk.

## Huidige code en uitvoering

Backoffice en kassa worden per scherm vertaald; de voortgang staat in
`docs/commitplan/meertaligheid_nl_en_de_fr/BACKOFFICE_BATCHES.md`. Vertaald: de inlogpagina
(`templates/auth/login.html`, test `accounts.tests_language_backoffice_login`) en de
tweestapsverificatie met herstelcode, instellen en herstelcodes bewaren (`totp_*.html`, test
`accounts.tests_language_totp`, in de taal van de medewerker) en de blokkadepagina, geen toegang
en verlopen sessie (test `accounts.tests_language_blokkade_en_403`) en wachtwoord instellen na een
uitnodiging (test `accounts.tests_language_wachtwoord_instellen`), de foutmeldingen van het
voornaam-, tweestaps- en herstelcodeformulier (test `accounts.tests_language_formulieren`) en de
meldingen op de geen-toegangpagina en de meldingenbel, het PDF-venster en de vaste knoppen van de
schil (test `core.tests_language_basis`) en de aansporing om tweestapsverificatie te vernieuwen (test
`accounts.tests_language_totp_nudge`); vóór het inloggen
volgt de pagina de taalcookie of browsertaal, alleen bij een bakkerij met vrijgegeven talen.

De klantkant (webshop, klantmails, factuur-PDF) heeft catalogi in vier talen onder `locale/`;
de backoffice en de kassa tonen nog Nederlandse tekst. `bakery_backoffice/settings/base.py`
registreert vier catalogustalen en de project-locatiemap.
ADR-0016 en de conventie leggen de richting vast. Het inventariscontract staat in
`docs/research/meertaligheid/dekking.md` en `i18n/batches.json`: 37 taakgroepen met eigen
bronquery, varianten en nog open taalbewijs. Dit is geen claim van volledige stringinventaris.

De uitvoerspecificaties beschrijven
de volgende stappen. De dekkingskaart
omvat scherm, input/servicefout, JS, communicatie, eigen inhoud en uitvoer per taak.
Werk deze sectie per implementatiecommit bij met werkelijke modules en testcommands;
voorziene modules niet als bestaand documenteren.

Eerste technische grens: `orders/invoice_context.py` levert `payment_is_paid` als
expliciete boolean. Beide ReportLab-renderpaden gebruiken die voor betaalinstructies
en de flow-layout voor de betaalbalk. Het displaylabel bepaalt geen betaalgedrag.
Bedragen, Nederlandse labels en de bestaande selectie van de betaalrecord blijven gelijk.
Regressieproef: `orders.tests_invoice_language_status`, inclusief echte PDF-tekst
voor betaald, open en credit met afwijkende displaylabels.

Het bestaande sidebar-gebruikersblok staat in `templates/components/sidebar_user.html`.
`base.html` includeert het onder dezelfde authenticatievoorwaarde; naamfallback,
POST-uitloggen en CSRF blijven gelijk. Er is hier nog geen taalkeuze toegevoegd.

`static/js/webshop/checkout-format.js` bevat de bestaande Nederlandse EUR-formatter
van `checkout.js`. Template en browsertesthelper laden hem vóór de checkout;
datumkeuze en bedragberekeningen blijven in hun bestaande modules.

De queue-renderers voor facturen staan in `notifications/email_queue/_renderers_invoice.py`.
De oude imports en registry blijven geldig; opgeslagen PDF, tenantfilter, incassotekst
en render-/leesvolgorde zijn behouden. Bestaande invoice-renderer- en queuetests bewaken dit.

`core/language_policy.py` onderscheidt ondersteunde historische taal van nieuwe
interactieve keuze. Onbekende schrijfcodes falen; onbekende leeswaarden vallen terug.
`nl-nl` normaliseert naar `nl`. `core.tests_language_policy` toetst dit.
`Tenant.default_language` en `language_pack` beginnen voor bestaande en nieuwe
bakkerijen op NL. Alleen pakket `nl_en_de_fr` laat alle vier talen kiezen; andere
waarden zijn verboden door model én database. De velden zijn niet bewerkbaar via
gewone model-formulieren. Er is nog geen vrijgavecommand of bediening.
Intrekken van het pakket bewaart de standaardtaal en historische taalondersteuning;
de effectieve interactieve taal valt dan terug op NL. `core.tests_tenant_languages`
toetst tenantgrenzen, ongeldige waarden en intrekken met bewaarde FR-standaard.

`TenantStaff.language_preference` is leeg voor bestaande en nieuwe relaties:
de vrijgegeven bakkerijstandaard geldt dan. Een persoon kan per bakkerij een andere
voorkeur hebben. Het taalveld verandert rol, actiefstatus en `session_generation`
niet. `core.tests_staff_language` bewijst dit; aansluiting op requests volgt apart.

`Customer.language_preference` is de enige klantvoorkeur, zonder kopie op account.
Bestaande klanten behouden expliciet NL; nieuwe klanten beginnen zonder voorkeur.
`accounts.services.customer_language.get_language_customer` geeft alleen de klant
van de actieve ingelogde user en actieve account terug als zowel account als klant
bij de huidige bakkerij horen. E-mailadressen spelen hierin geen rol. De lookup
doet hoogstens een query en schrijft niets; een wijziging van alleen de voorkeur
laat het e-mailvoorkeurentoken intact. Tests staan in `customers.tests_customer_language`
en `accounts.tests_services_customer_language`; request- en schrijfpaden volgen later.

`make i18n-extract` gebruikt Django/gettext voor de domeinen `django` en `djangojs`.
Python en templates leveren serverteksten; losse JS-bestanden leveren browserteksten.
In een Alpine-attribuut wordt servercopy met een Django `translate`-tag gemarkeerd.
Documentatie, tests, technische scripts, fixtures, vendor, bundels en gegenereerde
assets/browserrapporten tellen niet mee.
Referenties bevatten alleen bestandsnamen; de vluchtige POT-Creation-Date wordt weggelaten.
Vertalingen en reviewmetadata blijven behouden. `tests.test_i18n_extract` controleert
de echte extractie op tijdelijke proefbronnen, herhaalbaarheid en ontbrekend gereedschap.

Alle vier talen hebben een UTF-8-basiscatalogus voor beide domeinen in `locale/`.
Deze bevatten vooralsnog alleen headers en bewijzen geen vertaaldekking. De compileproef
gebruikt tijdelijke vertalingen om 0/1/2 te toetsen: Frans gebruikt enkelvoud bij 0 en 1,
NL/EN/DE uitsluitend bij 1. Ontbrekende input, kapotte pluralregels en ongeldige UTF-8
falen in dezelfde proef. Gecompileerde proefbestanden blijven buiten de repository.

`build_language_assets` maakt lokale JS-catalogi zonder publieke catalogusroute of
databasequery. Alle acht eigen `.po`/`.mo`-paren moeten aanwezig en actueel zijn.
Django levert de gettext-/meervoudruntime; `core/language_assets.py` bepaalt de vaste
staticpaden `i18n/nl.js`, `i18n/en.js`, `i18n/de.js` en `i18n/fr.js`.
Standaardoutput is `/opt/madeflow-generated-static`, lokaal expliciet instelbaar met
`--output`. Eerst worden alle talen gevalideerd en gerenderd; pas dan wordt geschreven.
`core.tests_language_assets` toetst inhoud, herhaalbaarheid en falende catalogusinput.
Browserinterpolatie gebruikt Django's benoemde `%(naam)s`-vorm; getalformattering
gebeurt vóór interpolatie. De tijdelijke JS-proef toetst dit samen met context en meervoud.

De image bouwt alle catalogi zonder runtimegeheimen, vóór de omschakeling naar appuser.
Web en workers lezen dezelfde behouden buildmap. Releaseconfig weigert ontbrekende,
lege of onleesbare JS-assets; lokale static-input wordt expliciet gekozen met
`MADEFLOW_LANGUAGE_ASSET_DIR`. Het buildrunbook staat in
`docs/runbooks/meertaligheid-build.md`; tests en offline imageproef bewijzen de
bouw-/laadketen, niet de inhoudelijke taalvrijgave. Status: test voor deploy.

`scripts/i18n_catalog.py` leest catalogi voor kwaliteitscontrole: GNU gettext valideert
en normaliseert eerst, daarna worden tekstcontext, bronmeervoud, vertaalvormen en
fuzzy-status behouden. Obsolete teksten tellen niet mee. De lezer schrijft geen
bestanden en geeft op zichzelf geen vertaal- of dekkingsgoedkeuring.

`python -m scripts.i18n_check` vergelijkt actieve bronmarkeringen met het batchmanifest
en de acht catalogi. Fuzzy/lege vormen, foutieve placeholders, afwijkende meervoudregels,
onbekende teksten of dubbele eigenaren blokkeren de controle. De hook werkt op een
tijdelijke bronkopie en schrijft niets in de werkboom. Nul actieve teksten kan
structureel kloppen; alle 37 gebruikstaken en de inhoudelijke taalreview blijven open.

`GuestLanguageMiddleware` kiest na tenant-routing en vóór de gesloten-winkelgate:
de geldige `mf_language`-cookie, een ondersteunde browsertaal in kwaliteitsvolgorde,
de bakkerijstandaard en NL. Elke kandidaat passeert dezelfde tenantvrijgave.
Browserregio's zoals fr-BE worden herleid naar fr; ongeldige invoer wordt geen voorkeur.
De middleware leest geen user of profiel en doet geen query. De taalcontext wordt ook
bij fouten hersteld. Content-Language gebruikt de uiteindelijke requesttaal en behoudt
een expliciet opgegeven documenttaal. `core.tests_language_guest` toetst deze grenzen.

Profielresolutie volgt op sessiebeveiliging en gaat vooraf aan OTP en latere guards.
Webshop en website lezen de eigen actieve klantbinding; backoffice en kassa gebruiken
de actieve medewerkerrelatie. Lege voorkeuren volgen de vrijgegeven bakkerijstandaard.
De medewerkerlookup wordt alleen binnen dezelfde request, actor, tenant en toepassing
hergebruikt, inclusief een ontbrekende relatie. Rechtencontroles blijven verantwoordelijk
voor toegang. Een superuser zonder staff heeft een aparte host- en actorgebonden sessiekeuze.
`core.tests_language_profiles` toetst deze volgorde, isolatie en het querybudget.
De bestaande integratiebudgetten voor ingelogde shoprequests tellen één klantlookup
extra: productlijst 24, checkout op PostgreSQL 21 in de gemeten fixture. Zonder deze
middleware slagen de oude budgetten; backofficebudgetten blijven gelijk.

Taalafhankelijke HTML varieert op Cookie en Accept-Language. Een ingelogde respons
wordt private/no-store, ook wanneer de view uitlogt of zelf public heeft opgegeven.
Het bloemkiezer-venster krijgt voor alle bezoekers no-store, zodat een browsercache
geen oude taal, prijs of producttekst blijft tonen. Er is geen nieuwe applicatiecache
voor gerenderde HTML. Een toekomstige inhoudscache vereist minimaal tenant-ID, taal
en bron-/vertaalversie; profielinhoud hoort nooit in een gedeelde publieke cache.
`shop.tests_language_cache` toetst gedeelde caching, fragmenten en proxyresponses.

`LanguagePreferenceForm` accepteert alleen de vrijgegeven taalkeuzes uit het centrale
beleid. Er zijn geen invoervelden voor profiel-ID of tenant-ID. De form gebruikt
bestaande Django-validatiemeldingen; `core.tests_forms_language` toetst de buitendeur.

De schrijfservice `set_language_preference` hercontroleert de actieve gebruiker, sessie en tenant uit de
database en vergrendelt de betreffende relaties. Een klantbinding moet aan beide
tenantgrenzen voldoen. Alleen de eigen voorkeur wijzigt; rol, sessiegeneraties,
e-mailtokens en historische data blijven behouden. Profielwrite en audit zijn atomair;
een gelijke keuze schrijft niets. Gastkeuze levert uitsluitend een gevalideerd
cookievoorstel voor de publieke shop; superuserfallback schrijft alleen de eigen hostsessie.
De beschermende user/tenant-locks laten gelijktijdige actor-FK-writes toe; een
kassa-apparaatbinding wordt tot de commit vergrendeld en op intrekking gecontroleerd.
C24 bindt deze service aan één CSRF-beschermde POST-ingang `/taal/` op de vier
URLconfs. Alle terugkeer-URLs worden door het Form op dezelfde host en veilige scheme
gecontroleerd. Gastcookies zijn hostgebonden, Secure, HttpOnly en SameSite=Lax; de
respons is no-store. GET toont een zelfstandig formulier zonder voorkeurwrite. BO/kassa blijven achter
actieve medewerker- of superusercontrole. Het formulier werkt zonder JavaScript,
met dezelfde POST-service en vier vertaalde teksten. De teruglink gebruikt uitsluitend
een gevalideerde URL; ongeldige invoer en ingetrokken taalvrijgave geven een fout in
de bestaande taal. De selectie blijft bij fouten staan. Tests:
`core.tests_language_endpoint`, `core.tests_forms_language`,
`core.tests_services_language_preference` en de echte rijlockproef in
`core.tests_language_preference_pg`.

C24T001 lokaal bewijs: 51 PostgreSQL-tests (waaronder tijdelijke renderexport) en
56 Chromium-renders met JavaScript uit, vier talen, normale/foutstate, shop
320/375/1280px, backoffice 375/1280px en kassa 375/1024px. Labels, focusvolgorde,
44px/56px-bediening, documenttaal en afwezigheid van horizontale scroll gecontroleerd.
De browserproef controleert native formulierinzending met onderschepte respons;
CSRF en daadwerkelijke profielwrites zijn apart via Django Client getest. Screenshots
in `/private/tmp/meertaligheid-forms/` visueel vergeleken met het afgesproken kaartpatroon.
Voor lokale taaltests eerst `python -m scripts.i18n_build --output /tmp/madeflow-i18n`:
de gecompileerde catalogi zijn buildproducten, geen gitbron. Vier teksten zijn nu
actief gemanifesteerd; de omringende navigatie is nog niet volledig vertaald.

`static/js/language-preference.js` levert een gedeelde controller voor de volgende
selectorintegraties. Zonder geldige dirty-state vindt geen taalwrite plaats. De
stateadapter leest bestaande dirty/busy-vlaggen; de formadapter vergelijkt actuele
FormData met een lokale beginsnapshot en markeert pas na expliciet opslagsucces schoon.
Een lopende taalwrite blokkeert dubbele aanvragen. Fout of een afwijkende bevestiging
behoudt de huidige taal. Nieuwe invoer tijdens een taalwrite verhindert de schermwissel;
de reeds opgeslagen voorkeur wordt pas bij een volgende veilige keuze toegepast.
Een bevestigde of onzekere opslag wordt apart van de zichtbare taal bijgehouden,
zodat opnieuw kiezen van de zichtbare taal zo nodig ook opnieuw opslaat.
De controller herlaadt nooit zelf en slaat geen formulierinhoud op. Dispose voorkomt
late UI-updates na bijvoorbeeld een medewerkerswissel. Nog geen selector gemount.
C25: 9 browsertests in Chromium en 9 in WebKit PASS, plus Safari 14-buildtarget.
De race bij opnieuw kiezen na uitgestelde/onzekere save is eerst rood gereproduceerd
en daarna hersteld. Geen claim dat de bestaande schermadapters al zijn aangesloten.

Browserbediening gebruikt `language-transport.js` en dezelfde `/taal/`-POST met
expliciet `Accept: application/json`. Alleen een 200 JSON-respons met dezelfde taal
is een bevestiging. CSRF, Form, profielservice en gastcookie blijven hetzelfde;
HTML-formulieren behouden hun redirect. Vary Accept voorkomt representatieverwarring.
Loginredirects, foutstatus, ongeldige JSON en netwerkfouten blijven opslagfouten.

De webshopbasis laadt `i18n/<taal>.js` als eerste script via `{% language_catalog_url %}`;
een onbekende requesttaal valt terug op NL. `html lang` en `og:locale` volgen de requesttaal.
`{% language_choices %}` levert alleen vrijgegeven talen (code, naam, vlag): een NL-only
bakkerij krijgt geen keuze, ook niet met een FR-cookie. Met het volledige pakket staat in de
bovenbalk alleen een vlaggetje (`templates/webshop/_language_selector.html`, SVG's in
`static/img/flags/`, EN = Brits; keuze van de productowner 2026-11-07: subtiel, alleen de vlag). Zonder JS is
de vlag een link naar `/taal/` met de huidige pagina als `next`. Met JS ligt de gewone
keuzelijst onzichtbaar over de vlag: een klik opent de taalnamen, toetsenbord en schermlezer
krijgen label "Taal". `static/js/webshop/language-selector.js` kiest via de gedeelde controller.
Na echte invoer in een formulier (op de checkout: elk veld) of tijdens verzenden wacht de
wissel met een melding; pas na bevestigde opslag laadt de pagina opnieuw. Mandje en afhaaldag
staan in de browser en blijven gelijk. `/static/` blijft bij een gesloten winkel bereikbaar.
Met vlag past de nav pas vanaf 900px naast de acties; daaronder krijgt de header
(`header-met-taal`) het menu-icoon en kort de naam zo nodig af. NL-only winkels houden hun
header. Tests: `shop.tests_language_selector`. Het websitethema (`webshop/thema/base.html`)
volgt sinds COMMIT_26C001 dezelfde regels: `lang`, `{% language_og_locale %}` en de catalogus als
eerste script, en hetzelfde vlaggetje rechts in de gewone kop of naast het mandje in de winkelkop,
in themakleuren (`static/css/webshop/thema.css`). Melding en koppeling komen uit
`webshop/includes/_language_feedback.html` en `_language_mount.html`, gedeeld met de webshop.
Op een telefoon krimpt in de winkelkop de naam, zodat het mandje op de eerste regel blijft.
Tests: `shop.tests_language_theme`.

Backoffice (COMMIT_27, keuze van de productowner 2026-11-07 "1a": hetzelfde vlaggetje, niet het
ankerblok "Mijn taal"): in `components/sidebar_user.html` staat de vlag naast de naam, met
POST naar `core:language` (profielvoorkeur van de medewerker). `templates/base.html` laadt de
catalogus als eerste script en de gedeelde melding/koppeling. Productvelden en andere
taakvelden staan in de backoffice vaak buiten `<form>` en worden via JS opgeslagen; daarom is
de hele backoffice een invoerpagina. Zoekvelden (`type=search`) en GET-filterformulieren tellen
nergens als onopgeslagen invoer. Tests: `core.tests_backoffice_language_ui`.

Kassa (COMMIT_28, keuze van de productowner 2026-11-07: vlaggetje rechtsboven op het verkoopscherm, links
van het naamvakje): `kassa/templates/kassa/shell.html` volgt `lang`, laadt de catalogus en
post naar de kassaroute `language`. Wisselen van medewerker gaat via het pincodescherm en een
volledige paginalading; de taal komt per request uit het profiel van de actieve medewerker
(lege voorkeur = bakkerijtaal), nooit van de vorige of uit een gastcookie op de tablet. Het
mandje staat in `localStorage` en blijft staan. Zolang een wachttoestand zichtbaar is
(`.k-pay-busy`, `.k-qr-wait`, `.k-tafelpaneel-wacht`) wacht de wissel met "Rond eerst de
betaling af om de taal te veranderen." (batch 28). Tussen 641 en 899px verdwijnt bij een
kassa met taalkeuze de naam naast de logoletter, zodat de tabs passen. Tests:
`kassa.tests_language_profile`.

Kassatelling en dag afsluiten (kassa en backoffice) zijn per scherm vertaald, met de goedgekeurde vakwoorden uit
`docs/research/meertaligheid/begrippen.md`; ook de meldingen en foutteksten achter de kassatelling
(`kassa/services/kastelling.py`, `kassa/forms_kastelling.py`, de views). De PDF van de kassatelling blijft
Nederlands (printwerk heeft een eigen taalregel). Tests: `kassa.tests_language_kastelling`,
`kassa.tests_language_kastelling_meldingen`, `kassa.tests_language_dagafsluiten`.

Winkelnavigatie (batch 26T001): de vaste links Assortiment, Over ons en Locaties, plus
Inloggen, Uitloggen en het aria-label Menu sluiten, staan in alle vier talen in de catalogus.
De drie vaste links tonen alleen als de bakkerij geen navigatiepagina's heeft; anders komen
paginatitels uit de database, en die horen bij de contentbatches. Taalreview van deze zes
teksten staat nog open. Tests: `shop.tests_language_navigation`.

Vaste klantteksten (reeks P, keuze 1a op 2026-11-09): in batches van hooguit twaalf teksten,
in de volgorde van een proefbestelling uit `TEKSTINVENTARIS_KLANT.md`. Batch 26T002 doet de
rest van de winkelshell: skiplink, logo-alt, menu-aria, Mijn bestellingen en de demopopup
(alleen bij een demotenant). Het voorbeeldadres in die popup blijft letterlijk. DE spreekt
met du aan, FR met vous. Batch 26T003 doet de klassieke footer: koppen, juridische
links, KvK- en btw-label met placeholder, Betalen met en Powered by; merknamen blijven
letterlijk. Batch 26T004 doet de themafooter met vier nieuwe teksten (Bestellen,
Winkelwagen, Op deze site, Skal-regel) en hergebruikt de acht teksten van de klassieke
footer en navigatie. Batch 26T005 doet de themakop, de winkelkop, de cookiebanner, de
aankondiging en de WhatsApp-knop. "Bestellen" als knop heeft context `knop` (EN Order), los
van de kolomkop (EN Ordering); een eigen knoplabel van de bakkerij wint. Tests:
`shop.tests_language_shell`.

Accountprompt na een gastbestelling (batch 26T006): formulier en verstuurd-kaart in vier
talen; de zinnen met en zonder e-mailadres zijn elk een hele zin met placeholder `email`.
Tests: `shop.tests_language_account_prompt`.

Accountprompt rest (batch 26T007): bestaand-account-kaart, spamzin en de twee foutmeldingen
in het script volgen de taal. De bonuszin is zes hele zinnen (zelfde dag, dag ervoor, meer
dagen; afhalen of bezorgen) met placeholders `time` en `days`, gevoed door
`_get_cutoff_parts` (`notifications/context/_helpers.py`). `_get_cutoff_text` gebruikt
dezelfde delen en blijft NL voor de mails, die nog niet vertaald zijn.

Deurbalk en deuren (batch 26T008): de twee deuren (brood afhalen, meel en bakspullen ook per
post) in vier talen. `Meel & bakspullen` gaat via `force_escape`, zodat de NL-HTML
`&amp;` houdt zoals voorheen. Tests: `shop.tests_language_deuren`.

Voordeur (batch 26T009): de melding "op" en de toast na het kiezen van een dag zijn hele
zinnen met placeholders `dag` en `naam` in de JS-catalogus. Buiten NL komt de dagnaam via
Intl in de paginataal; in NL blijft `MandjeGekort.dagTekst`, zodat de NL-uitvoer gelijk is.
Tests: `tests-browser/unit/voordeur.spec.js`.

Klassieke homepage (batch 44T001): knoppen, kopjes, `per stuk` (context `prijs`), de
locatiebadges (context `locatietype`, los van de navigatietekst `Winkel`) en de
WhatsApp-knop in vier talen; `Locaties` hergebruikt. De bezorgregel met
`delivery_day_text` en "Gratis bezorging vanaf" volgt met de Python-teksten van de
homepage. Tests: `shop.tests_language_homepage_klassiek`.

Themahomepage (batch 44T002): knoppen, kickers en koppen van de homepage met websitethema in
vier talen; de standaardkop `Over ons` via `translate ... as` en `default`. De regel "op N
Google-recensies" (meervoud) en het locatietype uit `get_type_display` volgen later.
Tests: `shop.tests_language_homepage_thema`.

Homepage, vaste lijm (batch 44T003): de bezorgregel als hele zin `%(dagen)s in %(gebied)s`, "Gratis
bezorging vanaf" (klassiek) en "gratis bezorgd vanaf" (thema) met bedrag als placeholder, de
recensieregel met meervoud en de standaardlinktekst `Meer over onze werkwijze` (alleen bij een leeg
veld; een opgeslagen waarde is tenantcontent). Op de themahomepage staat `lang="nl"` nu alleen op
de bezorgtekst zelf. Metadescriptions blijven NL (internationale SEO buiten scope); de fallback
`Anoniem` zit in de gecachte Google-data en volgt bij de recensieblokken.
Tests: `shop.tests_language_homepage_python`.

Paginablokken van het thema (batch 44T004): standaardknoppen (`Lees meer`, `Meer weten`),
standaardkoppen (`Contact`, `Agenda`, hergebruik `Onze favorieten` en `Waar je ons vindt`),
de labels van het contactblok en het contactformulier, en de recensieregel met meervoud uit 44T003.
De plaatshouders en foutmeldingen van het contactformulier komen uit `shop/forms.py` (K10) en het
locatietype uit `get_type_display` volgt apart. Tests: `pages.tests_language_secties`.

Welkomblok en kaarten uit de bakkerij (batch 44T005): de zinnen rond de ondertekening als hele zin
met `%(naam)s` (welkom, luisteren, vraag het), met aparte hele zinnen zonder naam; het
`aria-label` van de afspeelknop houdt de volledige ondertekening. Op de klassieke homepage de
label- en navigatieteksten van de kaarten en de Instagramlink. Tests: `pages.tests_language_welkom`.

Juridische pagina's en Over ons (batch 44T006): standaardtitels (Privacyverklaring, Algemene
voorwaarden, Cookiebeleid), de Turnstile-alinea met vaste link, de terugknop en de klassieke Over
ons-pagina. Een opgeslagen titel die precies de modelstandaard is en niet vertaald is, geldt als
vaste platformtekst en volgt de vertaling; een eigen titel blijft tenantcontent met NL-terugval. De
standaard juridische teksten zelf (`shop/defaults.py`) blijven NL en gemarkeerd. Tests:
`shop.tests_language_legal`.

Recensieblokken en FAQ-kop (batch 44T007): het recensieblok in de rijenweergave (standaardkop,
"op Google" met en zonder aantal als hele zinnen met meervoud, sterren-`aria-label`, links naar
Google) en op de klassieke homepage de koppen van recensies en FAQ. Recensieteksten, namen en
tijdsaanduiding komen van Google. Tests: `pages.tests_language_recensies`.

Productenpagina raster en zoeken (batch 46T001): paginatitel, laden en lege lijst, en in de
standaardweergave raster de categorietabs en de zoekbalk (`aria-label`, plaatshouder, lege
suggesties). Product- en categorienamen blijven tenantcontent; de tab `Alles` komt uit JS en
volgt in een JS-batch. Tests: `shop.tests_language_raster`.

Datumbalk (batch 46T002): de vraag "Voor welke dag?", de sectielabels (locatie, datum), de
kalenderlabels `vandaag` en `vol` (context `kalenderdag`) en de hint om eerst een locatie te
kiezen. Het Alpine-label krijgt de vertaling via `translate ... as` en `escapejs`. Weekdagen,
maandtitel en balklabel komen uit eigen batches (weekdagen) en K03 (`date-picker.js`). Tests:
`shop.tests_language_datumbalk`.

Weekdagen in de kalender (batch 46T003): de zeven afkortingen boven het kalenderraster met
context `weekdag kort` (FR `Ma` is dinsdag, los van NL `Ma`). De week begint in alle talen op
maandag. Tests: `shop.tests_language_datumbalk`.

Productkaart (batch 46T004): badges (uitverkocht, nieuw, beperkte voorraad, personaliseer),
prijslabels (pdf, excl. btw) en de koopknoppen van de kaart in raster en rijen. De tekst bij
een product dat op is komt uit `winkelweergave.tekst_even_op`: de opgeslagen modelstandaard
`Uitverkocht` (of leeg) volgt de taal, een eigen tekst van de bakker blijft letterlijk. Dagen
na `Bestelbaar op` en de beschikbaarheidspil komen nog NL uit JS. Tests:
`shop.tests_language_productkaart`, `shop.tests_services_winkelweergave`.

Lege lade (batch 46T005): kop en `Vaak gekozen` in de lege mandlade van de weergave rijen, en de
hele zin eronder uit `winkelweergave.lege_lade_tekst` (vijf zinnen met benoemde `plaats`; de
plaatsnaam blijft letterlijk). Tests: `shop.tests_language_lege_lade`,
`shop.tests_services_winkelweergave`.

Winkel-JS (batch 46T006): `CartAvailability.dagNaam` en `formatDaysTaal` geven dagnamen in de
paginataal (Intl; NL is exact `formatDays`, zonder Intl NL). Daarmee zijn de dagen na `Bestelbaar
op`, de beschikbaarheidspil en `Beschikbaar op ...` in het productpaneel niet meer gemengd. Tab
`Alles`, fototeller, toasts na toevoegen en bij een afhaallink, en de herbesteltoast (meervoud via
`ngettext`, de zin reist mee in het event `reorder-skipped`) komen uit djangojs. `formatDays`
zelf blijft NL voor de zinnen die nog niet vertaald zijn. Test:
`tests-browser/unit/winkel-js-talen.spec.js`.

Verzendregel productvenster (batch 46T007): `winkelweergave.venster_verzendregel` geeft per
leverwijze, post en afhaalplaats een hele zin met benoemde `plaats` in plaats van geplakte
zinsdelen; de plaatsnaam blijft letterlijk. Test: `shop.tests_services_winkelweergave`.

Productpaneel bovenkant en keuzes (batch 46T008): sluitknop, `Foto volgt`, `Meer over dit
product`, de pdf-zin, maling en gewicht, formaat, `Op bestelling`, extra's en de vraag om een
persoonlijke tekst. Geplakte JS-fragmenten (`beoordelingen`, `per stuk`) en het voedingsblok
volgen apart. Test: `shop.tests_language_productpaneel`.

Productpaneel rest (batch 46T009): persoonlijke tekst (label, voorbeeld, uitleg), ingrediënten,
allergenen, `excl. BTW` en de koopknop van het raster (`translate ... as` met `escapejs`, zoals
de productkaart). Het aantal beoordelingen (`ngettext`, dus "1 beoordeling") en de toeslag per
stuk zijn hele zinnen in `products-page.js`. Bedragen blijven in NL-notatie (`formatPrice`
gebruikt nl-NL); de bioregel en de voedingstabel volgen apart.

Voedingstabel (batch 46T010): kop, kolommen en de zeven rijen in de EU-termen per taal
(verordening 1169/2011, bijlage XV); waarden en eenheden ongewijzigd. Test:
`shop.tests_language_productpaneel`.

Rijen-zoeker (batch 46T011): label, plaatshouder, groepskoppen, "Bedoel je ...?", niets
gevonden en de WhatsApp-tekst als hele zinnen met benoemde placeholder (`blocktranslate asvar`
met de letterlijke placeholder; Alpine splitst of vult de zoekterm in). De knop onder de
suggesties komt als meervoud uit `winkel-zoekbalk.js` (`toonAllesTekst`). Zoekterm, product-
en categorienamen letterlijk. Tests: `shop.tests_language_rijen_zoeker` en
`tests-browser/unit/winkel-rijen-talen.spec.js`.

Rijen en aantallen (batch 46T012): aria-labels, kruimelpad en "Resultaten voor ..." in
`_rijen.html`; `WinkelRijen.aantal` en de knoppen "Bekijk alle ..." als meervoud in
`winkel-rijen.js`. De knop naast de rijtitel heeft een korte en een lange hele zin; de korte
staat alleen onder 700 px (`.winkel-rij__naar-kort`), zodat er nooit een aangeplakt "in
{categorie}" is. Tests: `shop.tests_language_rijen_zoeker` en `winkel-rijen-talen.spec.js`.

Categorievak en tip (batch 46T013): label, paneelkop en tegel "Alle producten" in
`_categorievak.html`, `huidigeCategorie`/`vakTekst` via `gettext` in `winkel-categorievak.js`,
en de tipballon (aria-labels, "Herkomst: ..."). De opgeslagen modelstandaard "Tip van de
bakker" (`BrandKit.tip_kop`) of een lege kop volgt de taal; een eigen kop blijft letterlijk,
net als "Uitverkocht" (46T004). Standaard-alt "De bakker" alleen zonder naam.

Mandzijbalk (batch 46T014): kop, botsingsmelding, lege staat en de regels in het mandje
(verwijderen, tekst met toeslag, prijs per stuk, gratis recept) en de voortgang naar gratis
verzending, als hele zinnen met benoemde placeholder (`blocktranslate asvar`, Alpine vult het
bedrag of de dagen in). Dagen bij een botsend product via `formatDaysTaal`. Bedragen volgen sinds
46C002 de paginataal. Test: `shop.tests_language_mandzijbalk`.

Mandzijbalk onderaan (batch 46T015): totaal, de vaste verzendregel (afhalen, post, bezorging,
recept) met het displaybedrag als benoemde placeholder, en de knop Afrekenen. De zin uit
`$store.verzending` (`mand-verzending.js`) volgt met de checkout (K03).

Kaartknop (46C001): in de winkelweergave breekt een lange vertaalde knoptekst ("IN DEN
WARENKORB", "AJOUTER AU PANIER") tussen woorden af op twee regels binnen dezelfde 38px; wat op
één regel past blijft één regel, NL is ongewijzigd.
In de klassieke rasterweergave (46C003) heeft de kaartknop een eigen context `kaartknop` met
FR "Au panier"; de paneelknop houdt "Ajouter au panier".

Productvenster en varianten (batch 46T016): `WinkelRijen.vensterKnop` (Niet beschikbaar,
Uitverkocht, Kies een formaat, In mandje en "In mandje · %(bedrag)s"), de boekknop ("Kies je
%(dag)s" met de dag via `formatDaysTaal`, anders "Kies je datum") en `variantStatusTekst` /
`variantPrijsregel` komen uit djangojs. "Op bestelling, 1 dagen" is nu "1 dag". Een eigen
"even op"-tekst van de bakker blijft letterlijk; de kiloprijs bevat alleen eenheden en blijft
zoals hij is. Test: `tests-browser/unit/winkel-venster-talen.spec.js`.

Bedragen (46C002, besluit van de productowner 2026-11-09): webshop en mandje tonen bedragen in de notatie
van de paginataal, alleen als weergave: EN "€1.50", DE "1,50 €", FR "1,50 €" (harde spaties, ook
als duizendtal). JS via `static/js/webshop/bedrag.js` (`WinkelBedrag.vreemd`, vaste uitkomst zonder
browser-ICU, geladen in beide webshopbases); in NL geeft die `null` en houdt elke aanroeper zijn
eigen NL-opmaak. Server via filter `bedrag` (`core_tags`), NL met duizendpunt: "€ 1.128,55" (besluit
eigenaar 3 dec 2026, NL-13a; tot dan "€ 1234,50"). Dat geldt overal waar het filter staat, dus ook in de
webshop; de NL-opmaak van de webshopscripts, mails (`mail_bedrag`) en de factuur-PDF (`pdf_bedrag`) is
eigen code en verandert niet mee. Backoffice: bedragen in templates via `bedrag` (NL-13a: de bestelling),
in een `blocktranslate` als benoemde variabele mét teken.
Backoffice-scripts (NL-23a): `BoBedrag.bedrag(waarde)` uit `static/js/backoffice/bedrag.js` (geladen in
`templates/base.html`, niet in inlogschermen, kassa of webshop) geeft letterlijk dezelfde tekst als het filter,
zonder `Intl`; nooit `toFixed(2)` voor weergave. Filter en script delen `tests-browser/unit/bo-bedrag.tabel.json`
(`core.tests_template_bedrag`, `tests-browser/unit/bo-bedrag.spec.js`): notatie wijzigen = alle drie samen.
Facturen, mails, PDF, de incassobevestiging en de vaste workshopprijs vallen erbuiten.
Tests: `core.tests_template_bedrag`, `tests-browser/unit/bedrag-talen.spec.js`.

Themaproductpagina (batch 46T017): kruimelpad, beoordelingsregel (echt meervoud: "1 beoordeling
van een klant"), zakkeuze, prijs per kg, koopknop, afhandeling, auteur en "Over dit product" in
vier talen. Productnaam en bioregel blijven letterlijk; de kennisblokken volgen in 46T018.
Test: `shop.tests_language_themaproductpagina`.

Themaproductpagina (batch 46T018): koppen van gebruik, verkooppunten, recepten, tip, herkomst,
bewaren, kenmerken, ingrediënten en "Uit hetzelfde schap" in vier talen; inhoud van de bakker
blijft tenantcontent. Test: `shop.tests_language_themaproductpagina_kennis`.

Meeltabel (batch 46T019, besluit van de productowner 2026-11-09): de T-typentabel is platformtekst. Kop, uitleg,
kolomkoppen en omschrijvingen volgen de paginataal (`t_typen_tabel` vertaalt, `T_TYPEN` zelf blijft
NL); typenamen blijven letterlijk. De kennispagina's en de drie links ernaar blijven NL met
`lang="nl"`. De tabel staat in de scrollcontainer `kennis__tabel`, zodat hij op smalle schermen
binnen de pagina blijft. Test: `shop.tests_language_meeltabel`.

Kaartprijs (batch 46T020): `kaartPrijs()` op kaart en zoeker geeft "Gratis" (context `prijs`), "Prijs op aanvraag"
en "Vanaf %(prijs)s" als hele zin uit de JS-catalogus; het bedrag blijft de notatie van 46C002. De cadeau- en
actieregel in het mandje tonen "Gratis" en "Verwijderen" in de paginataal. Test: `shop.tests_language_kaartprijs`.

Productpagina in het webshopjasje (batch 46T021): `winkel/product.html` (ADR-0016, bestel-domein) met `_zoekkop.html`
en `_kaart.html` gebruikt de msgids van de themaproductpagina (46T017); bedragen via `bedrag`, "Vanaf %(prijs)s"
als hele zin. Bioregel, productnamen en `kaart.kilo` blijven letterlijk. Test:
`shop.tests_language_productpagina_webshopjasje`.

Dagvenster (batch 46T022): `winkel-dagvenster.js` op de productpagina in het webshopjasje toont kop, uitleg,
lege staten, knoppen en aria-labels uit de JS-catalogus; datums, maandkop en weekdagkop via Intl in de paginataal
(NL woordelijk de vaste namen). Test: `shop.tests_language_dagvenster` en browser-unit `winkel-dagvenster`.

Melding en kiloprijs op de productpagina (batch 46T023): de meldingen van `winkel-product.js` als hele zinnen met
`%(naam)s`, `%(dag)s` en `%(plek)s` uit de JS-catalogus; `kaart.kilo` met het bedrag in de paginataal via `bedrag`
(NL "€ 3,75/kg", EN "€3.75/kg"), gewicht en "/kg" ongewijzigd. Test: `shop.tests_language_productpagina_melding`.

Datumbalk (batch 49T001): balklabel, conflictbanner, beperkingen per product en de naderende
besteldeadline (laatste vier uur) als hele zinnen in de paginataal; datum en maandkop via Intl (`CalendarUtils.formatDateLabelTaal`,
`calendarTitle`; NL exact de vaste namen). De maandkop volgt overal de paginataal; `formatDateLabel`
blijft NL voor zinnen die nog niet vertaald zijn. Test: `tests-browser/unit/datumkiezer-talen.spec.js`.

Verzendregel in de mand bij post (batch 49T002): vier hele zinnen per verpakking (betaald of gratis)
met het bedrag als placeholder in de notatie van de paginataal; de korte balkregel bestaat uit hele
delen naast elkaar. Een onbekende soort blijft letterlijk. Test:
`tests-browser/unit/mand-verzending-talen.spec.js`.

Bedragen in de mandjes (46C004): de eigen `formatPrice` van de mandzijbalk en de mandjesbalk
loopt via `WinkelBedrag.vreemd`, net als de rest van de webshop (46C002); NL ongewijzigd.
Test: `shop.tests_language_mandbedrag`.

Mandjesbalk en lade op de telefoon (batch 49T003): vaste teksten in de paginataal, zinnen voor
Alpine via `asvar` en `split/join`; het aantal artikelen met echt meervoud
(`CartAvailability.aantalArtikelen`). `shipping_fee_display` blijft een NL-servertekst (eigen batch).
Tests: `shop.tests_language_mandjesbalk`, `tests-browser/unit/mandjesbalk-talen.spec.js`.

Checkoutlabels (batch 49T004): de getters `stepOneLabel`, `locationLabel`, `dateLabel`,
`summaryTitle` en `fulfilmentSummaryLabel` in `checkout-boeking.js` geven het label in de
paginataal via `gettext` met NL-terugval. Test: `tests-browser/unit/checkout-labels-talen.spec.js`.

Bovenkant checkoutformulier (batch 49T005): terug-link, stap 1, afhalen/bezorgen-keuze,
afhaallocatie, afhaaldatum, tijdsblok en de begintekst onder de labels van 49T004 in de
paginataal; de voorgekozen dag via `CalendarUtils.formatDateLabelTaal` (NL gelijk).
Test: `shop.tests_language_checkout_bovenkant`.

Contactgegevens checkout (batch 49T006): veldlabels, "(optioneel)" en de factuurkeuze bij
afhalen en bezorgen in de paginataal; ingevulde gegevens blijven ongemoeid.
Test: `shop.tests_language_checkout_gegevens`.

Adres- en factuurvelden checkout (batch 49T007): factuuradres, adresregel met navraagknoppen,
postadres (postcode, huisnummer, toevoeging, straat, plaats) en de digitale gegevens in de
paginataal; placeholdervoorbeelden letterlijk. Test: `shop.tests_language_checkout_adressen`.

Samenvatting checkout (batch 49T008): regels, totalen, minimumbedrag en conflictmelding in de
paginataal; zinnen met bedrag als hele zin (`asvar`, `split/join`). De korte datum komt uit
`CalendarUtils.formatKortLabelTaal` (NL exact "za 4 okt"); "€ 0,00" volgt de bedragnotatie.
Tests: `shop.tests_language_checkout_samenvatting`, `tests-browser/unit/checkout-samenvatting-talen.spec.js`.

Veldfouten checkout (batch 49T009): de fouten voor contact, datum, locatie, tijd en bezorgadres
uit `checkout-validation.js` volgen de paginataal via de `gettext`-helper met NL-terugval; de
validatie zelf (welke velden, volgorde) is ongewijzigd. Test:
`tests-browser/unit/checkout-veldfouten-talen.spec.js`.

Factuurfouten en adresvraag (batch 49T010): factuurveldfouten en de formuliermelding
(`checkout-validation.js`), de huisnummerregels en de vraag of een gevonden adres klopt
(`checkout-adres.js`) volgen de paginataal. De adresvraag is een hele zin met `%(straat)s` en
`%(plaats)s`, ingevuld met een vervangfunctie. Test: `tests-browser/unit/checkout-factuur-adres-talen.spec.js`.

Betaalblok checkout (batch 49T011): stapkop (context `stap`), uitleg vóór betalen, nul-euro-uitleg,
geen-betaalwijze-meldingen en het vertrouwensblok volgen de paginataal. De teksten over een vaste
bestelling met incasso of op rekening blijven NL (juridisch, eigen batch met akkoord).
Test: `shop.tests_language_checkout_betaalblok`.

Tegels checkout (batch 49T012): namen en tekst onder Afhalen en Bezorgen volgen de paginataal;
`bezorgTegelTekst` gebruikt hele zinnen met `%(bedrag)s` en escapet de vertaling (x-html). Het
verzendbedrag in mandzijbalk en mandjesbalk volgt de bedragnotatie per taal (`_euro_taal`, NL
ongewijzigd). Tests: `shop.tests_language_checkout_tegels`, `checkout-tegels-talen.spec.js`.

Onderbalk checkout (batch 49T013): aantal (meervoud), verzendregel, minimumbedrag en knoptekst
komen uit getters in `checkout-drawer.js`; `CheckoutPaymentLabel` vertaalt "Kies betaalwijze",
"Bestelling plaatsen", "Betalen" en "Betaal met %(methode)s". Het label van een betaalwijze zelf
komt van de server (49T014: in de paginataal). Test: `checkout-onderbalk-talen.spec.js`.

Betaallabels en zinnen checkout (batch 49T014): `payment_method_labels` in checkout-config volgen
de requesttaal; een label van meer woorden is al een handeling, één woord krijgt "Betaal met".
Cadeauknop, toeslagzin (meervoud) en boekingsdagen ("Kies een zondag.", voegwoord `of` met context
`dagen`) volgen de paginataal. Test: `checkout-betaallabels-talen.spec.js`.

Checkoutkalender (batch 49T015): weekdagkop, "vandaag", "vol" en de herkiesmelding volgen de paginataal;
de dag in de melding komt uit `formatDateLabelTaal` (NL ongewijzigd). Test: `shop.tests_language_checkout_kalender`.

Cadeaublok checkout (batch 49T016): vraag, veld, knoppen, statusregel en hint volgen de paginataal; de
vervaldatum in de hint ook (`datumLocale` in `checkout-gift-state.js`, NL ongewijzigd). De foutmeldingen van
de cadeaucode zijn nog NL (K08). Tests: `shop.tests_language_checkout_cadeau`, `checkout-cadeau-talen.spec.js`.

Bevestigingspagina, bovenkant (batch 81T001): titel, bedankkop, ondertitel, mailhint en de kaartkoppen
"Wat heb je besteld" en "Je gegevens" volgen de taal van de bezoeker; nummer, naam en e-mailadres
zijn benoemde placeholders (ge-escaped). Test: `shop.tests_language_bevestiging_kop`.

Bevestigingspagina, gegevens en betaling (batch 81T002): labels, correctieregel en de betaalkaart bij
betalen bij afhalen volgen de taal van de bezoeker; de contantzin is per tak een hele zin (NL zonder
spatie voor de punt). Het mailonderwerp naar de bakker blijft NL. Test: `shop.tests_language_bevestiging_gegevens`.

Bevestigingspagina, tijdlijn en knoppen (batch 81T003): "Wat gebeurt er nu", de agendalink, het contactblok
en de knoppen volgen de taal van de bezoeker; "Ophalen op ..." en "Bij ..." zijn hele zinnen met de datum in
de actieve taal. Het iCal-bestand volgt in 81T004. Test: `shop.tests_language_bevestiging_tijdlijn`.

Verzendblok en agendabestand (batch 81T004): bij post staan "Versturen", de verzendzin ("We versturen %(dag)s.",
dag in de paginataal) en de PostNL-uitleg in de taal van de bezoeker; het agendabestand (`agenda.ics`) volgt
de taal van wie de link opent. Tests: `shop.tests_language_verzendblok_agenda`, `checkout-verzendzin-talen.spec.js`.

Bestelstatuspagina, bovenkant (batch 81T005): laden, foutmelding (ook de JS-fout), beoordelingsbadge, kop met
nummer, "Status:", PostNL-regel, track & trace als hele zin en het besteloverzicht volgen de paginataal; bedragen via
`WinkelBedrag.vreemd`. Statuslabels en volgstappen komen van de API en volgen apart. Test: `shop.tests_language_bestelstatus`.

Bestelstatuspagina, onderkant (batch 81T006): afhaalregel als hele zin met de datum in de paginataal (`Intl`,
`en-GB`; NL de vaste namen), bezorgregel, herroepknop (begrippenlijst), bedenktijdmelding, slotregel en knoppen.

Betaalkeuze, mandjelade en cadeaumeldingen (batch 49T017): betaalkeuze en lade in `_sticky_bar.html` volgen de paginataal;
`GiftQuoteError` en `gift_input_errors` vertalen de NL-constanten naar de actieve taal, `reason` blijft gelijk. Lange
betaalknoptekst breekt op twee regels. Tests: `gifts.tests_language_cadeaufouten`, `checkout-cadeau-talen.spec.js`.

Statuswoord en volgstappen (batch 81T007): `klant_statuslabel` en `volgstappen` in de actieve taal; deadline als hele
zin via `moment_tekst_taal` (`moment_tekst` blijft NL voor mails); codes en sleutels gelijk. Test: `shop.tests_language_statuslabels`.

Betaling niet gelukt (batch 81T008): `payment_failed.html` (geweigerd, geannuleerd, verlopen, nooit betaald, dag voorbij)
volgt de paginataal; ordernummer als "Bestelling %(nummer)s" met `#`. Test: `shop.tests_language_betaling_mislukt`.

Opnieuw betalen (batch 81T009): meldingen van `payment_retry`, de doorstuurpagina (`payment_redirect.html`, ook gebruikt
door factuur en vaste bestelling) en "Iets aanpassen" volgen de paginataal. Tests: `shop.tests_language_betaalteksten`,
`open-order-pagina.spec.js`.

Factuur betalen (batch 81T010): `invoice_pay.html` in de documenttaal van de factuur (`invoice.language`); bedrag via
`bedrag`, vervaldatum in die taal. Test: `shop.tests_language_factuur_betalen`.

Factuur doorsturen (batch 81T011): paginatitel, doorstuurpagina, koersregel en foutmeldingen van `invoice_pay`
volgen de factuurtaal; de doorstuurpagina van de machtiging (`recurring_confirm`) en "Wat is Bitcoin?" de
paginataal. Test: `shop.tests_language_factuur_doorsturen`.

Mailstap op de bevestigingspagina (batch 81T012, K04): "Nog één stap" bij een vaste bestelling als gast
(`_confirmation_mail_step.html`) in de paginataal, met het ingevoerde e-mailadres in de zin; dag en uiterste moment
uit `shop/services/confirmation_recurring.py` volgen de taal (NL ongewijzigd). Test:
`shop.tests_language_bevestiging_mailstap`.

Betaling niet afgerond (batch 81T013, K04): `payment_abandoned.html` (tabtitel, kop, uitleg, knoppen),
`order_not_found.html` (onbekende volglink), de bitcoinregel in de betaalkeuze (`_bitcoin_trust.html`) en "Tekst:" bij
een persoonlijke tekst op de bevestiging in de paginataal. Test: `shop.tests_language_betaling_niet_afgerond`.

Bedankpagina na een beoordeling (batch 81T014, K04/K10): `review_thank_you.html` en de klachtvraag uit `KLACHT_COPY`
(`api/views/webshop_status.py`, `gettext_noop`, vertaald bij het renderen) in de paginataal; de melding aan de bakker
blijft NL (M-reeks). Test: `orders.tests_language_beoordeling`.

Ophaalpunt, taplijst (batch 49T035, K10): `selfservice_pickup.html` in de paginataal; tegel- en stepperlabels als hele
zinnen met `%(naam)s`, in de browser ingevuld. "Ophaalpunt" volgt de begrippenlijst als afhaallocatie met
zelfbediening ("Self-service collection point"). Test: `shop.tests_language_ophaalpunt`.

Ophaalpunt en contact (batch 49T036, K10): toast en afrekenfout van `selfservice_pickup.js` (lokale `gettext`), de
serverfout bij een mislukte Mollie-start, de placeholders van het contactformulier (`gettext_lazy`) en de bevestiging
na versturen in de paginataal. Test: `shop.tests_language_ophaalpunt_contact`.

Boeking (batch 49T037, K10): boeklink `boek.html` (klaarzetten en onbekende boeking), de melding "Een workshop boek je
los" (kop, sluit- en terugknop) en de personenkeuze op de afrekenpagina (meervoud "%(aantal)s persoon") in de
paginataal. Test: `shop.tests_language_boeking`.

Melding bij een losse boeking (batch 49T038, K10): uitleg en knoplabel van `boekingLos` (`boeking-los.js`) via een
lokale `gettext`, zonder catalogus NL. Tests: browser-unit `boeking-los.spec.js`, `shop.tests_language_boeking`.

Cadeaupagina's, ongeldige link en nieuwsbriefafmelding (batch 49T039, K08): tabtitel en link van `gifts/base.html`,
`gifts/invalid.html` en de afmeldpagina (`newsletter_unsubscribe.html`: formulier, afgemeld, ongeldig) in de
paginataal. "Berichten over het erf" is woordelijk vertaald (vraag aan de productowner: platformtekst noemt het erf van één
bakkerij). Test: `gifts.tests_language_cadeau_afmelden`.

Afmeldpagina met één klik (batch 49T051, K08, 20 nov 2026): de herbouwde `newsletter_unsubscribe.html` (start,
bezig, afgemeld, weer aangemeld, ongeldig, fout; zie `afmelden-een-klik.md`) in de paginataal. Vijf teksten van het
oude formulier (met vinkje en "het erf") vervallen uit 49T039. Test: `gifts.tests_language_cadeau_afmelden`.

Doorgeefpagina van het cadeau, deel 1 (batch 49T040, K08): tabtitel, foto-alt, kicker, de voorbeeldstap en de
staten na het doorgeven in de paginataal, met voornaam en adres als plaatshouder in hele zinnen. Formulier en
meldingen volgen. Test: `gifts.tests_language_cadeau_doorgeven`.

Doorgeefformulier (batch 49T041, K08): kop, uitleg, labels, knop en notitie van `share.html` in de paginataal, met
de weigering uit `participant.py` (`gettext`) en "Bevestig het doorgeven." uit de serializer (`gettext_lazy`). De
doorgeefpagina is daarmee af. Test: `gifts.tests_language_cadeau_doorgeven_formulier`.

Cadeau-aanmelding, toestemming (batch 49T043, K08, juridisch, besluit productowner 2026-11-18, 1a): de zin bij het vinkje
(`newsletter_text`), de antwoorden na aanmelden en opnieuw sturen, de storingsmelding en de serializerfouten in de
paginataal. Elke taal een eigen versie (`NEWSLETTER_TEXT_VERSIONS`: NL `hlw-gift-v1` ongewijzigd, EN/DE/FR
`hlw-gift-<taal>-2026-11-18`); het bewijs (`NewsletterConsent.text_version` en de historie) is de versie van de taal
waarin de zin getoond is, NL zonder vertaling. De klik in de bevestigmail bevestigt de versie van de aanmelding.
`shown_newsletter_text` leest taal en zin bij een versie terug. Test: `gifts.tests_services_signup_language`.

Aanmeldpagina van het cadeau (batch 49T044, K08): kop, uitleg, foutkop, labels, keuze, knoppen en link van
`signup.html` (aanmelden en opnieuw sturen) in de paginataal, de productnaam als plaatshouder. "Het hele erf" is
woordelijk vertaald (farm, Hof, ferme). Test: `gifts.tests_language_cadeau_aanmeldpagina`.

Bedankpagina van de cadeau-aanmelding, deel 1 (batch 49T045, K08): tabtitel en de staten noscript, bezig, klaar en
de extra klik van `signup_confirmed.html` in de paginataal, met de naam van de bakkerij als plaatshouder. De extra
klik krijgt geen eigen toestemmingsversie: het bewijs blijft de versie van de aanmelding (49T043). Test:
`gifts.tests_language_cadeau_bedankpagina`.

Bedankpagina van de cadeau-aanmelding, deel 2 (batch 49T046, K08): de staten ongeldig, eerder afgemeld, op en fout in
de paginataal; de contactzin met en zonder mailadres van de bakkerij als hele zin. De bedankpagina is daarmee af.
Test: `gifts.tests_language_cadeau_bedankpagina`.

Checkoutfouten over de betaalwijze (batch 49T047, K03, vondst COMMIT_90): "Betaalwijze '%(methode)s' is niet
beschikbaar.", de 403 op rekening (vangnet) en "Online betalen is voor deze winkel nog niet ingesteld." in
`checkout_payment_validation.py` in de taal van de aanvraag; de methode blijft letterlijk. Test:
`orders.tests_language_checkoutfout_betaalwijze`.

Toegangsfouten van de cadeauroutes (batch 49T048, K08, vondst COMMIT_90): de negen JSON-`detail`-zinnen van
`gifts/http_security.py` (onder meer de 403 "De cadeaucampagne is niet beschikbaar.") in de taal van de aanvraag. Bij
`Throttled` plakt DRF zijn eigen wachtzin erachter. Test: `gifts.tests_language_cadeau_toegangsfouten`.

Keuzelijst afhaallocatie op een smalle telefoon (fix 49T049, K03, vondst COMMIT_90): onder 401 px loopt
`.location-select` in EN/DE/FR (`:not(:lang(nl))`) 8 px in de binnenrand van het blok, zodat "Choisissez un point de
retrait" heel blijft; NL pixelgelijk. Test: browser-unit `checkout-afhaalkeuze-smal.spec.js`.

Laatste klantresten (batch 49T050, K03/K02, besluit productowner 2026-11-19 1a): de prijs per stuk in de mandjelade
(`stukPrijs` in `checkout-drawer.js`, djangojs `%(prijs)s/stuk`) en de soort locatie op de afhaaltegel (context
`locatietype`, met `escapejs` in de Alpine-uitdrukking) in de paginataal. FR "aujourd’hui" in het kalendervakje is
onder 481 px 6 px zonder spatiëring en breekt zo nodig binnen het vakje af; NL, EN, DE en desktop ongewijzigd. Tests:
`shop.tests_language_klantresten`, browser-unit `bestelstart-vandaag-smal.spec.js` en `checkout-onderbalk-talen.spec.js`.

Aanspreekvorm en begrippen (90C001, besluit productowner 2026-11-17): FR spreekt de klant overal met "vous" aan (de
tu-vormen zaten alleen in reserveren voor vandaag), EN noemt het winkelmandje "Basket". Bewaking op de catalogus
(backoffice- en kassabronnen overgeslagen) en de reserveerpagina in het Frans: `shop.tests_language_aanspreekvorm`.

Nederlands "je" (90C002, besluit productowner 2026-11-17): factuur-, credit- en herinneringsmails, de afmeldpagina van
bestelherinneringen, "Je gegevens zijn opgeslagen." en de terugbetaalzin op de factuur-PDF spreken de klant met "je"
aan; de NL-brontekst is daarvoor bewust gewijzigd. De Turnstile-privacyzin (juridisch) blijft "u". Bewaking op
klanttemplates en NL-msgids in `shop.tests_language_aanspreekvorm`.

Bloemkiezer, bediening (batch 46T024, K14, besluit productowner 2026-11-17, 1a): knopje, venster (eyebrow, titel,
sluitknop, "Meer weten?"), kop "Recepten", "vanaf %(prijs)s" en de laad- en foutmelding van `bloemkiezer.js` in de
paginataal. Het advies uit `KEUZES`, "Waarom:", de wij-zinnen, de lege stand, keuzenamen en kennislinks blijven NL
met `lang="nl"` (eigen inhoud van de bakkerij). Test: `shop.tests_language_bloemkiezer`.

Bloemkiezer, themapagina's (batch 46T025, K14): kruimelpad, eyebrow, titel van het overzicht, "Geschreven door …" en
"Iets anders bakken?" in de paginataal; vraag, keuzetegels, chips, wij-intro en kennislinks NL met `lang="nl"`.
`<title>`, meta en JSON-LD blijven NL (SEO, 2a). Test: `shop.tests_language_bloemkiezer`.

Winkeloverzicht en categoriepagina in het webshopjasje (batch 46T026, K02): kruimelpad, kop, de schuifrijknop als
twee hele zinnen (kort en lang, dezelfde msgids als `winkel-rijen.js`), aantal producten met meervoud, paginering
"Pagina %(nummer)s van %(totaal)s" en lege staat in de paginataal; categorie- en productnamen letterlijk. De
verkooppuntenpagina wacht op de wij-vormvraag. Test: `shop.tests_language_winkeloverzicht`.

Winkelpagina's en zoekbalk van het website-thema (batch 46T027, K02): thema-overzicht, -categorie en -kaart met de
msgids van 46T026 plus "Alles in %(categorie)s"; zoekbalk (placeholder, label) en de suggesties van
`winkel-zoeksuggesties.js` via de JS-catalogus, met "Bedoel je %(woord)s?" als hele zin rond het vette woord.
Test: `shop.tests_language_winkel_thema`.

Oogstblok onder de productpagina (batch 46T028, K02): kop "Vragen over dit product", "Oogst %(jaar)s, gemeten",
kolomkoppen en "Bron:" in de paginataal; `bron_regel` geeft vier hele zinnen (met of zonder lab en partij) in de
actieve taal, op de oogstpagina (eigen inhoud) onder `override("nl")`. Kennisvragen en de oogstlink blijven NL met
`lang="nl"`. Test: `shop.tests_language_oogstblok`.

Keuringsblok (batch 46T029, K02): kop, "Gecontroleerd door %(orgaan)s.", certificaat en laatste inspectie als hele
zinnen met de datum in de paginataal; de bioregel blijft letterlijk. In het productpaneel het terugval-aria-label en
"Alles over dit product"; "extra" in de datumbalk via de kalendermsgid. Test: `shop.tests_language_keuringsblok`.

Eerder besteld en laadfouten (batch 46T030, K02): knop, kop en link van `_eerder_besteld.html` in de paginataal;
subregel ("%(aantal)s keer besteld", meervoud) en het label van het plusje (`plusLabel`, bestaande msgid) uit de
JS-catalogus; de laadfout en "Kies een formaat" van `products-page.js` ook. Test: `shop.tests_language_eerder_besteld`.

Checkouttitel (batch 49T018): `<title>` "Afrekenen - %(bakkerij)s" en de Open Graph-titel volgen de paginataal;
het scheidingsteken is "-" zoals in andere webshoptitels. Test: `shop.tests_language_checkout_titel`.

Actiecode en cadeaumeldingen (batch 49T019): het actiecodeveld (`_promo.html`), de browsermeldingen van
`checkout-promo-state.js` en de GIFT-meldingen bij het plaatsen volgen de paginataal; de constanten blijven NL.
De servermeldingen van de actiecode volgen apart. Tests: `gifts.tests_language_actiecode_cadeau`,
`checkout-promo-talen.spec.js`.

Servermeldingen actiecode (batch 49T020): de twaalf meldingen in `promotions/services/` (quote, verzilveren,
checkoutregels) zijn `gettext_noop`-bron en worden vertaald bij het melden; `PromoError` vertaalt in zijn
constructor. De drempelzin is een hele zin met `%(verschil)s`, `%(product)s` en `%(drempel)s`, bedragen per
taal (46C002) zonder ",00" bij hele euro's; NL woordelijk gelijk. Test: `promotions.tests_language_actiecode_meldingen`.

Menutitel assortiment (batch 49T021): de systeempagina "assortiment" heeft bij elke tenant de opgeslagen titel
"Assortiment". Precies die standaardtitel volgt in het menu de taal (Products, Sortiment, Produits), zoals
"Uitverkocht"; een eigen titel of eigen vertaling van de bakker blijft. Test: `pages.tests_language_menu_assortiment`.

Startpagina bestellen (batch 49T022): `/bestellen/start/` toont welkomstregel, inloglink, kalenderkoppen, knop,
deurregel, FAQ-kop en inlogvenster in de paginataal. De tweede welkomstregel volgt alleen de taal als hij
precies de standaard `STANDAARD_WELKOM_REGEL2` is; een eigen regel van de bakker blijft letterlijk. Test:
`shop.tests_language_bestelstart`. Groet (`Hoi %(naam)s!` als hele zin), kop van de afhaallocatie en de
terugvalmeldingen van het inlogvenster in `order-landing.js` via de JS-catalogus (49T023); zonder catalogus NL.
Test: `shop.tests_language_bestelstart_js`.

Bestelstart resten (batch 49T024): "extra" in de checkoutkalender, de paginatitel "Online bestellen" en de
cadeaumelding op de startpagina (`_gift_landing.html`, `_gift_notice.html`) in de paginataal; de meta-omschrijving
blijft NL (SEO). FR noemt bakspullen overal "articles de pâtisserie". Test: `shop.tests_language_bestelstart_rest`.

Actielink (batch 49T025): de banner van `?code=X` (`_promo_link_notice.html`) toont al zijn staten in de paginataal;
de code blijft via `x-text` ingevuld, de zinnen eromheen zijn hele zinnen met `%(code)s` (`strong_delen`,
`split/join`). Test: `shop.tests_language_actielink`.

Doorstuur- en bedankstaat (batch 49T026): na "Bestelling plaatsen" tonen de doorstuurstaat en de bedankstaat
(`checkout/_success_states.html`) hun vaste tekst in de paginataal; servermelding en ordernummer blijven dynamisch.
De demoblokken (mailvangst en brug naar de backoffice) blijven NL tot een besluit. Test:
`shop.tests_language_checkout_resultaat`.

Veldlabels van het checkoutantwoord (batch 49T027): bij een veldfout van de server toont `checkout-submit-result.js`
"Label: fout" met het label uit de JS-catalogus en het scheidingsteken als hele zin `%(veld)s: %(melding)s` (FR met
spatie voor de dubbele punt); de terugvalmelding ook. Zonder catalogus NL. Test:
`shop.tests_language_checkout_veldlabels`.

Kaart bij de dag (batch 49T028): de checkoutkaart als het mandje niet op de gekozen dag past
(`checkout-uitverkocht.js`, `_uitverkocht_kaart.html`) zegt wat er op is, stelt een dag voor en biedt "Maak er … van"
en "Haal … uit je mandje" als hele zinnen in de paginataal; de dag via Intl, productnamen letterlijk. Test:
`shop.tests_language_uitverkocht_kaart`, browser-unit `checkout-uitverkocht`.

Melding na een dagwissel (batch 49T029): de melding boven het mandje (`mandje-gekort.js`, `_mandje_gekort.html`) en
"Toch liever …" als hele zinnen in de paginataal, de dag via Intl; zonder dag een eigen zin met "deze dag". FR van
"Kies een andere dag" (HF01T001) nu in de vous-vorm. Test: `shop.tests_language_mandje_gekort`, browser-unit
`mandje-gekort`.

Redenen in de kalender (batch 49T030): de title van een rode dag ("Krentenbol: alleen op zaterdag", "… te bestellen
vanaf …"), "Gesloten" en "Extra open: 08:00-13:00" (`cart-availability.js`, `calendar-utils.js`) en de terugvalnamen
"Product" en "Cadeau" in de paginataal; een sluitingsreden van de bakker blijft letterlijk. De kassa laadt geen
JS-catalogus en blijft NL. Test: `shop.tests_language_beschikbaarheid_redenen`.

Bestelfouten adres, mand en tijdsblok (batch 49T031): de klantfouten van `OrderCreateSerializer`
(`api/serializers/webshop_order.py`: huisnummer, toevoeging, adres te lang, alleen-kassa-product, optie buiten de
prijscategorie, persoonlijke tekst, tijdsblok) in de taal van het verzoek; "Maximum is … tekens" met echt meervoud.
Interne teksten (gemanipuleerd verzoek, Engelse ontwikkelaarsmeldingen, `help_text`) blijven zoals ze zijn. Test:
`shop.tests_language_bestelfouten_adres`.

Ritme en incasso bij de checkout (batch 49T032): de ritmefouten van `recurring_intent` en de weigeringen voor een
vaste bestelling met incasso (`orders/services/webshop_checkout_guest.py`: zonder account, iDEAL, bakkerij, € 0,
afhalen of bitcoin) in de taal van het verzoek. De constanten blijven NL (`gettext_noop`); de weigerfuncties vertalen
bij het teruggeven. De toestemmingszin blijft NL. Test: `shop.tests_language_ritme_gastincasso`.

Resten van mand en checkout (batch 49T033): de melding als de server niet antwoordt
(`CheckoutSubmitResult.onbekendMessage`), de uitlegwolk bij het mandje (`mandje-uitleg.js`), de straatfout bij post, het
upsellblok, de postcodefout van `/api/postcode/` en de paginatitel "Assortiment" in de paginataal; de
meta-omschrijving blijft NL (SEO). Test: `shop.tests_language_checkout_resten`.

Checkoutservice (batch 49T034): de klantmeldingen van `orders/services/webshop_checkout.py` (winkel nog niet open,
afhaaldatum weg, alleen-kassa-product, alleen afhalen bij herhalen, betaling niet gestart) en het alt "Creditcard" in
de taal van het verzoek; interne meldingen blijven. Test: `shop.tests_language_checkout_service`.

Factuur-PDF kop en notatie (batch 65T001, D01): binnen `documenttaal(invoice)` staan titel, nummer, datums,
order, correctie en reden van factuur en creditfactuur in de documenttaal, in beide renderers. Datums en
bedragen op de hele PDF via `orders/pdf/taal.py` (NL ongewijzigd "€ 1234,50" en "15/03/2026"; EN "€1,234.50";
DE "1.234,50 €" en "15.03.2026"; FR "1 234,50 €"). Test: `orders.tests_language_factuur_pdf`.

Factuur-PDF tabel en prijsopbouw (batch 65T002, D01): kolomkoppen van de platte, gegroepeerde en compacte
producttabel, bestellingskop, subtotaal, aantal producten (meervoud) en de prijsopbouw in de documenttaal, in
beide renderers; gespatieerde kopjes via `spatieer()`. NL tekst- en pixelgelijk.

Factuur-PDF betaalsectie (batch 65T003, D01): kop "Betalen" (context kopje), betaaltermijn als hele zin met de
datum als placeholder, de overmaakkaart en de QR-onderschriften, en het terugbetalingspaneel van de
creditfactuur in de documenttaal. Korte labels in de smalle kolom (EN Payee, DE Empfänger/Betreff).

Factuur-PDF footer, bedrijfsblok en betaalblok (batch 65T004, D01): "KvK: %(nummer)s" en "BTW: %(nummer)s" in de
footer (zelfde woorden als de webshopfooter: Chamber of Commerce/Handelsregister/Registre du commerce,
VAT/USt-IdNr./TVA; IBAN blijft), "Tel:" en "Email:" in het bedrijfsblok, het label CONTACT, "Niet van
toepassing" bij een ontbrekend factuuradres en de labels van het betaalblok. Het adresblok en het bedrijfsblok
van de pakbon blijven NL: contactlabel en lege-adrestekst zijn parameters die alleen de factuur vertaald
meegeeft. Labels en waarden in het betaalblok worden ge-escaped (`betaalblok_cellen`).

Factuur betaalstatus en betaalwijze (batch 65T005, D01): `invoice_context.py` vult de labels van het betaalblok
in de documenttaal (statussen met context `betaalstatus`: Betaald, Open, Te voldoen, Onbekend; betaalwijzen
Online betaling, Contant/pin, Op rekening, Nog niet betaald). Betaalgedrag leest alleen `payment_is_paid`. De
Mollie-methode van een geslaagde betaling ("Ideal") blijft zoals hij was. Daarmee is D01 voor de factuur-PDF af.

Mailbasis (batch 73T001): vaste mailteksten staan binnen `{% mailtaal %}` (`notifications/templatetags/mail_taal.py`)
en renderen in de presentatietaal van de mail; `<html lang>` via `{% mail_lang %}`. Buiten een vastgelegde mailtaal
blijft het NL, ook in een EN-request. Footerreden, automatisch bericht, afmelden/voorkeuren, betaalkader, FAQ-kop,
prijsregels en groet zijn gemarkeerd; de mail aan de bakker blijft NL. Test: `notifications.tests_language_mailbasis`.

Mailregels (batch 73T002): contact-, betaal- en gegevensregels die de mailcontext in Python opbouwt
(`notifications/context/_helpers.py`) draaien via `_in_mailtaal` in de presentatietaal van de mail; "Voldaan
via %(methode)s" is een hele zin. Test: `notifications.tests_language_mailregels`.

Afhaal- en bezorgblok (batch 73T003): labels van `_pickup_block.html` en `_delivery_block.html` staan als
`{% translate ... as %}` in één `{% mailtaal %}` bovenaan het blok. Het tijdsblok is een hele zin uit Python
("Tussen %(start)s en %(eind)s"; zonder blok meer "Vanaf %(start)s") en
`_format_date` geeft de korte datum van de presentatietaal (NL 08-06-2026, DE 08.06.2026, EN/FR 08/06/2026).
Test: `notifications.tests_language_afhaalblok`.

Wijzigdeadline (batch 73T004): de mailcontext geeft `cutoff` (dagen, tijd, bezorgen) en
`emails/components/_wijzig_deadline.html` maakt er hele zinnen van (meervoud via `blocktranslate count`); de
bevestigingsmail afhalen en bezorgen gebruikt hem; sinds 73T005 ook de wijzigingsmail en de op-rekeningbevestiging,
en `_get_cutoff_text` is weg. Het activatieblok van een vaste bestelling als gast staat in de mailtaal; de waarden
erin (intro, ritme, deadline) volgen met C03. Test: `notifications.tests_language_wijzigdeadline`.

Openingstijden in de mail (batch 73T006): vrije tekst uit de vertalingen van de bakkerij in de mailtaal
(gedeelde leeskern), anders NL met `lang="nl"`; een rooster geeft de dagafkortingen in de actieve taal
(`formatted_opening_hours`, ook webshopfooter, homepage en locatie-API; NL ongewijzigd).
Test: `notifications.tests_language_openingstijden_mail`.

Bevestigingsmail afhalen (batch 77T001, C02): `build_order_confirmation_context` draait onder `_in_mailtaal`
(onderwerp en helpers in de mailtaal); preheader, banner, kop, intro, contant- en factuurzin en knoppen van
`order_confirmed_pickup.html` staan per blok in een `{% mailtaal %}`-kop. Batch 77T002 doet hetzelfde voor
`order_confirmed_delivery.html`, de accountknop en de kaartkoppen ("Je bestelling", "Jouw gegevens") in de gedeelde
componenten. Test: `notifications.tests_language_bevestigingsmail`.

Bevestigingsmail bij post (77T003): `order_confirmed_post.html` met de inleiding als vier hele zinnen
(met of zonder verzenddag, pakket of brievenbuspakje), de verzendstappen met context `verzendstap` en de
track-en-trace-zin in de mailtaal. De preheader heeft context `preheader` zodat de webshopzin
"We versturen %(dag)s." met punt los blijft. Test: `notifications.tests_language_verzendmail`.

Bevestiging op rekening (77T004): `order_confirmation_on_account.html` per blok in de mailtaal, de
termijnregel als hele zin met meervoud; `build_order_on_account_context` draait met `@_in_mailtaal`, dus onderwerp
en preheader volgen de mailtaal. De directe route in `accounts.services` blijft NL. Test:
`notifications.tests_language_op_rekening`.

Bedragen in klantmails (77T005): filter `mailbedrag` (`notifications/templatetags/mail_taal.py`) zet het
euroteken en de duizendtallen in de mailtaal zoals de webshopfilter `bedrag`: EN "€1,234.50", DE "1.234,50 €",
FR "1 234,50 €". NL houdt per plek zijn vorm. In `_price_breakdown` en `_product_rows` en in het betaalverzoek
(onderwerp en knop via `betaalverzoek_teksten`). Test: `notifications.tests_language_mailbedrag`.

FAQ-tip in klantmails (77T006): `get_random_faq_tip` leest de FAQ-vertalingen van de bakkerij via de gedeelde
leeskern in de presentatietaal; bij een verouderde of ontbrekende vertaling de NL-tekst met `lang="nl"`. NL zonder
extra query. Test: `notifications.tests_language_faq_tip`.

Annuleringsmail (77T007): `order_cancelled.html` en het onderwerp volgen de presentatietaal, ook het
terugbetaalde bedrag per taal (`mailbedrag`, NL-vorm `euro_spatie` "&euro; 1234,50"). De directe route
`send_order_cancelled` heeft geen vastgelegde context en blijft NL. Test: `notifications.tests_language_annuleringsmail`.

Directe ordermails (74C001): `_send_customer_email` en `send_payment_received_on_account` leggen per verzending een
context vast in de taal van de order (`directe_ordermailcontext`, event `<soort>-direct:<order>:<uuid>`) en bouwen
onderwerp, context en HTML in die taal, zoals de queue; daarmee volgen ook de directe annuleringsmail en de
gewijzigde-afhaaldatummail de ordertaal. Uitrol uit bij een niet-NL-order of een weigering: NL zoals vroeger.
Test: `notifications.tests_services_directe_ordermail_taal`.

Betaling ontvangen op rekening (77T009): `payment_received_on_account.html` en het onderwerp volgen de mailtaal
(alleen directe route, ordertaal via 74C001); bedrag per taal (`mailbedrag:"entiteit"`, NL "&euro;1234,50").
Test: `notifications.tests_language_betaling_ontvangen`.

Wijzigingsmail (77T010): `order_modified.html` volgt de mailtaal op beide routes; de queuebouwer
(`order_lifecycle`, "Je wijziging is verwerkt, %(naam)s!") en de directe bouwer (`order_changes`, "Je bestelling is
aangepast") houden hun eigen onderwerp. Test: `notifications.tests_language_wijzigingsmail`.

Gewijzigde afhaaldatum, bezorgdatum en afhaallocatie (77T011): `pickup_date_changed.html` en
`pickup_location_changed.html` in hele zinnen per soort, met en zonder oude waarde; geen gelijmd `datum_label` meer.
Locatienamen blijven eigen inhoud. Test: `notifications.tests_language_afhaaldatum_mail`.

Betaling mislukt en checkoutherinnering (77T012): `payment_failed.html` (directe route en queue) en
`checkout_reminder.html` in de mailtaal; onderwerp met de emoji los van de zin. Test: `notifications.tests_language_betaling_mislukt`.

Betaalherinnering en bakherinnering (77T013): `payment_reminder.html` en `baking_reminder.html` in de mailtaal,
alleen via de directe route. Test: `notifications.tests_language_herinneringen`.

Google-reviewverzoek en contactkop (77T014): `review_request_google.html` in de mailtaal; de standaardkop van
`_contact_block.html` ("Vragen over je bestelling?") en de reviewkop volgen de mailtaal, een meegegeven kop wint.
Test: `notifications.tests_language_reviewverzoek`.

Beoordelingsmail (77T015): `review_request_rating.html` en het onderwerp in hele zinnen met de productnaam als
placeholder; de productnaam blijft eigen inhoud, het woord voor een order zonder product volgt de mailtaal.
Test: `notifications.tests_language_beoordelingsmail`.

Aanvraag vervallen en ingetrokken (78T001, eerste batch van C03): `recurring_mandate_expired.html`,
`recurring_mandate_withdrawn.html` en hun onderwerp en preheader (`build_recurring_mandate_ended_context`) volgen de
mailtaal van de vaste bestelling (COMMIT_78C001). Test: `notifications.tests_language_machtiging_beeindigd`.

Vervalt een keer door sluiting (78T002): `recurring_order_cancelled_by_closure.html`, onderwerp, preheader en de
standaardzin "We zijn die dag gesloten." (gettext_noop) volgen de mailtaal; de datums staan voluit in die taal. Een
sluitingsbericht van de bakkerij blijft eigen inhoud. Test: `notifications.tests_language_sluiting_vervalt`.

Schuift op door sluiting (78T003): `recurring_closure_shifted.html`, onderwerp, preheader, datums en de zin over
vervallen eenmalige aanpassingen volgen de mailtaal. `vervallen_zin(dagen, taal)` staat zonder taal op NL; de pauze- en
wijzigmail geven nog geen taal mee. Test: `notifications.tests_language_sluiting_verschuift`.

Niet gestart, gast (78T004): `recurring_activation_not_started.html`, onderwerp, preheader en de weekdag van de losse
bestelling volgen de taal van de bronorder. Herinnering en staat-aan zijn nog NL. Test:
`notifications.tests_language_activatie_niet_gestart`.

Kaart vaste bestelling (78T005): `_recurring_card.html` toont kop, ritme, periode, "Prijs op aanvraag" en bedragen in
de mailtaal. `MandateOverview` draagt `frequency` en `weekdagen`; `notifications/context/kaart_taal.py` maakt daar de
koppen van. De NL-labels blijven de waarheid voor pagina en bewijs; `kaart_ritme_label` blijft NL voor de mailzinnen die
nog volgen. Test: `notifications.tests_language_kaart_vaste_bestelling`.

Staat aan, gast (78T006): `recurring_activation_done.html` volgt de taal van de bronorder. `activation_summary` geeft
ritmezin, deadline (`deadline_text(moment, taal)`) en betaalritme (`factuurritme_taal`) in de mailtaal, ook voor het
activatieblok in de orderbevestiging. `factuurritme` en de deadline op de bevestigingspagina blijven NL. Test:
`notifications.tests_language_activatie_staat_aan`.

Herinnering, gast (78T007): `recurring_activation_reminder.html`, onderwerp en preheader volgen de mailtaal.
`activation_cta`, de intro en het onderwerp van het activatieblok gaan via gettext; `build_activation_block` draait
`_in_mailtaal`. Test: `notifications.tests_language_activatie_herinnering`.

Aangemaakt (78T008): `recurring_schedule_created.html` volgt de mailtaal. `kaart_taal.ritme_zin` zet het ritme
midden in een zin (NL exact `|lower`, andere talen houden de hoofdletter van de dag) en `datum_voluit` de eerste
datum; via `_recurring_card_context` geldt die datum ook voor het afhaal- en bezorgblok van alle mails met de kaart.
Test: `notifications.tests_language_ingepland`.

Machtigingsaanvraag (78T009): `recurring_mandate_request.html`, onderwerp en preheader volgen de mailtaal; geen
toestemmingszin in deze mail. Test: `notifications.tests_language_machtiging_aanvraag`.

Eenmalig extra (78T010): `recurring_extra_added.html` volgt de mailtaal; afhaaldag via `datum_voluit`, bedrag via
`mailbedrag`, het ritme na de dubbele punt als `extra_ritme`. Test: `notifications.tests_language_extra_erbij`.

Gestopt (78T011): `recurring_schedule_stopped.html` volgt de mailtaal; de bestellingen die nog doorgaan als hele zin
met de korte dag via `_dag_kort_taal`. Test: `notifications.tests_language_gestopt`.

Gepauzeerd of overgeslagen (78T012): `auto_recurring_paused.html` volgt de mailtaal; hervatdatum via `datum_voluit`,
overgeslagen dag via `dag_datum_taal`, `vervallen_zin` in de presentatietaal. Test: `notifications.tests_language_gepauzeerd`.

Eenmalig aangepast (78T013): `recurring_order_adjusted.html` volgt de mailtaal met vier hele zinnen (erbij/eraf, met en
zonder bedrag); bedrag via `mail_bedrag`, dag via `dag_datum_taal`. Test: `notifications.tests_language_eenmalig_aangepast`.

Bevestigd, kern (78T014): `recurring_mandate_confirmed.html` toont ritme, eerste dag, factuurzin, wachtwoordlink en
footerreden in de mailtaal; het hulpdeel "Je regelt het verder zelf" is nog NL. Test: `notifications.tests_language_machtiging_bevestigd`.

Klaar-voor-afhalenmail (77T008): `ready_for_pickup.html` en het onderwerp volgen de presentatietaal; de emoji's in
het onderwerp staan los van de vertaalde zin. Test: `notifications.tests_language_klaarmail`.

Registratie (COMMIT_29): de aanvraag van een account zonder bestelling neemt de gasttaal mee
in het getekende activatietoken (zelfde salt, scope, 24 uur en tenantcheck), maar alleen als
die taal vrijgegeven is en afwijkt van de bakkerijtaal. Activeren op een ander apparaat zonder
taalcookie zet die taal dus toch in het profiel. De taal landt uitsluitend op een klantrecord
dat bij het activeren nieuw ontstaat en wordt dan opnieuw tegen de vrijgave getoetst; een
bestaand record (bijvoorbeeld van eerdere gastbestellingen) wordt nooit op alleen het
e-mailadres gewijzigd. Oude tokens zonder taal en ongeldige talen geven een lege voorkeur, dus
de bakkerijtaal. Na het inloggen leest de webshop de opgeslagen voorkeur. Het activeerformulier
zelf rendert in de taal van het apparaat waarop de link opengaat. Tests:
`accounts.tests_signup_language`.

Contract voor voorbereide inhoud (COMMIT_30): `core/translation_content.py` legt vast welke
eigen tekstvelden een vertaling mogen krijgen (allowlist per objectsoort in code, voor product
`short_description` en `description`; latere specs breiden uit) en hoe een aangeleverde
vertaling wordt gecontroleerd. De bronhash is SHA-256 over objectsoort, veld en de canonieke
NL-brontekst (NFC, regeleinden als `\n`, buitenste witruimte weg; HTML-velden eerst door
`sanitize_html`). Alleen de tekst telt mee, dus een prijs- of voorraadwijziging laat een vertaling
geldig. Een vertaling wordt geweigerd bij een onbekend veld, NL of een niet-ondersteunde taal,
een versie kleiner dan 1, een afwijkende bronhash (bron intussen gewijzigd), lege of te lange
tekst, markup in een platte-tekstveld of HTML die de sanitizer zou wijzigen, en bij andere
placeholders (`{naam}`, `%(naam)s`) of andere cijferreeksen dan in de bron. Vrijgave van de taal
telt hier niet: voorbereide inhoud mag vóór vrijgave klaarstaan. Het contract schrijft niets en
kent geen model- of object-ID-invoer; opslag en import volgen in COMMIT_31 tot en met 40. Tests:
`core.tests_translation_content`.

Opslag productteksten (COMMIT_31): `products.ProductTranslation` (migratie 0083) houdt per
product, veld en taal één vertaling met tekst, bronhash en vertaalversie. Het product blijft
NL-bron en identiteit; SKU, prijs en voorraad worden niet aangeraakt. De database weigert NL of
een onbekende taal, een veld buiten de allowlist en versie 0; `save()` weigert een tenant die niet
die van het product is. Er is nog geen schrijfpad: import volgt in COMMIT_36, lezen in COMMIT_41.
Tests: `products.tests_translation_models`.

Categorie- en optienamen (COMMIT_32): `products.ProductCategoryTranslation` en
`products.ProductOptionTranslation` (migratie 0084) volgen hetzelfde patroon met een echte FK
naar de categorie of optie; de allowlist kent `category.name` en `option.name` (max 100). De
tenant van een optie loopt via het product. Gedeelde velden en de tenantguard staan in
`TranslatedText` (`core/translation_models.py`). Een eigennaam mag gelijk blijven aan de
NL-bron. Tests: `products.tests_choice_translation`.

Pagina's (COMMIT_33): `pages.PageTranslation`, `PageSectionTranslation` en
`PageSectionItemTranslation` (`pages/translation_models.py`, migratie 0010) hangen met een
echte FK aan de bestaande pagina, sectie of item; opbouw, volgorde en IDs blijven van de NL-bron.
Allowlist: pagina `title`, `meta_description`, `content` (HTML); sectie `heading`, `kicker`,
`body` (HTML), `image_alt`, `link_text`; item `title`, `body` (HTML), `link_text`. De
ondertekening is een persoonsnaam en blijft letterlijk; links en afbeeldingen zijn geen tekst.
Tests: `pages.tests_translation_models`.

FAQ en vaste winkelteksten (COMMIT_34): `shop.FaqItemTranslation` (vraag, antwoord als HTML)
en `shop.TenantTextTranslation` (voorwaarden, privacy en cookies met titels, sluitingsbanner
`vacation_message`, bezorgteksten) in `shop/translation_models.py`, migratie shop 0008. De
NL-velden blijven de bron, ook bij een andere standaardtaal van de bakkerij.
`missing_shop_translations(tenant, taal)` noemt elke gevulde tenanttekst en elk actief FAQ-item
zonder vertaling met de actuele bronhash; die lijst blokkeert de vrijgave van die taal. Een
apart veld met afhaalinstructies bestaat niet; openingstijden per ophaallocatie volgen in
COMMIT_38. Tests:
`shop.tests_translation_models`.

Branding en eigen mail (COMMIT_35): `branding.BrandKitTranslation` (migratie branding 0041)
voor tagline, herotitel, over-ons-kop, -tekst (HTML, sanitizer), -fotobijschrift en -linktekst
en tipkop; winkelnaam, bakkersnaam en kleuren blijven buiten de allowlist.
`notifications.VerzendmailsTranslation` (migratie notifications 0012) voor onderwerp en tekst
van de eigen "ingepakt"- en "onderweg"-mail; de ondertekening is een naam. Eigen placeholders
zijn alleen de vaste invulvelden `{voornaam}`, `{inhoud}`, `{verzenddag}`, `{aankomst}`,
`{bestelnummer}` (`notifications/services/verzendmail_tekst.py`); het contract eist dezelfde
set als de NL-bron en `save()` weigert elk onbekend invulveld. Lege NL-mailtekst betekent de
standaardtekst uit de catalogus, niet een vertaalrecord. Tests:
`branding.tests_translation_models`, `notifications.tests_translation_models`.

Import (COMMIT_36): de gedeelde kern `core/services/translation_import.py`
(`apply_translations`) werkt met typed adapters per inhoudssoort (bronqueryset binnen de
tenant, vertaalmodel, relatie); er is geen modelnaam-invoer. Alleen een actieve superuser of
actieve eigenaar van de tenant mag importeren. Verloop: dubbele items en onbekende soorten
weigeren, alles vooraf valideren tegen de actuele bron, en bij een echte import in één
transactie de bronrijen locken (`select_for_update`), de bronhash opnieuw controleren en
idempotent schrijven: zelfde versie en tekst blijft ongemoeid, een hogere versie werkt bij, een
lagere of botsende versie weigert. Elke fout (andere tenant, verouderde bron, onveilige tekst)
rolt de hele aanvraag terug; dry-run schrijft niets en geeft het plan. Elke geschreven
vertaling krijgt `log_activity` `content_vertaling_toegepast` met tenant, actor, object, veld,
taal en versie. Producten, categorieën en opties: `products/services/translation_import.py`
(`import_product_translations`); bronvelden, prijs en voorraad worden niet geschreven. Tests:
`products.tests_services_translation_import` en `core.tests_services_translation_import`. Versie-, dubbel- en
rijlockbewijs (dat laatste alleen op PostgreSQL): COMMIT_36C001.

Pagina-import (COMMIT_37): `pages/translation_import.py` (`import_page_translations`) levert
adapters voor pagina, sectie en item op dezelfde kern, alle drie binnen de tenant. Het
bestaande commando `importeer_paginablokken` wordt niet gebruikt, want dat vervangt secties;
IDs, volgorde en NL-bron blijven gelijk. Tests: `pages.tests_translation_import`.

Winkelteksten-import (COMMIT_38): `shop/services/translation_import.py`
(`import_shop_translations`) met adapters voor FAQ, de tenant zelf (alleen die ene rij) en
ophaallocaties. Openingstijden per ophaallocatie (`opening_hours`, vrije tekst) zijn op besluit
van de productowner (2026-11-08, "1a") vertaalbaar via `orders.PickupLocationTranslation` (migratie
orders 0094); naam en adres blijven letterlijk. `missing_shop_translations` telt actieve
locaties met openingstijden mee. Getallen in voorwaarden en openingstijden moeten gelijk
blijven, dus een vertaling die een deel weglaat of een tijd wijzigt wordt geweigerd. Tests:
`shop.tests_services_translation_import`.

Branding- en mailimport (COMMIT_39): `branding/services/translation_import.py`
(`import_branding_translations`) en `notifications/services/translation_import.py`
(`import_mail_translations`), elk met één adapter binnen de tenant. NL-velden en hun
standaardwaarden blijven ongemoeid; mailvertalingen moeten dezelfde invulvelden hebben als de
NL-tekst. Importeren, ook dry-run, verstuurt of plant nooit een mail. Tests:
`branding.tests_services_translation_import`, `notifications.tests_services_translation_import`.

Importingang (COMMIT_40): `manage.py import_translations --tenant <slug> --actor <gebruiker>
--manifest <pad.json>` is standaard een dry-run en toont de SHA-256 van het manifest plus per
item soort, ID, veld, taal en besluit, nooit de tekst. `--apply --checksum <sha256>` schrijft
alleen met de checksum van precies dat bestand. Het manifest is strikt (`tenant` gelijk aan
`--tenant`, geen wildcard; items met precies de zeven velden en juiste types); alle domeinen
gaan in één transactie via de gedeelde kern. Alleen lokaal getest met synthetische data; een
echte import op een omgeving vraagt aparte toestemming. Tests:
`core.tests_import_translations_command`.

Aanlevering per tenant (COMMIT_88): het manifest staat in
[content-aanlevering](../research/meertaligheid/content-aanlevering.md). Meten gebeurt met
`content_gaps` uit de vrijgavecheck, zodat aanlevering en vrijgave hetzelfde tellen. Pilot
`testbakker-feature`: 42 velden en één pdf per taal, 0 gaten (2026-11-17); andere tenants open.

Interne bestelproef (COMMIT_89): `shop.tests_language_journey` loopt catalogus, invoerfout,
checkout, herhaalde poging, mailqueue met worker-render en factuur-pdf in NL en EN met
gelijke bedragen; zie [pilotbewijs](../research/meertaligheid/pilotbewijs.md). Feature-server-proef in EN open.

Klanttaken in vier talen (COMMIT_90): `shop.tests_language_journeys` breidt die keten uit tot
NL/EN/DE/FR met actiecode, bevestigingspagina, mail in html en tekst, betaalherstel, 404,
account en wijzigpagina, herroepen en (alleen PostgreSQL) een gelijktijdige herhaalde checkout;
renders en vondsten in [klantbewijs](../research/meertaligheid/klantbewijs.md). Feature-server-E2E open.

Lezen (COMMIT_41): `core/services/translated_content.py` (`resolve_translations`) geeft per
(bron-id, veld) een `ResolvedText` met tekst, echte taal, vertaalversie en `fallback`. Per
modelsoort hoogstens één query, binnen de tenant; een vertaling telt alleen als haar bronhash
bij de actuele NL-tekst hoort, anders komt de actuele NL-tekst terug met `fallback=True`. NL
kost geen query. Producten, categorieën en opties (varianten): `products/services/translated_content.py`
(`product_texts`); allergenen, prijs en voorraad blijven van het product. Tests:
`products.tests_services_translated_content`, `core.tests_services_translated_content`.

Winkelcatalogus (COMMIT_42): `/api/products/` en `/api/categories/` berekenen de teksten
vooraf met `product_texts` (hoogstens drie queries per lijst, nul in het Nederlands) en geven
ze via de serializercontext door. `short_description`, `description`, categorie- en
optienamen zijn vertaald; de terugvalregels van het model (leeg kort = ingekorte
lange uitleg) gelden op de getoonde tekst. Nieuw veld `text_languages` noemt per tekst de echte
taal en vertaalversie, zodat de NL-terugval herkenbaar is. SKU, prijs, varianten en de
productbeheer-API veranderen niet. De server-gerenderde winkelpagina's volgen in
COMMIT_42C001. Tests: `shop.tests_translated_catalog`.

Winkelpagina's websitethema (COMMIT_42C001): winkeloverzicht, categorie- en productpagina
(`shop/views/winkel.py`) en de crawlerpagina `product/<id>` (`shop/views/homepage.py`) roepen
`toon_vertaald` (`products/services/translated_content.py`) aan. Die zet geldige vertalingen in
het geheugen op de product- en categorie-instanties, zodat templates, meta-description en
JSON-LD vanzelf dezelfde tekst tonen, en noteert in `nl_terugval` welke velden Nederlands
blijven; kaart en productpagina zetten daar `lang="nl"`. Zo'n instantie weigert `save()`
(vangnet in `Product.save` en `ProductCategory.save`). Nul extra queries in het Nederlands,
hoogstens twee in een andere taal. Tests: `shop.tests_translated_winkelpaginas`.

Pagina-inhoud (COMMIT_43): `pages/translated_content.py` zet geldige vertalingen in het
geheugen op pagina, blokken en items, zelfde aanpak als `toon_vertaald`. `_render_page`
vertaalt titel, meta-omschrijving en vrije inhoud vóór de meta wordt opgebouwd;
`secties_voor_weergave(page, taal)` haalt items in één query mee (geen query per blok meer) en
vertaalt koppen, kickers, teksten, alt-teksten en knopteksten. Hoogstens drie extra queries in
een andere taal, ongeacht het aantal blokken en items; nul in het Nederlands. Volgorde, links en
afbeeldingen blijven van de bron. In blokken "nieuw" en "categorieën" is de itemkop een product-
of categorienaam die als sleutel dient en blijft letterlijk; de uitleg wordt wel vertaald.
Paginakop en vrije tekst krijgen `lang="nl"` bij NL-terugval; de menutitels
(`pages/context_processors.py`) volgen dezelfde vertaling met één query. Er is geen paginacache,
dus geen cachekey om te versieneren. Pagina, blok en item met vertaalde weergave weigeren
`save()`. Nog open: `lang`-markering per blok en in het menu. Tests: `pages.tests_translated_content`.

FAQ, juridische pagina's en openingstijden (COMMIT_44): `shop/services/translated_content.py`
levert `faq_teksten`, `winkelteksten` en `openingstijden` (één query per soort, nul in het
Nederlands). `/api/faq/order-page/` geeft vraag en antwoord vertaald, plus `language` met de echte
taal. Voorwaarden, privacy en cookies (`shop/views/legal.py`) tonen de eigen titel en tekst
vertaald; zonder eigen tekst blijft de standaardtekst, en Nederlands in een andere taal krijgt
`lang="nl"`. `/api/pickup-locations/` vertaalt de vrije openingstijdentekst; een locatie met
rooster toont het rooster zoals altijd (dagafkortingen zijn platformtekst). Sluitings-, lever- en
openingslogica veranderen niet. `Tenant.vacation_message` wordt nergens getoond en blijft dus
buiten beeld. Mailteksten volgen in COMMIT_75. Tests: `shop.tests_services_translated_content`.

Homepage, footer en themablokken (COMMIT_44C001): de homepageview vertaalt na de
request-vrije builder de FAQ-items, ophaallocaties en bezorgteksten (`toon_vertaalde_instructies`,
`winkelteksten`); de onboarding-preview blijft NL. De footerlocatie (`core/context_processors.py`)
en het locatieblok in `secties_voor_weergave` krijgen dezelfde overlay. FAQ-items en
bezorgregel krijgen `lang="nl"` bij NL-terugval. Een FAQ-item of locatie met vertaalde
weergave weigert `save()`; de guard (`weiger_vertaalde_weergave`) en de overlay
(`toon_op_instantie`) staan nu in de kern en worden door pagina's en winkel gedeeld. In een
andere taal hoogstens vijf extra queries op de homepage (FAQ, locaties, winkelteksten,
footerlocatie, menutitels), constant bij meer items. Tests: `shop.tests_services_translated_homepage`.
Uitgelichte producten (COMMIT_44C002): homepage en productblok op themapagina's roepen ook
`toon_vertaald` aan, zodat de korte uitleg vertaald is (naam letterlijk) met `lang="nl"` bij
terugval; één extra query per lijst.

Brandingcopy (COMMIT_45): `branding/services/translated_content.toon_vertaalde_huisstijl` zet
slogan, hero, "Over ons"-kop/-tekst/-onderschrift/-linktekst en tipkop in het geheugen op de
huisstijlinstantie van het request (één query, nul in het Nederlands). Aanroepers: de
contextprocessor (`brandkit`, `brandkit_tagline` in kop en footer, tipkop), de homepageview
(hero en "Over ons", ook de meta-omschrijving) en `/over-ons/`. De cache van `BrandKit.load`
bewaart een eigen kopie en blijft NL; `BrandKit.save` weigert een vertaalde instantie, en
kleuren, logo en instellingen blijven ongemoeid. De instellingenpagina krijgt haar eigen,
onvertaalde instantie, zodat de bakker altijd de NL-bron bewerkt. "Over ons"-tekst krijgt
`lang="nl"` bij terugval. Mailcopy (tipkop in mails) volgt met de ordertaal (COMMIT_75).
Tests: `branding.tests_services_translated_content`.

Zoeken en afbreken (COMMIT_46): de winkelzoeker (`static/js/webshop/winkel-zoeker.js`) zoekt
in de API-rijen; de naam is letterlijk (dus de NL-bronnaam vindt in elke taal hetzelfde product),
categorie en uitleg komen vertaald mee. `zoek()` krijgt de paginataal mee
(`document.documentElement.lang`): stopwoorden per taal, en de Nederlandse stamregels
(verkleinwoord, klinkerverdubbeling, -en) alleen in het Nederlands; EN en FR halen alleen een
meervouds-s weg, Duits blijft heel. Zonder taal geldt NL, zoals voorheen. De afbreekpunten
(`naam_afbreek`, pyphen NL) volgen de naam zelf en niet de taal van de bezoeker, omdat de naam
niet vertaald wordt. IDs en SKU veranderen niet. Tests: `products.tests_translated_search` en
`tests-browser/unit/winkel-zoeker.spec.js`.

Ordertaal en regelsnapshot (COMMIT_47): `Order.language` (nl/en/de/fr, standaard nl, DB-check
`order_language_supported`) is de taal van de schermen waarin besteld is. `OrderLine.text_snapshot`
bewaart per regel de werkelijk getoonde product-, variant- en optietekst met taal, bronhash en
vertaalversie; `text_snapshot_status` is `legacy_nl` (geen bewijs, oude of nog niet vastgelegde
regel) of `recorded`. Zo is een FR-scherm met NL-brontekst te onderscheiden. Contract en
foutcodes in `orders/models/language_snapshot.py`; `OrderLine.save` weigert een `recorded`
snapshot die niet past. Migratie orders 0095 is puur additief en vult niets uit actuele content.
Schrijvers volgen in COMMIT_48 t/m COMMIT_50. Tests: `orders.tests_language_snapshots`.

Snapshotmaker (COMMIT_48): `orders/services/line_text_snapshot.build_line_text_snapshot` bouwt
de snapshot uit server-side context in de ordertaal, nooit uit tekst van de browser. Product-
en variantnaam zijn eigennamen en blijven letterlijk NL (met hash van de getoonde tekst);
optienamen komen uit `product_texts` met NL-terugval en echte vertaalversie. Optioneel
`shown_options` (per optie alleen taal en versie, `ShownVersion`): wijkt dat af van wat de
server nu toont of ontbreekt het, dan `shown_text_changed`, zodat de checkout opnieuw kan tonen
(COMMIT_49C001). Vreemde tenant, optie van een ander product of onbekende taal weigert. Eén
query voor alle opties. Schrijft niets; de regelwriter (COMMIT_50) slaat het op. Vrije tekst
(eigen tekst, vrije regels) volgt in COMMIT_54. Tests: `orders.tests_services_line_text_snapshot`.

Ordertaal bij aanmaak (COMMIT_49): `create_order(language=...)` zet `Order.language` vóór er
iets geschreven wordt (`_ordertaal`). Een meegegeven klantkeuze moet een vrijgegeven taal van de
tenant zijn, anders `ValueError` en geen order. Zonder keuze (backoffice, kassa, generator,
betaallink) de opgeslagen klantvoorkeur, anders tenantstandaard of NL; de taal van de medewerker
telt nooit mee. De webshop (`/api/orders/` via `place_webshop_order`) geeft de servergeresolvede
`request.LANGUAGE_CODE` door, nooit een veld uit de body; de serializer krijgt dus geen nieuw
invoerveld. Een identieke replay met dezelfde idempotency-sleutel geeft de bestaande order terug
en verandert de taal niet. Vaste bestellingen krijgen hun eigen taal in COMMIT_55 t/m 58.
Tests: `orders.tests_services_order_creation_language`.

Getoonde tekst controleren (COMMIT_49C001): de catalogus noemt per optie `text_language` en
`text_version`. Een webshopregel mag `shown_options` meesturen (`option_id`, `language`,
`version`, nooit tekst); de serializer toetst alleen de vorm (precies de gekozen opties, elk
één keer). `orders/services/checkout_content_version.controleer_getoonde_tekst` vergelijkt per
regel via de snapshotmaker uit COMMIT_48, binnen de tenant en vóór order, betaling of mail.
Klopt iets niet (verouderde bron, gemanipuleerde versie of taal, optie van een ander product of
andere tenant), dan antwoordt `/api/orders/` met 409 `{"code": "shown_text_changed", "lines":
[...]}`. Een replay van een al geplaatste order gaat daarvoor en blijft ongewijzigd. Zonder
`shown_options` geldt nog het oude protocol; product- en variantnamen zijn letterlijk en hebben
geen versie, en een NL-optie heeft versie `null`, zodat een hernoemde NL-optienaam nog niet
herkend wordt. Tests: `orders.tests_services_checkout_content_version`.

Herbevestiging in de checkout (COMMIT_49C002): het mandje (`products-page.js`) bewaart per
gekozen optie de servergeleverde taal en versie (`shown_options`, via
`static/js/webshop/checkout-content-version.js`) en `checkout-submit-payload.js` stuurt die mee.
Bij 409 `shown_text_changed` toont het bestaande foutblok een vertaalde uitleg (batch 49C002,
twee zinnen in NL/EN/DE/FR); de checkout haalt de actuele catalogus op, werkt alleen de genoemde
regels bij (optienaam en versie; aantal, datum en invoer blijven) en opnieuw op betalen drukken is
de bevestiging. Lukt bijwerken niet, dan vraagt een tweede zin de pagina te vernieuwen. Zodra de
bakkerij haar talenpakket heeft vrijgegeven, telt een regel met opties zonder `shown_options` als
gewijzigd (zelfde 409); een NL-only bakkerij houdt het oude protocol. Vaste-bestellingregels
(`levering_lade.js`) en de cadeau-offerte gaan niet via deze orderroute en vallen erbuiten.
Herstelstaat in het shopanker (scenario 5). Tests: `orders.tests_services_checkout_content_version`
en browser-unit `tests-browser/unit/checkout-content-version.spec.js`; een E2E-proef tegen de
feature-server volgt bij de pre-merge-E2E.

Regelwriter (COMMIT_50): `orders/services/order_line_writer._write_priced_line` bouwt bij elke
productregel (webshop, backoffice, kassa, cadeau, verzend- en retourregel) de snapshot via
`build_line_text_snapshot` in `Order.language` en slaat hem op met status `recorded`, in dezelfde
transactie als de bedragen. De opties zijn exact die van de prijsberekening. `_create_order_lines`
geeft de meegestuurde `shown_options` door; verandert de tekst tussen de checkoutcontrole en het
schrijven, dan volgt `ShownTextChanged` voor die regel en rolt de hele order terug (geen order,
betaling of mail). Prijzen, opties en btw zijn gelijk aan een NL-order. Vrije regels blijven
`legacy_nl` tot COMMIT_54. Tests: `orders.tests_services_line_writer_language`.

Orderwijziging (COMMIT_51): beide aanmaakpaden in `orders/services/order_edit.py`
(`add_order_line` en een nieuw product in `update_order_lines_for_customer`) vragen via
`orders/services/order_edit_snapshot.snapshot_voor_nieuwe_regel` een snapshot in `Order.language`,
nooit in de taal van de medewerker. Een aantalswijziging of samenvoeging met een bestaande regel
raakt de bestaande snapshot niet, ook niet als de vertaling intussen veranderde; oude
`legacy_nl`-regels blijven `legacy_nl`. Tests: `orders.tests_services_order_edit_language`.

Splitsen (COMMIT_52): `orders/services/order_split.py` geeft elk kind de taal van de
oorspronkelijke order en kopieert per regel `text_snapshot` en `text_snapshot_status` exact; er
wordt nooit hervertaald, ook niet als de vertaling intussen veranderde, en `legacy_nl` blijft
`legacy_nl`. Toewijzing: een splitskind is een historische kopie; "opnieuw bestellen"
(`shop/services/reorder.py`) vult alleen het mandje en wordt via de checkout een nieuwe order met
een nieuwe snapshot in de taal van dat moment. Tests: `orders.tests_order_split_language`.

Kassa (COMMIT_53): kassa-upsell (`kassa/services/upsell.py`) en baliewijziging
(`kassa/services/afhaal_edit.py`) hadden geen eigen regelwriter nodig: de upsell voegt toe via
`OrderEditService.add_order_line` (C51) en de balie wijzigt via `update_order_lines`, dat alleen
aantal en prijs van bestaande regels bijwerkt. Een Duitstalige medewerker die aan een Franse
order toevoegt, legt dus Franse optienamen vast; een aantalswijziging aan de balie houdt de
bestaande vastlegging, ook na een gewijzigde vertaling. Bedragen zijn taalonafhankelijk. De
onbewaarde deltaregels voor de dagomzet dragen alleen bedragen. Vrije upsellregels volgen in
COMMIT_54. Tests: `kassa.tests_order_line_language`.

Vrije regels en persoonlijke tekst (COMMIT_54): de enige schrijver van vrije regels
(`orders/services/free_line.create_free_line`, gebruikt door checkout, backoffice en kassa) zet
status `literal` met herkomst `{"origin": "free_line"}`; de omschrijving blijft letterlijk in
`line_description` en wordt nooit vertaald, ook niet door de taal van scherm of medewerker. Er
is geen fictieve productbron of taal. `OrderLine.save` weigert `literal` met een product of met
een andere vorm; de databaseregel kent de drie statussen (migratie orders 0096). Persoonlijke
tekst (`custom_text`, taarttekst) staat exact zoals ingevoerd en hoort niet in de snapshot.
Splitsen kopieert status en vastlegging letterlijk (C52); de factuur leest nog geen snapshot
(C63) en toont `line_description` zoals altijd. Bestaande vrije regels blijven `legacy_nl`.
Tests: `orders.tests_free_line_language`.

Factuur-PDF in de documenttaal (COMMIT_65): `orders/services/invoice_pdf_render.render_invoice_pdf`
bouwt context en PDF binnen `documenttaal(invoice)` (`translation.override` op
`Invoice.language`), zodat de vorige taal altijd terugkomt, ook na een fout. De context krijgt
`document_language`. Aanroepers: de mailbijlage (`_ensure_pdf`), de creditfactuur en de twee
downloadviews; alle drie renderen alleen als er nog geen bestand is, dus een opgeslagen PDF
blijft hetzelfde bestand met dezelfde UUID-naam. De vaste PDF-labels ("Factuur", "Totaal incl.
BTW", "Graag voldoen voor") zijn nog hard Nederlands in de ReportLab-renderers; die horen bij een
eigen tekstbatch. Regelnamen komen al uit de snapshots (COMMIT_63). Tests:
`orders.tests_services_invoice_render_language`.

Communicatiecontext (COMMIT_66): `notifications.CommunicationContext`
(`notifications/communication_models.py`, migratie notifications 0013) is één onveranderlijke rij
per tenant, bestaande logische event-ID (`event_key`, gelijk aan de `idempotency_key` van de
mailqueue) en ontvanger (genormaliseerd e-mailadres), met taal (nl, en, de of fr) en een allowlist
van context-IDs (order, klant, vaste bestelling, factuur, medewerker; positieve gehele getallen).
Uniek op tenant + event + ontvanger; de taal is bewust geen deel van de sleutel, dus een tweede taal
voor dezelfde mail kan niet ontstaan. `EmailDeliveryLog` blijft de webhooklog. Nog niets schrijft
of leest de context; dat begint in COMMIT_67. Tests: `notifications.tests_communication_model`.

Mailtaal vastleggen (COMMIT_67): `notifications/services/communication_context.vastleg_mailcontext`
maakt vóór verzending per tenant, logische event-ID en ontvanger de context aan of geeft de
bestaande terug; een retry krijgt dezelfde rij en een later gewijzigd profiel of ordertaal
verandert haar niet. Taal: factuur, order of vaste bestelling geven hun opgeslagen
documenttaal (ook na intrekken van vrijgave); anders de werktaal van de medewerker of de
voorkeur van de klant volgens de vrijgaveregel; zonder persoon (gedeelde tenantmailbox) de
tenantstandaard, zonder vrijgave NL. Nooit matching op mailadres: alleen meegegeven objecten
tellen. Fail-closed bij een object van een andere tenant, objecten die niet bij dezelfde klant
horen, een leeg adres of event-ID, of een bestaande rij met andere objecten
(`context_conflict`). Bij gelijktijdig aanmaken wint één rij; de andere aanroep leest die.
Nog geen aanroepers: de worker volgt in COMMIT_68, de queue in COMMIT_69. Tests:
`notifications.tests_services_communication_context`.

Worker in eventtaal (COMMIT_68): `notifications/email_queue/render_language.py`. Een producent
mag in de bestaande `context_ids` de gereserveerde sleutel `communication_context_id` meegeven;
`_prepare_message` rendert onderwerp, HTML en platte tekst dan onder `translation.override` in
de taal van die context, en de vorige taal komt altijd terug, ook na een renderfout. Zonder
sleutel (oude payload) rendert de worker NL zoals vroeger; de tasksignatuur is ongewijzigd.
Een referentie van een andere tenant of ontvanger, of geen geheel getal, is `MailPermanent`:
geen mail, wel dead-letter. Pacing, retry en dead-letter geven `context_ids` ongewijzigd door,
dus de referentie reist mee. Producenten sturen de sleutel nog niet (COMMIT_69 en verder).
Tests: `notifications.tests_worker_language`.

Queue draagt de context (COMMIT_69): `enqueue(..., communication_context=...)` zet de
referentie in `context_ids`, nooit via de caller zelf (een handmatige sleutel wordt
geweigerd). De context moet van dezelfde tenant, hetzelfde event (`idempotency_key` gelijk
aan `event_key`) en dezelfde ontvanger zijn, anders weigert enqueue vóór er iets in de
queue komt. Uitrolvlag `MAIL_CONTEXT_EMISSION` (standaard uit): pas aanzetten nadat alle
mailworkers COMMIT_68 draaien. Uit = alleen NL-payloads; een niet-NL-context wordt dan
geweigerd, zodat een oude worker nooit een Franse mail in het Nederlands verstuurt. Let bij
de uitrol op de env-whitelist van de cron-container: daar moet de vlag ook staan.
Tests: `notifications.tests_enqueue_language`.

Providertracking (COMMIT_70): draagt de queue een contextreferentie, dan gaat die als
`comm_context_id` mee in de providermetadata (Postmark-metadata, Mailgun
user-variables); oude payloads houden de oude metadata. De veldnaam is bewust kort:
Postmark weigert een mail met HTTP 422 bij een veldnaam van meer dan 20 tekens, en de
interne sleutel `communication_context_id` is er 24 (gevonden op de feature-server,
15 nov 2026). De directe factuurmail (`orders/services/invoice_email.py`) zette
de lange naam nog tot 22 nov 2026: sinds de vlag aanging werd daar elke factuurmail
geweigerd, bleef de factuur onverstuurd en kwam hij niet in de boekhouding. De namen en de grens staan in `notifications/provider_metadata.py`; de
webhooks lezen ook nog de oude naam, voor mails die al onderweg waren. Om dezelfde reden
heet het nieuwsbriefveld `newsletter_consent` en niet `newsletter_consent_id` (21 tekens). De bestaande getekende webhooks
(`webhook_tracking`, `mailgun_webhook_view`) geven hem door aan `record_delivery_event`, dat
`EmailDeliveryLog.communication_context` (nullable, migratie notifications 0014) alleen vult
als de context bij dezelfde tenant en ontvanger hoort (`context_for_event`). Een vervalste,
vreemde of onleesbare referentie wordt niet gekoppeld maar gelogd; het afleverevent zelf
blijft gewoon geregistreerd. Herhaalde events blijven idempotent op het provider-event-id.
Tests: `notifications.tests_provider_language_context`.

Dead-letter opnieuw aanbieden (COMMIT_71): de dead-letter-rij bewaart `context_ids` met de
contextreferentie ongewijzigd (ook bij een herhaalde mislukking). `resend_dead_letter` haalt de
referentie eruit en geeft dezelfde `CommunicationContext` als `communication_context` aan
`enqueue`, zodat de mail in de oorspronkelijke taal gaat, ook na een taalwissel van de klant.
Zelfde `idempotency_key`, dus geen nieuw logisch event; een tweede resend blijft geweigerd. Een
referentie die niet bij tenant, event en ontvanger hoort, of een niet-NL-context terwijl
`MAIL_CONTEXT_EMISSION` uit staat, blokkeert de resend in `resend_block_reason` (nette 400 aan
de buitendeur, zelfde regel als vangnet). Zonder referentie: oude payload, NL. Er wordt niets
retrospectief opnieuw verstuurd. Tests: `notifications.tests_services_deadletter_language`.

Bounce-retry-identiteit (COMMIT_72): een bounce met vastgelegde mailcontext krijgt de sleutel
`tenant:mail_type:ctx<id>` (`notifications/services/bounce_identity.py`); de context is uniek
per event en ontvanger, dus twee ontvangers van dezelfde order en een tweede event aan dezelfde
ontvanger hebben elk hun eigen retry-staat en eigen idempotency-key per poging. De taal zit niet
in de sleutel. `BounceRetry.communication_context` (nullable, migratie notifications 0015) wordt
gevuld vanuit `EmailDeliveryLog.communication_context` (webhook, C70); een delivered-event lost
alleen de rij van dat event en die ontvanger op. Zonder context blijft de oude sleutel
`tenant:mail_type:subject_id`, zodat bestaande rijen herkend worden en niet verdubbelen; er
wordt niets automatisch opnieuw verstuurd. Tests:
`notifications.tests_services_bounce_language_identity`.

Delivered-check en retrytaal (COMMIT_73): `should_still_send` telt met mailcontext alleen een
bezorging van precies dat event aan die ontvanger; een oud event of een andere ontvanger
onderdrukt de retry niet. Rijen zonder context kijken per order maar alleen naar dezelfde
ontvanger (hoofdletterongevoelig), zodat ontbrekend bewijs geen ander adres stil onderdrukt.
`process_bounce_retries` geeft de vastgelegde context mee aan `enqueue`; die accepteert naast de
eigen eventsleutel alleen de retrysleutel van precies dat event (`is_retry_key_for`,
`{mail_type}:ctx<id>:retry<n>`), dus de retry gaat in de oorspronkelijke taal. Weigert `enqueue`
een context (bijv. niet-NL met `MAIL_CONTEXT_EMISSION` uit), dan gaat er geen mail en wordt de
rij `EXHAUSTED` met een waarschuwing in de log; het pad zonder context is ongewijzigd. Tests:
`notifications.tests_bounce_language_delivery`.

Ordermails leveren eventcontext (COMMIT_74): de queuehelpers voor orderbevestiging (gewoon, op
rekening, betaalverzoek) en status (betaling mislukt, onderweg, geannuleerd) gaan via
`enqueue_klantmail` (`orders/services/_order_confirmation_email.py`). Die legt na commit per
event (de bestaande idempotency-key) en ontvanger de context vast met de order en klant, dus in
de ordertaal; een retry krijgt dezelfde rij. De bakkermelding naar de gedeelde mailbox krijgt een
context zonder persoon of order, dus de tenantstandaard, nooit de klant- of ordertaal.
`context_voor_queue` (`notifications/services/communication_context.py`) valt veilig terug op
het oude NL-pad als vastleggen faalt of `MAIL_CONTEXT_EMISSION` uit staat bij een niet-NL-context
(gelogd), zodat een weigering na commit nooit de order laat falen. De mailinhoud zelf is nog NL
(tekstbatches); de mailtemplate zet nog `lang="nl"`. Directe `send_*`-functies (resendknop) zijn
niet aangesloten. Tests: `notifications.tests_order_event_language`.

Afhaal- en verzendmails (COMMIT_75): klaar-om-af-te-halen (`_ready_for_pickup_email.py`, met de
bestaande spreiding per order) en ingepakt (`_order_ingepakt_email.py`, via
`enqueue_klantmail`) leggen hun context vast in de ordertaal, per event en ontvanger; trigger,
ontvanger, sleutel en verzendtijd zijn ongewijzigd. De eigen verzendmailtekst (onderwerp en
tekst van ingepakt en onderweg) komt via `verzendmail_instelling`
(`notifications/context/verzendmails.py`) in de taal waarin de worker rendert: een geldige
`VerzendmailsTranslation` vervangt de bakkerstekst alleen in het geheugen, verouderd of
ontbrekend blijft de NL-tekst en leeg blijft onze standaardtekst. Bewust de rendertaal en niet
de ordertaal: zolang `MAIL_CONTEXT_EMISSION` uit staat rendert de mail NL en mag er geen Franse
eigen tekst in een NL-mail komen. `Verzendmails.save` weigert een vertaalde instantie. Nog NL:
vaste mailonderdelen, stappen en de invulwaarden voor dagen ("morgen"), via tekstbatches; de
tipkop in de orderbevestiging volgt in COMMIT_75C001. Tests:
`notifications.tests_fulfilment_event_language`.

Tipkop in de orderbevestiging (COMMIT_75C001): `bakker_tip` leest `BrandKit.tip_kop` via de
gedeelde leeskern in de taal waarin de worker rendert, met NL-terugval en de standaardkop als
die leeg is. Alleen dit veld; de huisstijlinstantie van de mail blijft ongemoeid en NL kost
geen query. De tip zelf is producttekst en blijft NL. Tests: `notifications.tests_bakker_tip_language`.

Factuur- en herinneringsmail (COMMIT_76): `enqueue_invoice_email` (cronpad), de directe
`send_invoice_email` (knop) en `send_reminder` (herinnering en aanmaning) leggen hun context
vast met de factuur, dus in de opgeslagen `Invoice.language`, ook als de klant later een andere
taal kiest. `context_voor_queue` kreeg daarvoor het argument `invoice`. Het directe pad rendert
onder die taal (of NL zonder context, zoals vroeger) en zet de contextreferentie in de
providermetadata, net als de queue (COMMIT_70). Sleutels, betaallink, incasso-uitzondering,
PDF en boekhoudsync zijn ongewijzigd; een herhaald event krijgt dezelfde context en de queue
weigert een dubbele mail zoals voorheen. De mailteksten zelf zijn nog NL (tekstbatches).
Tests: `orders.tests_invoice_mail_language`.

Account- en directe mails (COMMIT_77): `send_email(..., communication_context=...)` rendert
onder de vastgelegde taal van die context en zet de referentie in de providermetadata, net als
de queue; de taal van het request staat daarna weer zoals ervoor, ook na een fout. Zonder
context rendert hij zoals altijd. `send_password_link` (welkom, herstel, backofficeknop, signup
of uitnodiging met bestaand account) en `send_magic_link` leggen via `account_mail_context` een
context vast in de taal van de klant (voorkeur, vrijgaveregel), met een unieke event-ID per
aanvraag zonder token. Zolang `MAIL_CONTEXT_EMISSION` uit staat of vastleggen faalt, gaat de
mail zoals vroeger. Tokens, rate-limits en anti-enumeratie zijn ongewijzigd. De overige
directe mails (activatielink, welkomst na bestelling, uitnodiging, cadeau-aanmelding,
medewerkerlink) volgen in COMMIT_77C001. Tests: `notifications.tests_account_mail_language`.

Welkomstmails (COMMIT_77C001): het legacy-welkomstpad met meegegeven URL krijgt een eigen
`account-welcome`-context per aanvraag; de directe klantwelkomst gebruikt één event per account
(`welcome-consumer:<id>`, dezelfde sleutel als de queue-route), zodat een herhaling dezelfde
taal krijgt. Beide in de taal van de klant, met de terugval van C77. De queue-route, de
activatielink, de uitnodiging, de cadeau-aanmelding en de medewerkerlink volgen in
COMMIT_77C002. Tests: `accounts.tests_services_welcome_mail_language`.

Activatielink en queue-welkomst (COMMIT_77C002): de queue-route van de klantwelkomst legt na
de commit dezelfde context vast als de directe route (`welcome-consumer:<id>`, taal van de
klant). De activatielink heeft nog geen account: `vastleg_mailcontext(guest_language=...)` neemt
de gasttaal van het verzoek onder de vrijgaveregel, anders de tenantstandaard; elke aanvraag is
een eigen event (`signup-link:<uuid>`, zonder token of adres). Token, signing en
anti-enumeratie zijn ongewijzigd; met de uitrolvlag uit gaat dezelfde NL-mail. Uitnodiging,
cadeau-aanmelding en medewerkerlink volgen in COMMIT_77C003. Tests:
`accounts.tests_services_signup_mail_language`.

Uitnodiging en medewerkermail (COMMIT_77C003): de account-uitnodiging vanaf de
bevestigingspagina volgt de taal van die bestelling (`account-invite:<order>:<uuid>`); bestaat er
al een account, dan gaat zoals voorheen de wachtwoordlink van C77. Alle toegangsmails voor
medewerkers (eigenaar via MadeFlow en medewerker via de bakkerij, ook bij uitnodigen en
heractiveren) volgen de werktaal van de ontvangende medewerker onder de vrijgaveregel, nooit
die van wie op de knop drukt (`staff-access:<staff>:<uuid>`). Tokens, signing en
anti-enumeratie zijn ongewijzigd; met de uitrolvlag uit gaat dezelfde NL-mail. De
cadeau-aanmelding (bakkermail) volgt in COMMIT_77C004. Tests:
`accounts.tests_services_invite_mail_language`.

Cadeau-aanmelding (COMMIT_77C004): de melding aan de gedeelde mailbox van de bakkerij legt een
context vast zonder persoon, dus in de tenantstandaard onder de vrijgaveregel; de taal van de
bezoeker telt nooit. Eén event per aanmelding (`gift-signup-notice:<grant>`), zodat een
herhaling dezelfde taal krijgt. Adreskeuze, on_commit en foutafvang zijn ongewijzigd. Tests:
`gifts.tests_services_signup_notice_language`.

Vaste-bestellingmails (COMMIT_78): de gastactivatiemails (herinnering, staat aan, niet
gestart) leggen na commit hun context vast in de taal van de bronorder, ook bij een latere klik
of herinnering na een taalwissel; de mail "vaste bestelling aangepast" volgt de taal van de vaste
bestelling, niet die van wie hem wijzigt. Event-ID is de bestaande idempotentiesleutel; met de
uitrolvlag uit gaat precies één oude mail. `context_voor_queue` accepteert daarvoor ook de vaste
bestelling. Het manifest in `recurring_orders/tests_mail_language.py` noemt elke mailsoort in
`recurring_orders` met zijn status; de overige zestien volgen in COMMIT_78C001. Tests:
`recurring_orders.tests_mail_language`.

Vaste bestelling en machtiging (COMMIT_78C001): aangemaakt, gestopt en gepauzeerd
(`create.py`), machtiging aangevraagd en bevestigd (`mandate.py`) en machtiging verlopen of
ingetrokken (`mandate_switch.py`) leggen na commit hun context vast in de taal van de vaste
bestelling (bij een machtiging die van `mandate.schedule`), anders de klantvoorkeur; event-ID is
de bestaande idempotentiesleutel. De bakkermail "machtiging actief" gaat naar de gedeelde
mailbox in de tenantstandaard. Met de uitrolvlag uit gaat precies de oude mail. De overige acht
soorten staan in het manifest op COMMIT_78C002.

Automatisch aangemaakt, extra en aangepast (COMMIT_78C002): de mail "automatisch aangemaakt"
(`generate.py`) en "eenmalig aangepast" (`extra_in_order.py`) leggen na commit hun context vast
in de taal van de gemaakte of aangepaste order; "extra toegevoegd" (`extra_lines.py`) in die
van de vaste bestelling. Nooit de taal van de worker of de medewerker. Event-ID is de
bestaande idempotentiesleutel, dus dezelfde klik geeft één context. Sluiting, uitzondering,
start mislukt en vakantie-overslag staan in het manifest op COMMIT_78C003. Tests:
`recurring_orders.tests_services_recurring_order_mail_language`.

Sluitingsmails en bakkermelding (COMMIT_78C003): "geannuleerd door sluiting"
(`closure_cancel.py`, één context per vervallen datum) en "verschoven door sluiting"
(`closure_shift.py`) volgen de taal van de vaste bestelling. De melding "niet ingepland" aan de
gedeelde mailbox van de bakkerij (`generate_uitzondering.py`) legt een context zonder persoon
vast, dus in de tenantstandaard en nooit in de ordertaal. Event-ID is telkens de bestaande
idempotentiesleutel; met de uitrolvlag uit gaat dezelfde mail zonder context. Start mislukt en
vakantie-overslag staan in het manifest op COMMIT_78C004. Tests:
`recurring_orders.tests_services_closure_mail_language`.

Start mislukt en vakantie-overslag (COMMIT_78C004): beide gaan naar de gedeelde mailbox van de
bakkerij (`checkout_activation._wijs_af_zonder_haalbare_start`, `generate_recurring_orders`
`_notify_tenant_closure_skip`) en leggen een context zonder persoon vast, dus in de
tenantstandaard; nooit de ordertaal of de taal van de worker. Event-ID is de bestaande
idempotentiesleutel. Daarmee draagt elke mailsoort in `recurring_orders` zijn eventcontext; het
manifest in `recurring_orders/tests_mail_language.py` heeft geen restant meer. Tests:
`recurring_orders.tests_services_start_vacation_mail_language`.

Betaalproviderlocales (COMMIT_79): `payments/language.py` vertaalt nl/en/de/fr naar de
Mollie-locales `nl_NL`, `en_GB`, `de_DE` en `fr_FR` (bron: docs.mollie.com reference
create-payment, geraadpleegd 2026-11-09). Alleen create-payment accepteert `locale`;
payment links hebben dat veld niet en krijgen nooit een taal. Een onbekende taal of een
onbekend endpoint weigert vóór er iets naar Mollie gaat. Let op: bij overschrijving kiest
Mollie met de locale ook het rekeningnummer (NL, BE of DE). Tests: `payments.tests_language`.

Betaling volgt ordertaal (COMMIT_80, COMMIT_80C001): `PaymentService.create_payment` voegt
voor iedere ordertaal alleen `locale` toe aan de Mollie-body (gewone betaling, bijbetaling,
eerste incassobetaling en de andere aanroepers die via deze functie lopen). Ook een NL-order
stuurt sinds 80C001 expliciet `nl_NL` (besluit van de productowner 2026-11-09): zonder locale koos Mollie
de browsertaal en daarmee ook het rekeningland bij overschrijving, zodat een NL-klant met
een Duitse browser een Duits rekeningnummer kon krijgen. Bedrag, valuta, methode,
sequenceType, metadata, redirect en webhook zijn ongewijzigd; een onbekende ordertaal
weigert vóór het Payment-record en de Mollie-call. Payment links, terminal en de
directe incasso zonder betaalpagina krijgen geen taal. Tests: `payments.tests_payment_language`.


Betaallinks en factuurbetaling (COMMIT_81): Mollie payment links kennen geen `locale`; de
gehoste pagina volgt de browsertaal van de klant en de omschrijving ("Bestelling ...",
"Factuur ...") blijft NL. `create_order_payment_link` en `create_invoice_payment_link`
toetsen wel de order- of factuurtaal via `mollie_locale_fields("payment_links", ...)`: een
onbekende taal maakt geen link en doet geen call, en de body is byte-gelijk aan NL. Onze eigen
tussenpagina `/betaal/f/<token>/` (`shop/views/invoice_pay.py`) en de doorstuurpagina
renderen binnen `translation.override(invoice.language)`, los van de bezoekerstaal; de
paginateksten zelf volgen in tekstbatch K04. Het orderbetaalverzoek uit de mail gaat direct
naar de Mollie-link (geen eigen tussenpagina); "opnieuw betalen" loopt via `create_payment`
met de ordertaal (COMMIT_80). Bedragen, verloopdatum, redirects en webhooks ongewijzigd.
Tests: `orders.tests_payment_link_language`.
Kassa- en klantprints (COMMIT_85): `genereer_kastelling_pdf(..., language=)` en
`build_customer_statement_matrix_pdf_response(..., language=)` renderen onder
`translation.override` en zetten de taal van het request daarna terug. De kassatelling is een
gedeeld bewijsstuk en print in de tenantstandaard (`resolve_interactive_language(tenant)`), ook
als een Duitstalige medewerker hem opent; het klantoverzicht is een handmatige print en volgt
de werktaal van de medewerker. De klantvoorkeur verandert niet. Bedragen, coupures, aantallen
en bestandsnamen zijn in elke taal gelijk. De vaste labels ("Kassatelling", "Wat er in de la
lag", "Periode") en de numerieke datums staan nog in het Nederlands; die gaan mee in de
tekstbatch voor printlabels (D02). Tests: `kassa.tests_print_language`,
`customers.tests_print_language`.

Opgeslagen meldingen (COMMIT_86): `Alert` kreeg `event_code` en `event_params` (migratie
alerts 0002, alleen toevoegend). `alerts/language.render_alert` bouwt een melding met een
geregistreerde code (`ALERT_EVENTS`) bij het lezen op in de werktaal van de medewerker, uit
vaste zinnen met benoemde placeholders; dezelfde gebeurtenis toont in elke taal dezelfde
feiten. Een melding zonder of met onbekende code toont de opgeslagen `title`/`message` als
NL-historie (`language: "nl"`); die wordt nooit achteraf vertaald. `AlertService.create`
weigert een onbekende code of parameters die niet exact passen (alleen tekst of getal).
`/api/alerts/unread/` geeft per melding ook `language`. Het register is nog leeg: producers
(incl. `_create_email_failure_alert`) sluiten aan in eigen tekstbatches met alle vier
taalvarianten; alerttriggers zijn ongewijzigd. Tests: `alerts.tests.test_language`.

Downloadtaal (COMMIT_87): `Product.download_taal` zegt in welke taal de hoofd-pdf van een
digitaal product is (leeg = onbekend; oude uploads worden niet geraden, migratie products 0086).
`ProductDownloadVariant` houdt per product hoogstens één door de bakker aangeleverde pdf per
taal (EN, DE, FR), met onraadbare bestandsnaam en tenantbewaking bij opslaan.
`products/services/download_language.kies_download` geeft de variant in de gevraagde taal,
anders de hoofd-pdf met haar echte taal; er wordt niets vertaald. De receptmail kiest op de
ordertaal en zet de werkelijke taal als `hreflang` op de downloadknop en de voorbeeldlink (het
voorbeeldblad blijft dat van de hoofd-pdf). `ontbrekende_downloads(tenant, taal)` noemt actieve
digitale producten zonder pdf in die taal (onbekend telt nooit) en is input voor de
gereedheidscheck (COMMIT_94). Uploaden van een variant in de backoffice vraagt een UI-anker en
staat nog open. Tests: `products.tests_services_download_language`.

Productnaam is een eigennaam (COMMIT_42C002, de productowner 2026-11-08): typt de bakker "Pain aux
céréales", dan heet het product in elke taal zo. `name` staat niet in de productallowlist;
contract, import en database (`product_translation_field_allowed`, migratie products 0085)
weigeren een naamvertaling. API, `toon_vertaald` en themapagina's tonen de naam letterlijk,
zonder `lang="nl"`. De uitleg blijft vertaalbaar, zodat een buitenlandse klant snapt wat het
product is; categorie- en optienamen zijn omschrijvingen en blijven vertaalbaar.


Datum- en bedragpresentatie (COMMIT_82): `notifications/email_queue/render_language.py` heeft
een expliciete presentatietaal (`presentatietaal`, `huidige_presentatietaal`), alleen gezet
binnen een render met vastgelegde taal: de queue-worker (`render_in_mail_language`) en de
directe verzending met context (`send_email(communication_context=...)`). De lange datum in
mails (`_format_dutch_date`) en bedragen (`_format_price`) volgen die taal: "mercredi 1 avril",
in het Engels "12.50". Daarbuiten blijft het NL, ook als een medewerker in het Engels werkt.
Bedragen en afronding (`f"{v:.2f}"`) veranderen nooit; boekhoudexports (`_format_date` in
`accounting_csv_export.py`), JSON en `DutchDecimalField` zijn ongemoeid. Contexten die vóór de
render worden opgebouwd (directe paden zonder context) blijven NL. Overige vaste
`override("nl")`-plekken in webshopweergave volgen in de tekstbatches.
Tests: `core.tests_language_formats`.
Taal van een vaste bestelling (COMMIT_55): `OrderSchedule.language` (nl, en, de of fr,
standaard nl, databaseregel `schedule_language_supported`, migratie recurring_orders 0020,
alleen toevoegend). Bestaande afspraken zijn NL. De afspraak zelf is de eigenaar van de taal
van toekomstige leveringen: de deprecated `template_order` is geen taalbron en het
`ScheduleTemplate` draagt alleen producten en ritme, dus een templatewissel laat de taal
staan. `update_schedule` kan de taal niet wijzigen; aanmaken en wijzigen volgen in
COMMIT_56 tot en met COMMIT_59. Tests: `recurring_orders.tests_schedule_language`.

Start van een vaste bestelling (COMMIT_56): `create_schedule(language=...)` zet de taal bij het
aanmaken met dezelfde regel als de ordertaal: een keuze van de klant moet vrijgegeven zijn
(anders `ValueError`, er ontstaat geen afspraak), zonder keuze de klantvoorkeur, anders de
tenantstandaard of NL. De bronbestelling is geen taalbron. Beide API-ingangen (gewone afspraak
en incasso via `request_mandate`) geven voor een klant de servergeresolvede schermtaal door
(`OrderScheduleSerializer._start_language`, nooit een bodyveld); voor een medewerker leeg, zodat
de klantvoorkeur geldt en nooit de taal van de medewerker. Rechten, duplicaatcontrole en
retrygedrag zijn ongewijzigd. Checkout- en ritmestart volgen in COMMIT_57. Tests:
`recurring_orders.tests_schedule_start_language`.

Checkout- en ritmestart (COMMIT_57): een vaste bestelling uit de checkout krijgt de taal van de
bronorder (`intent.source_order.language`), de onveranderlijke keuze bij het afrekenen, via
`create_schedule(recorded_language=...)` en `request_mandate(recorded_language=...)`. Die wordt
alleen op ondersteuning getoetst, niet opnieuw op vrijgave, zodat een latere betaaluitkomst of
de klik van een gast de oorspronkelijke keuze houdt; `language` en `recorded_language` samen is
een fout. Een dubbele callback hergebruikt de bestaande afspraak en wijzigt de taal niet.
`ritme_start` berekent alleen startdagen en maakt geen afspraak. Een manifesttest
(`AANMAKERS` in `recurring_orders.tests_activation_language`) faalt bij een nieuwe, niet
geclassificeerde aanmaker van een vaste bestelling.

Generator (COMMIT_58): `generate_due_order` en de eerste incassobestelling
(`mandate_confirm`) geven `create_order(recorded_language=schedule.language)` mee: de vastgelegde
taal van de afspraak, nooit de taal of locale van de worker en niet opnieuw op vrijgave getoetst.
De regelwriter (COMMIT_50) legt de getoonde tekst vast in die ordertaal. Dubbele cronruns blijven
één bestelling (bestaande idempotentiesleutel per afspraak en dag); een volgende run in een
andere taal raakt eerdere bestellingen niet. Er is geen extra lock toegevoegd: de cron leest de
afspraak per run vers. `language` en `recorded_language` samen is een fout. Tests:
`recurring_orders.tests_generate_language`.

Taalwijziging (COMMIT_59): kiest een ingelogde klant in de winkel een andere taal
(`set_language_preference`), dan zet `recurring_orders.services.language_preference.
wijzig_toekomstige_taal` in dezelfde transactie de taal van zijn actieve vaste bestellingen om,
gelockt en per afspraak gelogd (`vaste_bestelling_taal_gewijzigd`). Alleen een vrijgegeven taal,
alleen afspraken van die klant in die tenant; gestopte afspraken, bestaande bestellingen,
betalingen, mandaten en events blijven ongewijzigd. Een medewerker die zijn eigen taal wijzigt
raakt geen afspraken. De generator schrijft de afspraak alleen met `update_fields`; een run met
een eerder ingelezen afspraak maakt een bestelling in de oude taal en zet de wijziging niet terug.
Tests: `recurring_orders.tests_services_language_preference`.

Toestemmingsbewijs incasso (COMMIT_60): `build_consent_snapshot` (checkout) legt naast tekst,
versie, tijdstip, bedrag en ritme nu ook `taal` (ordertaal, de taal van het scherm) en
`tekst_taal` vast. De toestemmingszin bestaat alleen in het Nederlands en wordt zo gemarkeerd;
een vertaling is een juridische tekst en volgt pas met een eigen, gecontroleerde batch. Per regel
leest het bewijs de vastgelegde getoonde tekst (`getoond`, met taal en vertaalversies) en nooit
de actuele productnaam; een oude regel zonder vastlegging houdt de naam van de regel. Het
mandaatbewijs bij bevestigen (`mandate_confirm._build_snapshot`) noemt de schermtaal en de taal
van de belofte. Alleen sleutels erbij; bestaande lezers blijven werken. Tests:
`recurring_orders.tests_services_consent_language`.

Eén bewijs door de keten (COMMIT_61): het toestemmingsbewijs op `RecurringCheckoutIntent`
(`consent_snapshot`, `consent_ip`) wordt bij aanmaken vastgelegd en is daarna onveranderlijk;
`save()` weigert elke wijziging, ook bij een replay of dubbele callback. De eerste
incassobetaling kopieert het naar de machtiging, en `confirm_mandate_request` bouwt het bewijs
van een machtiging uit de checkout nooit opnieuw op in de taal van een later scherm. Een
vertraagde activatie na een taalwissel van de klant, een dubbele callback of een wijziging aan
de bronorder levert hetzelfde bewijs en één activatie. Tests:
`recurring_orders.tests_services_checkout_consent_language`.

Factuurtaal (COMMIT_62): `Invoice.language` (nl, en, de of fr, standaard nl, databaseregel
`invoice_language_supported`, migratie orders 0097) wordt bij aanmaken bevroren door
`orders/services/invoice_language.factuurtaal`. Eén order: de vastgelegde ordertaal, ook als die
taal later niet meer is vrijgegeven. Verzamelfactuur: de voorkeur van de klant op het
factuurmoment, langs de vrijgaveregel (`resolve_interactive_language`), anders de
tenantstandaard of NL. `Invoice.save` weigert een latere taalwijziging. Bedragen, btw en
nummering hangen niet van de taal af; bestaande facturen blijven NL en worden niet opnieuw
gemaakt. Creditfacturen volgen in COMMIT_64, de PDF-weergave in COMMIT_65. Tests:
`orders.tests_services_invoice_document_language`.

Factuurregeltekst (COMMIT_63): `orders/services/invoice_line_text.invoice_line_text` leest de
naam (met variant, "Naam (Variant)") van een vastgelegde regel uit `OrderLine.text_snapshot`,
nooit uit het actuele product; een latere productedit of vertaling verandert een nieuwe factuur
voor die order dus niet. Een vrije regel (`literal`) toont haar letterlijke omschrijving zonder
taal; een oude regel (`legacy_nl`) valt expliciet terug op de huidige NL-naam. Elke factuurregel
bewaart `text_language` en `text_status` (alleen toegevoegd), zodat een verzamelfactuur met oude
en nieuwe orders per regel laat zien waar de tekst vandaan komt. Bedragen, btw, orderkoppen en
nummering ongewijzigd. Bij een variant toont de factuur nu de naam van het hoofdproduct met de
variant, niet de eigen naam van het variantproduct. Opties staan, zoals altijd, niet in de
factuurregelnaam. Tests: `orders.tests_services_invoice_line_language`.

Creditfactuur (COMMIT_64): `create_credit_note` neemt `Invoice.language` over van de
oorspronkelijke factuur, nooit de huidige klantvoorkeur, en kopieert per gekozen creditregel
alleen `text_language` en `text_status` (als de factuurregel die heeft; oude regels krijgen niets
verzonnen). Correctieselectie, hoeveelheidsdelta, eerdere deelcredits, restafronding en
terugbetaalgedrag zijn ongewijzigd. Tests: `orders.tests_services_credit_note_language`.

Rapportmaanden (COMMIT_83): de leesbare kop van de rapport-CSV
(`orders/views/reports_export._fmt_datum`) zet de periode met `date_format` onder de
werktaal van de medewerker ("1 May 2026"); NL blijft exact "1 mei 2026". De vaste maandlijst
`MONTH_NAMES_NL` is weg. De boekhoud-CSV (`accounting_csv_export`) houdt encoding,
puntkomma, datumnotatie en puntdecimalen en is byte-gelijk onder elke actieve taal. Andere
maandnamen staan in het tekstmanifest: het betaalblok van de factuur-PDF
(`orders/pdf/pay_section.py`, documenttaal, groep D01), herkomst- en massabalanslabels
(`sourcing/`, bevroren archieflabels blijven letterlijk, groep M09) en het opgeslagen
btw-controlelabel (`accounting_vat_check`, operatordata, blijft NL). De overige koppen van de
rapport-CSV ("Periode", kolomnamen) volgen in een tekstbatch van groep D04.
Tests: `orders.tests_report_language`.

Productielijst (COMMIT_84): `generate_production_pdf(tenant, ctx, language=...)` vraagt een
expliciete taal en rendert onder `translation.override`; de actieve taal van het request wordt
daarna hersteld. De dagkoppen van de matrix gebruiken `date_format(day, "D")` in plaats van
`strftime("%a")`, die de OS-locale van de container volgde (op productie Engels: "Mon"). De
on-demand print (`production/views.matrix_pdf`) geeft de werktaal van de medewerker mee; een
geplande gedeelde print hoort de tenantstandaard expliciet mee te geven. Aantallen, totalen,
productnamen en paginaverdeling zijn gelijk in elke taal. De vaste labels ("Productieoverzicht",
"Besteld", "Totaal") en de andere productiegeneratoren (baklijst, bereidingsoverzicht, werkvel,
bak- en ordermatrix) krijgen eigen D02-suffixspecs en tekstbatches. Tests:
`production.tests_print_language`.

Regressiemeting (COMMIT_92): `tests/test_language_isolation.py` pint de gemeten querydelta
tussen dezelfde request in het Nederlands en in het Engels tegen de NL-baseline (geen
opgehoogde baseline). Gemeten op 2026-11-09, SQLite en lokaal PostgreSQL gelijk:

| Pad | Delta EN min NL | Groeit mee met de lijst |
|---|---|---|
| `/api/products/` (product, categorie, optie) | 3 | nee (3 en 9 producten: 3) |
| Contentpagina thema (pagina, blokken, menutitels, huisstijl) | 4 | nee |
| Contentpagina, NL-only tenant, EN-cookie | 0 | n.v.t. |

Verder: NL, EN en weer NL geven byte-gelijke NL-output (geen cachevervuiling) en gelijke
`id`, `sku`, `price`, `vat_slug`, `is_available` en `name`; twee tenants zien nooit elkaars
vertaling; een opgeslagen ordertaal blijft na het intrekken van de vrijgave de mailtaal en
bedragen blijven gelijk; een fout tijdens het renderen laat geen taal achter. Bestaande
`tests.test_query_baselines` en het productlijstbudget zijn ongewijzigd groen.

Gereedheidscheck (COMMIT_94, lokaal deel): `core/services/language_readiness.py` beoordeelt
het pakket droog en zonder externe aanroep. Gereed alleen bij nul gaten over EN, DE en FR
samen; één gat in één taal houdt alle drie uit. Gaten (stabiele codes): `evidence_missing`
of `evidence_stale` (bewijsmanifest ontbreekt of hoort bij een andere releaseversie),
`worker_protocol_stale` en `display_protocol_stale` (mailworkers of weergaveversieprotocol
C49C001/C49C002 niet bewezen voor deze versie), `coverage_open` (rij uit DEKKING.md niet
gereed), `review_missing`/`review_stale` (geen menselijke taalbeoordeling voor deze versie),
`catalog_invalid` (`scripts.i18n_check.check_catalogs` faalt), `content_missing` en
`download_missing` (gevulde NL-inhoud of download van de tenant zonder actuele vertaling).
De rapportage noemt soort, ID en veld, nooit tekst. De check schrijft en activeert nooit
iets; vrijgeven is COMMIT_95. Vandaag faalt hij terecht: er is nog geen bewijsmanifest,
dekking en beoordeling zijn open, en een nieuwe tenant heeft NL-standaardinhoud zonder
vertaling. Eindgate V blijft open. Tests: `core.tests_services_language_readiness`.

Vrijgavecommando (COMMIT_95, lokaal deel): `manage.py release_languages --tenant <slug>
--actor <superuser> --release-version <versie> --evidence bewijs.json` is standaard droog en
toont het readiness-rapport en de SHA-256 van precies dat manifest. `--apply --checksum <sha>`
lockt de tenant, controleert manifest en readiness opnieuw en zet dan in één schrijfactie
`language_pack` van NL naar NL/EN/DE/FR, met audit `talenpakket_vrijgegeven` (actor,
releaseversie, checksum); nooit een tussenstand met één taal. Gewijzigd manifest
(`evidence_changed`), verkeerde checksum of een gat (`not_ready`) weigert zonder schrijven.
Alleen een actieve superuser mag dit. `--withdraw --reason` zet het pakket terug naar NL
(`talenpakket_ingetrokken`): nieuwe keuzes stoppen, vertalingen, catalogi en vastgelegde
order-, document- en mailtaal blijven en renderen. Er is op geen omgeving iets geactiveerd;
eindgate V blijft open. Service `core/services/language_release.py`; tests
`core.tests_services_language_release` (spec noemde `core.tests_release_languages`; de naam
volgt de service-testconventie).

Op de server (16 nov 2026): `docs/` en `*.md` zitten niet in de Docker-image. Daarom leest het
commando de rij-ID's uit `i18n/dekking_rijen.json` en de catalogus-check het manifest uit
`i18n/batches.json`. Een ontbrekende, lege of kapotte rijenlijst geeft het gat
`coverage_map_invalid`, nooit gereed. De pre-commit-hook `i18n-dekking-sync`
(`scripts/i18n_dekking_sync.py`) houdt de rijenlijst gelijk met DEKKING.md, want geen
testgate heeft `docs/`. Het bewijsmanifest gaat met `docker cp` de container in
(`docs/research/meertaligheid/releasebewijs.md`).

Klantaccount (K05, 29T004 t/m 29T007): blokkadepagina, foutstaat, formulier en aanmeldteksten van
`password_reset_confirm.html` in de paginataal. De `ValueError`-teksten van `create_consumer_account` en
`activate_signup` gaan via `gettext` in de actieve taal: de klant ziet ze via `str(exc)` in de paginataal,
de backoffice (gastactivatie, wachtwoord instellen) in de taal van de medewerker. De eigen
wachtwoordvalidators (te kort, datalek) en hun helpteksten volgen de actieve taal; controles en
fail-open HIBP zijn ongewijzigd. Tests: `shop.tests_language_blokkadepagina`,
`shop.tests_language_wachtwoord_instellen`, `shop.tests_language_wachtwoordformulier`,
`shop.tests_language_aanmeldteksten`.
De aanmeldpagina (`signup.html`, 29T008) staat met titel, formulier, verzonden staat en de
aanvraagfout `REQUEST_ERROR` (`gettext_lazy`) in de paginataal; anti-enumeratie ongewijzigd. Test:
`shop.tests_language_aanmeldpagina`.
Het welkomstscherm (`welkom.html`, 29T009) volgt de taalvoorkeur van de ingelogde klant; de
dagknoppen gebruiken `pgettext("weekdag kort", ...)` en posten dezelfde waarde 0 t/m 6. Test:
`shop.tests_language_welkomstscherm`.
Mijn gegevens (`gegevens.html`, 29T010 en 29T011) volgt de taalvoorkeur van de ingelogde klant;
de betaaltermijn heeft meervoud ("1 dag"). Instellingen (`instellingen.html`) krijgt de korte
weekdagen als `day_labels` in de voorkeuren-JSON; `reminderSettings` valt zonder die sleutel terug op
NL. De meldingen na opslaan ("Opgeslagen", "Opslaan is niet gelukt") komen uit de statische
taalcatalogus, zonder catalogus NL. Het telefoonvoorbeeld bij wachtwoord instellen is in NL
"06 12345678", in EN/DE/FR "+31 6 12345678". Test: `shop.tests_language_mijn_gegevens`,
`shop.tests_language_wachtwoordformulier`, browser `account-instellingen-talen.spec.js`.

Bestelherinnering aanzetten en uitschrijven (batch 29T013, K05): `herinnering_activeren.html` en
`herinnering_uitgeschreven.html` in de paginataal; `reminder_activate_view` geeft de weekdag uit `WEEKDAYS` in de
actieve taal, zodat "Je ontvangt elke %(dag)s een herinnering." één zin blijft. Test:
`accounts.tests.test_language_herinnering`.

Afmelden per mailsoort (batch 29T014, K05): `mail_afmelden.html` (bevestigen, afgemeld, ongeldig) in de
paginataal; de labels in `SOORT_LABELS` zijn `pgettext_lazy("mailsoort", …)`, meervouden zonder lidwoord die in
beide zinnen passen. Test: `accounts.tests_language_mail_afmelden`.

Herroepen stap 1 en 2 (batch 75T001, K09): `herroepen.html` (tabtitel, noscript, uitleg, velden, keuzestap,
knoppen) en de voetregel `_herroepen_voetregel.html` in de paginataal; de wettelijke betekenis volgt de
begrippenlijst (withdraw, widerrufen, se rétracter). Test: `shop.tests_language_herroepen`.

Herroepen staten (batch 75T002, K09): de staten "niets" en "ontvangen" in `herroepen.html` ("Ontvangen op
%(tijdstip)s." met het lege `<strong data-ontvangen>` als veilige parameter) en de vaste fout- en wachtteksten
van `herroepen.js` uit de JS-catalogus. API-fouten en het tijdstip volgen met de API. Test:
`shop.tests_language_herroepen`.

Weigerredenen vaste bestelling (batch 61T029, K07): de klantredenen in `self_start.py` (100% korting, kost
niets, kost iets, bakkerij bezorgt niet, toonbank) en `REASON_WIJZIGING_KOST_IETS` staan als `gettext_noop`;
elke raise- of returnplek vertaalt in de taal van het verzoek. Bakkerredenen (bezorgadres op de klantkaart,
verzendkostenproduct) blijven NL. Test: `recurring_orders.tests_language_weigerredenen`.

Machtiging bevestigd, hulpdeel (batch 78T015, C03): "Je regelt het verder zelf" in
`recurring_mandate_confirmed.html` in de mailtaal; de knopnamen komen uit de msgids van de knoppen in het
account, de uitleg erachter heeft context `uitleg knop`, de beelden blijven NL met vertaalde alt-tekst. De
incassozin onderaan blijft NL. Test: `notifications.tests_language_machtiging_hulpdeel`.

Mailbasis-rest (batch 73T007, C01): "(eenmalig)" en "(cadeau)" (context `bestelregel`) in
`_product_rows.html`, de receptenregel en de platformkop "Tip van de bakker" (zonder eigen kop) in de
mailtaal. Test: `notifications.tests_language_mailbasis_rest`.

Betaalwijzen en contactregels (batch 65T006, D01): `_METHODE_NAMEN` in `invoice_context.py` met
`pgettext_lazy("betaalwijze", …)` (merknamen blijven), terugval "Online" en "Tel:"/"Email:" in het
bedrijfsblok van `orders/pdf/shared.py` in de documenttaal. De pakbon (D04) heeft nog geen documenttaal. Test:
`orders.tests_language_betaalwijzen`.

Over ons en kleine resten (batch 44T008, K11): tabtitel van `about.html`, label en terugval-alt van
`_about_cards.html`, "Wijzig" in `_location_tile.html` en "prijs volgt" (uit djangojs overgenomen) in
`thema/secties/_prodkaart.html`. De rest van K11 is SEO of beheer. Test:
`shop.tests_language_over_ons_resten`.

Dagblokjes van de afhaallocatie (batch 44T009, K11/K03, vondst COMMIT_90): `open_day_labels` in de paginataal,
voluit via de weekdagnamen van Django ("Friday", "Freitag", "vendredi"), kort via `_day_abbr` ("Mo", "Lu"). NL
woordelijk ("vrijdag", "ma"); `open_days` blijft ongewijzigd. Geen nieuwe msgids. Test: `orders.tests_language_dagblokjes`.

Receptmail (batch 87T001, K12): `recept_download.html` en het onderwerp in `_renderers_recept.py` in de
presentatietaal van de mail (onderwerp onder `huidige_presentatietaal()`, buiten een mailrender NL);
receptnaam en korte tekst blijven letterlijk. Test: `notifications.tests_language_receptmail`.

Foutpagina niet gevonden (batch 26T010, G01): `404.html` en het winkelblok `_404_winkel.html` in de
paginataal. `winkel_dicht.html` draait vóór de auth-middleware met `lang="nl"` vast en wacht op de vraag of de
taal van de bezoeker daar bekend is. Test: `shop.tests_language_niet_gevonden`.

Receptpagina (batch 46T031, K02): kruimelpad, knoppen, koppen, "vanaf"-prijs, inhoudsopgave en het pdf-blok
van `winkel_recept.html` in de paginataal. Besluit productowner 2026-11-17 (1a): receptinhoud, tijden en de
kennislinks naar de watertemperatuur blijven NL met `lang="nl"`. Test: `shop.tests_language_receptpagina`.

Pakbon in de ordertaal (batch 65T007, D04; besluit productowner 2026-11-17, 2a): `build_packing_slip_context` bouwt
onder `Order.language` en zet `document_language`; de classic-renderer (losse en gebundelde pakbon) tekent
onder dezelfde taal. Titel, metaregels, tabelkoppen, totaalregel en adreslabels volgen de ordertaal; de taal
van de medewerker lekt niet. De flow-renderer (alleen vergelijkcommando) en `sort_label` (medewerkertekst)
blijven buiten. Test: `orders.tests_language_pakbon`.

Pakbon, betaal- en verzendregel (batch 65T008, D04): "Betaalwijze:" met de status uit
`packing_slip_payment_text` en de verzendregel uit `shipping_label` in de ordertaal; in de backoffice volgt
dezelfde status de taal van de medewerker. Test: `orders.tests_language_pakbon`.

Onderwerp wachtwoordmail (batch 77T016, C02): `send_password_link` vertaalt het onderwerp ("Wachtwoord
herstellen", "Wachtwoord instellen", "Welkom bij %(naam)s") in de taal van de vastgelegde mailcontext,
dezelfde als de mail. Vrije tekst (backoffice-klantpagina) blijft letterlijk. Test:
`accounts.tests_language_wachtwoordlink_onderwerp`.

Vaste bestelling aangepast, rijen (batch 78T016, C03): de tabel "Wat er verandert" in
`recurring_schedule_changed.py` (labels, ritme, data, "3x erbij", "eraf", "vervalt, …") in de mailtaal via
`@_in_mailtaal`, `_dagnamen` en `dag_datum_taal`; productnamen letterlijk. Test:
`notifications.tests_language_vaste_bestelling_aangepast`.

Vaste bestelling aangepast, zinnen (batch 78T017, C03): onderwerp, preheader, kaartintro en de vanaf-zinnen
("Dit geldt vanaf …", "Je leveringen op … blijven zoals ze waren.") in de mailtaal, met de bestaande weekdag-
meervouden en opsomming. Test: `notifications.tests_language_vaste_bestelling_aangepast`.

Vaste bestelling aangepast, sjabloon (batch 78T018, C03): banner, aanhef, intro (klant of bakkerij), kop en de
zes zinnen over de klaarstaande bestelling in `recurring_schedule_changed.html` in de mailtaal; de hele mail
is nu meertalig. Test: `notifications.tests_language_vaste_bestelling_aangepast`.

Bestelling staat klaar, context (batch 78T019, C03): onderwerp, preheader, leverdag, wijzigmoment en ritme van
`vaste_bestelling_klaar.py` in de mailtaal; `ritme_tekst` volgt de actieve taal, dus ook de agenda ("Vaste
bestelling, %(ritme)s"). De uitleg als niet alles paste blijft nog NL. Test:
`notifications.tests_language_bestelling_klaar`.

Bestelling staat klaar, sjabloon (batch 78T020, C03): `auto_recurring_order_created.html` en de uitleg als
niet alles paste (`niet_ingepland.py`) in de mailtaal; op de agenda volgt dezelfde uitleg de paginataal, met
dag en moment in die taal. Test: `notifications.tests_language_bestelling_klaar`.

Cadeaumails, taal en onderwerpen (batch 78T021, C03, besluit productowner 2026-11-18, 1a): `schedule_gift_mail` legt de
taal van het verzoek vast (aanmelden, bevestigklik, opnieuw sturen: de ontvanger zelf; doorgeven: de gever, zoals
het voorbeeld dat hij zag) en geeft de cadeaumail een `CommunicationContext` met de delivery-sleutel als event-ID;
de doorgeefmail (cron) volgt de taal van de cadeaubestelling. Onderwerpen en knoppen uit Python in de mailtaal.
Test: `gifts.tests_services_mail_language`.

Bevestigmail van de cadeau-aanmelding (batch 78T022, C03): `gift_signup_confirm.html` en `.txt` in de mailtaal; de
persoonlijke alinea van de campagne is eigen inhoud en blijft NL met `lang="nl"`. Test:
`gifts.tests_services_mail_language`.

Cadeaumail, kop en aanhef (batch 78T023, C03): preheader, kicker, kop, aanhef, uitleg en alt-tekst van
`gift_received.html` in de mailtaal, voor aanmelding en doorgegeven cadeau (gever als plaatshouder); het voorbeeld
voor de gever rendert in zijn paginataal. NL byte-gelijk. Test: `gifts.tests_services_mail_language`.

Cadeaumail, code en slot (batch 78T024, C03): codekop, voorwaarden met de laatste besteldag (`taaldatum`, DE met
punt), groet, nieuwsbriefzin en voetregels van `gift_received.html` plus de hele platte tekst (`gift_received.txt`,
met afmeldregel) in de mailtaal. NL byte-gelijk; de cadeaumail is af. Test: `gifts.tests_services_mail_language`.

Doorgeefmail van het cadeau (batch 78T025, C03): `gift_forward.html` en `.txt` in de taal van de cadeaubestelling,
de laatste doorgeefdag via `taaldatum`, de knoptekst via `translate ... as`. De cadeaumails zijn daarmee af. Test:
`gifts.tests_services_mail_language`.

Retour aanmelden (batch 75T003, K09): `_retour_aanmelden.html` op de statuspagina in de paginataal; aria-label
en aantalopties met productnaam of aantal via `blocktranslate asvar` en split/join. Test:
`shop.tests_language_retourblok`.

Retourstatus en meldingen (batch 75T004, K09): `retour_statuslabel` (context `retourstatus`) voor statuspagina en
retour-API, de 404-zinnen van die API en de meldingen van `retour.js` in de taal van de klant; de modellabels van
`RetourStatus` blijven NL (backoffice). Test: `orders.tests_services_language_retourstatus`.

Retour weigerzinnen (batch 75T005, K09): de weigerzinnen van `meld_retour_aan` en de dubbele-keuzefout van de
retour- en herroepserializer in de taal van de klant; productnaam als `%(naam)s`. Test:
`orders.tests_services_language_retourfouten`.

Herroepen weigerzinnen (batch 75T006, K09): opzoeken, sleutel, termijn en keuze in `herroeping.py` plus rem en
beveiligingscontrole van de herroep-API in de taal van de klant; constanten als `gettext_noop`, vertaald bij
het weigeren. Bel en verzendstap (bakker) blijven NL. Test: `orders.tests_services_language_herroepfouten`.

Herroepen JS (batch 75T007, K09): bestelregel met datum in de paginataal, bevestigingsregel en aria-label van
de aantalkeuze als hele zinnen met waarden (split/join), plus de twee formuliermeldingen uit de JS-catalogus.
Test: `shop.tests_language_herroepen`.

Verzendreden en deurmelding (batch 75T008, K09): de reden van `bepaal_verzending` (mand en checkout, via de
verzendquote-API) in de taal van de klant; `deur-post.js` als één meervoudszin met `%(namen)s` uit de JS-
catalogus. Test: `orders.tests_services_language_verzendsoort`.

Foutpagina's 403 (batch 26T011, G01): `webshop/403.html` (snelheidsrem) en `webshop/403_csrf.html` (verlopen
formulier) in de paginataal; de CSRF-uitleg als drie hele zinnen. Test: `shop.tests_language_foutpaginas`.

Serverfout (batch 26T012, G01): `500.html` in de actieve taal, ook zonder request-context; `<html lang>` volgt
de taal met NL als terugval. Test: `shop.tests_language_serverfout`.

Bestelling onderweg (batch 76T001, C04): `build_order_shipped_context` in de mailtaal (`@_in_mailtaal`),
sjabloon `order_shipped.html` met `{% mailtaal %}` per blok; de vier stappen van `verzendmails._stappen` met
context `verzendstap`. De posttekst van de bakkerij of uit `STANDAARD` blijft NL zolang er geen vertaling is.
Test: `notifications.tests_language_bestelling_onderweg`.

Redenen niet te herroepen (batch 75T009, K09): `herroepbare_regels` zet `reden_niet_kiesbaar` ("valt niet
onder de bedenktijd", "al herroepen of teruggestuurd") in de actieve taal; de opzoek-API stuurt die naar
`herroepen.js`. Constanten als `gettext_noop`. Test: `orders.tests_services_language_bedenktijdredenen`.

Gratis retourcode (batch 76T002, C04): `_mail_code` legt een directe ordermailcontext vast en rendert
onderwerp, knop en sjabloon `retour_code.html` onder die taal; zonder context NL, nooit de taal van de bakker.
Codezin als meervoud op `GELDIG_DAGEN`. Test: `orders.tests_services_language_retourcode_mail`.

Retour aangemeld (batch 76T003, C04): `render_retour_aangemeld` met `@_in_mailtaal`; onderwerp, knop en
labelprijs (`_format_price` plus `mail_bedrag`) in de mailtaal, sjabloon `retour_aangemeld.html` met `{%
mailtaal %}`. Productregels letterlijk. Test: `notifications.tests_language_retour_aangemeld`.

Retourlabel (batch 76T004, C04): `render_retour_label` met `@_in_mailtaal`; onderwerp en knop in de mailtaal,
sjabloon `retour_label.html` met `{% mailtaal %}`. Bijlagenaam en productregels gelijk. Test:
`notifications.tests_language_retourlabel`.

Retour ontvangen (batch 76T005, C04): `render_retour_terugbetaald` met `@_in_mailtaal`; onderwerp en bedrag
(`_format_price` plus `mail_bedrag`) in de mailtaal, sjabloon `retour_terugbetaald.html` met `{% mailtaal %}`,
ook de knop. Test: `notifications.tests_language_retour_ontvangen`.

Herroepingsmail context (batch 76T006, C04): `build_herroeping_ontvangen_context` met `@_in_mailtaal`;
onderwerp, preheader, stappen (context `herroepstap`), labelzin met prijs en knop in de mailtaal.
`ontvangen_tekst` is één zin `%(datum)s om %(tijd)s` in de actieve taal (ook op de herroeppagina). Test:
`notifications.tests_language_herroepingsmail_context`.

Herroepingsmail sjabloon (batch 76T007, C04): `herroeping_ontvangen.html` zet alle vaste tekst in één `{%
mailtaal %}`-blok; vervolgzin per situatie als één variabele, toelichting van de klant letterlijk via
`blocktranslate` (ge-escaped). Test: `notifications.tests_language_herroepingsmail`.

Factuurmail HTML (batch 76T008, C04): `send_invoice_email` rendert onder `presentatietaal` (was
`translation.override`); onderwerp via `factuur_onderwerp`, "Beste klant," via `klant_zonder_naam`. Incasso-
vooraankondiging blijft NL (wacht op de productowner). Test: `orders.tests_services_language_factuurmail`.

Factuurmail platte tekst (batch 76T009, C04): `invoice_email.txt` in één `{% mailtaal %}`-blok met de msgids
van 76T008; labels van het betaalblok niet meer met spaties uitgelijnd. Test:
`orders.tests_language_factuurmail_tekst`.

Creditmail HTML (batch 76T010, C04): `send_credit_note_email` legt nu een vaste context vast (`credit-
send:<id>`, taal van de creditfactuur) en rendert onder `presentatietaal`; onderwerp via
`creditfactuur_onderwerp`, bedrag via `_format_price` en `mailbedrag`. Test:
`orders.tests_services_language_creditmail`.

Creditmail platte tekst (batch 76T011, C04): `credit_note_email.txt` in één `{% mailtaal %}`-blok met de
msgids van 76T010; kop via "Creditfactuur"|upper, bedrag via `mailbedrag:"teken_spatie"` (NL "€ 5,42"). Test:
`orders.tests_language_creditmail_tekst`.

Betalingsherinnering kop (batch 76T013, C04): onderwerp (`reminder_subject`), preheader en banner van trede 1
en 2 in de mailtaal. De aanmaning (trede 3) bleef toen NL; sinds 76T022 ook in de mailtaal (zie onder).
Test: `orders.tests_services_language_herinnering`.

Betalingsherinnering alinea's (batch 76T014, C04): aanhef, alinea's, knop, betaalblok en kruisingszin van
trede 1 en 2 in de mailtaal; dagen via `blocktranslate count` (NL "1 dag" in plaats van "1 dagen").
Aanmaningszinnen letterlijk NL. Test: `orders.tests_language_herinnering_alineas`.

Betalingsherinnering platte tekst (batch 76T015, C04): `invoice_reminder.txt` in één `{% mailtaal %}`-blok;
aanmaningszinnen letterlijk NL en in elke factuurtaal gelijk. Test: `orders.tests_language_herinnering_tekst`.

Bestelherinnering (batch 77T017, C02): `send_order_reminder` legt een vaste context in de taal van de klant
vast en bouwt datum en context onder `presentatietaal`; `build_order_reminder_context` onder `@_in_mailtaal`,
besteldag in de mailtaal (DE "Freitag, 7. Juni"). Test: `accounts.tests_services_language_bestelherinnering`.

Verzendmails bij post (batch 76T016, C04, besluit productowner 2026-11-17 3a): standaardtekst en onderwerpen in de
mailtaal; `tekst_in_taal` geeft per deel de taal van de tekst, `mail_waarden(taal=)` zet de dagwoorden in die
taal. Een eigen tekst zonder vertaling blijft NL met NL-dagwoorden. Backoffice blijft NL. Test:
`notifications.tests_language_verzendmail_standaard`.

Ingepakt-mail (batch 76T017, C04): banner, koppen met `dagkoppen(order)`, brievenbuszin en preheader in de
mailtaal; terugvallen en opsomming in de taal van de tekst. Test:
`notifications.tests_services_language_ingepaktmail`.

Aanbod vaste bestelling in de afhaalbevestiging (batch 77T019, C02): kop, uitleg, kenmerkregels met
factuurritme (`factuurritme_taal`), knop en slotzin in de mailtaal; ritme en zin zijn één msgid ("%(ritme)s
een factuur."). Een cadeaubestelling zonder bedrag toont "Betaling"/"Niets te betalen" in de mailtaal. Test:
`notifications.tests_language_aanbod_bevestiging`.

Welkomstmail klant, context (batch 77T020, C02): onderwerp, preheader, knop, de voordelen ("Wat kun je met je
account?") en de dagknoppen (korte dagnaam via `date_format(…, "D")`) in de mailtaal; het directe pad bouwt de
context onder de taal van de vaste context `welcome-consumer:<id>`. `_account_voordelen` via `gettext`, ook in
de nog NL-sjabloon `account_welcome.html` (daar buiten een mailrender NL). Test:
`accounts.tests_services_language_welkom_context`.

Welkomstmail klant, sjabloon (batch 77T021, C02): banner, intro, inloggegevens, "Wachtwoord vergeten?" met
link, lijstkop, herinneringsblok, contactkop en de reden in de voet in de mailtaal. Test:
`accounts.tests_services_language_welkom_context`.

Wachtwoord-, uitnodigings- en activatiemail (batch 77T022, C02): `account_welcome.html` stond buiten de
bronset (vondst ronde 12). Onderwerp, preheader, knop, aanhef, contactkop en de reden in de voet in de mailtaal; alle vier de directe paden bouwen de context onder de taal van de vaste context. De
migratiemail (beheercommando) blijft NL. Test: `accounts.tests_services_language_accountmail`.

Accountmail intro (batch 77T023, C02): intro per variant (migratie, activatie, uitnodiging, welkom), het blok
"Je accountgegevens" en de uitlegzin in de mailtaal. Test: `accounts.tests_services_language_accountmail`.

Accountmail slot (batch 77T024, C02): betaaltermijn (meervoud; NL "1 dag" in plaats van "1 dagen"), lijstkop,
migratieblok en de geldigheid van de link in de mailtaal; `account_welcome.html` heeft geen open teksten meer.
Test: `accounts.tests_services_language_accountmail`.

Inloglinkmail (batch 77T025, C02): `magic_link_login.html` en de context in `magic_link.py` stonden buiten de
bronset (vondst ronde 12). Onderwerp, preheader, aanhef, zinnen, knop, geldigheid en voet in de mailtaal;
zonder vaste context NL, nooit de taal van het request. Test: `accounts.tests_services_language_inloglink`.

Duitse datums accountpagina's (fix 76T019): "Mijn bestellingen", de orderkaart, wijzigen en de kaart en het
extra blok van de vaste bestelling gebruiken `|taaldatum`: DE "Freitag, 8. Mai", "Dienstag, 5. Mai, 18:00";
NL, EN en FR ongewijzigd. Test: `shop.tests_language_agendarij`.

EN en FR zonder voorloopnul (fix 76T020, besluit productowner 2026-11-17): `taalformaat` maakt van `d` voor een maandnaam
`j`, dus "Friday 8 May", "vendredi 8 mai" op de kaart en het extra blok van de vaste bestelling. NL blijft "vrijdag
08 mei", DE "Freitag, 8. Mai"; cijferdatums houden hun nul. Test: `core.tests_language_dates`.

Juridische incassobatch (besluit productowner 2026-11-18, concept met termen uit de begrippenlijst). Incassoblok van de
checkout (batch 49T042, K03): kop "Je stelt een vaste bestelling in.", de zes uitlegblokken per klanttype en de
melding zonder geschikte betaalwijze in `_pay_section.html` in de paginataal; NL woordelijk gelijk. Test:
`shop.tests_language_checkout_incassoblok`.

Bevestigpagina vaste bestelling (batch 61T030, K07): uitleg onder "Zo werkt betalen", het akkoord en de fout zonder
vinkje (`MandateConfirmForm.AKKOORD_VEREIST`) in de paginataal. Het akkoord komt uit één bron,
`mandate_promise_text` (`recurring_orders/services/mandate_confirm.py`), voor de pagina en voor het bewijs: de
snapshot bewaart sindsdien de getoonde zin met bakkerijnaam, `belofte_versie` en `tekst_taal` (de taal waarin de zin
echt getoond is, `getoonde_taal` in `consent.py`). Oudere bewijzen dragen nog de zin zonder naam en `tekst_taal`
"nl"; ze blijven ongewijzigd. Test: `shop.tests_language_bevestigpagina_akkoord`.

Toestemmingsvink checkout (batch 61T031, K03/K07): de zin bij het vinkje (`consent_text_for`) en de fout zonder vinkje
(server en `checkout-recurring.js`, zelfde msgid) in de paginataal. Het bewijs (`build_consent_snapshot`) bouwt de zin in
de taal van de bestelling en bewaart `tekst`, `tekst_taal` en `versie` van die taal (`DIRECT_DEBIT_CONSENT_VERSIONS`: NL
2026-09-13 ongewijzigd, EN/DE/FR 2026-11-18); zonder vertaling NL met de NL-versie. NL-bewijs is byte-gelijk aan
september; opgeslagen bewijzen blijven zoals ze zijn. Wijzig je een vertaling, verhoog dan de versie van die taal (de
test pint de tekst per taal). Tests: `recurring_orders.tests_services_consent_language`,
`shop.tests_language_checkout_toestemming`.

Incassozinnen in klantmails (batch 76T021, C03/C04): de slotzin van "Je vaste bestelling is bevestigd" en de
vooraankondiging in de factuurmail (HTML en platte tekst) in de mailtaal; termijn "2 dagen" ongewijzigd (besluit
productowner 2026-11-18, 4a). Test: `notifications.tests_language_incassozinnen`.

Aanmaning (batch 76T022, C04, besluit productowner 2026-11-18, 3a): trede 3 in de mailtaal zoals trede 1 en 2, met EN "Final
reminder", DE "Mahnung", FR "Dernier rappel"; datums via `taaldatum`, meervoud via `blocktranslate count` (NL "1 dag").
De NL-uitzondering uit 76T013 t/m 76T015 is weg. Test: `orders.tests_services_language_herinnering`.

Bedrag in herinnering en aanmaning (fix 76T023, C04): het getal na "EUR" in alle drie de treden (zin en regel
"Bedrag", HTML en platte tekst) via het filter `mailgetal` in de getalnotatie van de mailtaal: EN "1,234.50", DE
"1.234,50", FR "1 234,50". NL blijft "EUR 10.83" (met punt, gemeld); de factuurmail deelt `total_incl_vat` en is
niet geraakt. Test: `orders.tests_services_language_herinnering`.

Bedrag in de factuurmail en NL met komma (fix 76T024, C04, besluit productowner 2026-11-18, 2a): `mailgetal` ook op
preheader, zin en regel "Bedrag" van `invoice_email.html` en `.txt`; NL schrijft nu "EUR 10,83" (komma, geen
duizendtalscheiding), in factuur-, herinnerings- en aanmaningsmail. De creditmail houdt zijn punt (geen besluit).
Test: `orders.tests_services_language_factuurmail`.

Bedrag in de creditmail (fix 76T025, C04, besluit productowner 2026-11-18, 1a): `mailgetal` ook op "Te crediteren"
(`credit_amount`) en de gecrediteerde regels (`line.amount`) van `credit_note_email.html` en `.txt`; NL "EUR 5,42",
EN "EUR 5.42", DE "EUR 1.234,50", FR "EUR 1 234,50", net als de factuurmail. Test:
`orders.tests_services_language_creditmail`.

Duitse datums (fix 76T018): `core/language_dates.py` (`taalformaat`, `taaldatum`) en het filter `|taaldatum`
(`core_tags`) zetten een NL-datumformaat in het Duits om naar "Donnerstag, 7. Mai", "8. Oktober 2026" en kort
"Do 7. Mai"; NL, EN en FR ongewijzigd. Toegepast in `_format_dutch_date` (afhaal-, wijzigings- en
verzendmails), factuur- en herinneringsmail (alle treden, de aanmaning sinds 76T022), sluitingsmails vaste
bestelling, bevestigingspagina, betaalpagina factuur, agenda op de homepage en keurings- en oogstdatum. Nieuwe
datumplekken in klantcode gebruiken deze helper. Test: `core.tests_language_dates`.

Productprijs bestelherinnering (fix 77T018, C02): "In de schijnwerpers" toont de prijs als bedrag van de
mailtaal (`mailbedrag`): NL "€ 12,50" in plaats van "€ 12.50", EN "€12.50", DE en FR "12,50 €".
`_get_featured_products` gebruikt `_format_price` en draait in het direct pad binnen `presentatietaal`. Test:
`accounts.tests_services_language_bestelherinnering`.

Ontvangstmoment Duits (fix 76T012, C04): `ontvangen_tekst` gebruikt in het Duits `l, j. F Y` ("Donnerstag, 8.
Oktober 2026 um 14:32"); NL, EN en FR ongewijzigd. Test:
`notifications.tests_language_herroepingsmail_context`.

Bestellingen (`bestellingen.html`, K06 vanaf 51T001) volgt ook de taalvoorkeur van de ingelogde klant.
Weekdagen in de herinneringszinnen komen uit Django (`WEEKDAYS`, in NL "maandag" t/m "zondag"); een
opsomming van dagen gaat via `pgettext("opsomming", "%(reeks)s en %(laatste)s")`. Het welkomstvenster
krijgt de zeven dagnamen als JSON van de server en valt terug op `dagnaam` uit de link.
De orderkaart leest uit `orders/services/account_orders_overview.py` een hele regel met datum
(`past_line`, "Afgehaald op 10 mei 2026") en locatielabels in de actieve taal; het relatieve label
(`relative_label_text`) ook, dus ook in de lade van een geplande levering.
De meldingen van de component `bestellingen` (herinnering aan/uit, "%(naam)s toegevoegd aan
winkelwagen" als hele zin) komen uit de statische taalcatalogus, zonder catalogus NL.
Test: `shop.tests_language_bestellingen`, browser `account-bestellingen-meldingen.spec.js`.

De wijzigpagina van een bestelling (`order_edit.html`, K06 vanaf 51T006) volgt de taalvoorkeur van de
ingelogde klant. De dag in de banner "Dit geldt alleen voor je bestelling van ..." (`_kort_dag`)
staat in de actieve taal (EN "Fri 8 May"); NL blijft "vr 8 mei". Voorbij de wijziggrens staat het
moment "Wijzigen kon tot ..." via `moment_tekst_taal` in de paginataal (51T007).
Bedragen in "Wat je hebt besteld" en bij een cadeaubestelling gaan via het filter `bedrag`
(51T008); de kalender gebruikt de korte weekdagen met context "weekdag kort".
In de bewerkbare staat staat de datum voluit in de paginataal (`datumTekst` in `order_edit.js`) en
gaat het contantbedrag via `euro()` (51T009). De gedeelde productkiezer `_add_product_modal.html`
vertaalt zijn eigen standaardteksten; een zin met een Alpine-waarde (zoekterm, bedrag) staat als
hele zin in `x-text` met een vervangfunctie, zodat de waarde letterlijk blijft.
De modal "Maak een vaste afspraak" (51T010) staat op twee plekken met dezelfde msgids; de
weekdagknoppen gebruiken de korte weekdagen ("weekdag kort"), de verstuurde waarden blijven gelijk.
De betaalkeuze van die modal en de meldingen van `order_edit.js` (toasts, statusfouten als
hele zin met `%(status)s`) volgen de taal via de catalogus; zonder catalogus NL (51T011, browser-unit
`order-edit-meldingen.spec.js`).
Test: `shop.tests_language_wijzigpagina_regels`.
Weigert de server een wijziging, dan staat `detail` in de taal van de aanvraag (51T012):
`INVOICED_LINES_LOCKED` en de prepaid-teksten zijn `gettext_noop`-constanten die bij het weigeren
vertaald worden (de kassa houdt de NL-constante); de gesloten dag staat in de korte datum van de taal.
Test: `orders.tests_language_wijzigfouten`.
De eigen validatieteksten van `orders/api/order_edit_serializers.py` volgen ook de taal van de
aanvraag (51T013); doorgegeven meldingen uit gedeelde services (capaciteit, productregels, boeking,
tijdsblok, vaste bestelling) blijven NL tot hun eigen groep. Test: `orders.tests_language_wijzigvalidatie`.
De kaart "Je bestelling staat nog open" na terugkomst uit Mollie (partial, `checkout-open-order.js`
en de fouten van `/api/open-order/`) volgt de paginataal (51T014). Tests: `shop.tests_language_open_order`,
browser-unit `checkout-open-order-taal.spec.js`.

De betaalwijze op de orderkaart in Mijn bestellingen (51T015, vondst COMMIT_90) volgt de paginataal via een eigen
property `klant_betaalwijze_label` ("Cash / card", "Keine Zahlung nötig"); `payment_method_label` blijft NL voor
backoffice, kassa en bakkersmail. Test: `shop.tests_language_betaalwijze_orderkaart`.
Vaste bestelling (K07): `recurring.js` bouwt de ritmezin en klantmeldingen in de paginataal via
`_rec.gettext`, de datum volgt `<html lang>` (61T001); zonder catalogus (backoffice) blijft alles NL.
Test: browser-unit `recurring-taal.spec.js`.
Het uitlegblok (`_recurring_explain.html`) staat in de paginataal (61T002): bedrag via `bedrag` op
`RecurringExplain.totaal`, voegwoord uit de gedeelde opsommingszin; `bedrag_tekst` blijft NL voor de
mails. Nog NL: "Je betaalt %(ritme)s op rekening." (factuurritme, C03). Test: `shop.tests_language_uitlegblok`.
Test: `shop.tests_language_wijzigpagina`.
Checkoutkeuze vaste bestelling in de paginataal (61T003); de bedragzin is die van 61T002, `strong_delen`
splitst hem rond het vette deel dat de browser vult. Test: `shop.tests_language_checkout_vaste_bestelling`.
`checkout-recurring.js` bouwt ritmezin, datum en opsomming in de paginataal (61T004); de weekdagknoppen
komen uit de template. Nog NL: `CONSENT_REQUIRED` (incassotoestemming). Test: `checkout-recurring-taal.spec.js`.
De agendarij in Mijn bestellingen staat in de paginataal (61T005); agendawoorden als NL-bron (`gettext_noop`
in `klant_status.py`), vertaald in de template; de korte dag via `_kort_taal`. Nog NL: ritmeregel en lade.
De kaart van de vaste bestelling (kop en inhoud) staat in de paginataal (61T006); de dagsetzin via de Django-
weekdagnamen, bedragen via `bedrag`. Knoppen, wachtzin, extra-venster en statuschip volgen (61T007); de
chip via `_klant_label` in de view, `schedule_state` blijft NL voor het bakkerspaneel. Het bewerkpaneel
volgt (61T008): weekdagknoppen uit de korte weekdagen met `|lower`, het interval via `strong_delen`,
het regelbedrag via `euro()`. `recurring_edit.js` zet datumknop, datumhint en foutmeldingen in de
paginataal (61T009, helper `_recEdit`). De meldingen na opslaan volgen (61T010); de server levert
`datum_tekst` via `dag_datum_taal` en de reden "dicht of vol" in de taal van het verzoek, `dag_datum` blijft NL voor previews en mails. Het pauzevenster volgt (61T011): vaste teksten, statuswoorden
in `x-data` via `escapejs` en `resume_tekst` via `dag_datum_taal`; knop, ook-niet-zin en de gedeelde orderkaart
volgen (61T012, `bedrag_tekst` naast `bedrag`); de betaalwijze op de kaart blijft NL (gedeeld gat). Sla over volgt (61T013): titel en
knoppen uit `recurring_confirm.js`, de zinnen met een dag via `strong_delen`, dagen uit `skip_preview` via `dag_datum_taal`. Het blok "ligt al vast"
en de Hervat-bevestiging volgen (61T014, `hervat_tekst` via `dag_datum_taal`). De stop-bevestiging volgt (61T015): titels en knoppen
via `escapejs`, de Daarna-zin uit `stopDaarna()`, dagen uit `stop_preview` via `dag_datum_taal` en `datum_zin` voor een dag midden in een zin.
Het blok met eenmalige extra's op de kaart volgt (61T016); bedragen midden in een zin via `bedrag_heel` (notatie van
`bedrag`, met harde spaties), zodat een bedrag niet over twee regels breekt.
De vaste teksten van de leveringlade volgen (61T017); de stapperlabels als hele zin met `@@` op de plek van de
productnaam, ingevuld met split/join. De zinnen uit `lade_data` volgen (61T018): titel, eenmalig erbij, vol-zin (meervoud,
voegwoord via de opsomming), Wijzigen/Kiezen kan tot en de meldingen na opslaan; `_kort` en `_lijst` blijven NL voor
de mails. De zinnen met een weekdag-meervoud volgen (61T019): hele zinnen met `%(dagen)s`, het meervoud per taal via
`pgettext("weekdag meervoud", ...)`. De variant zonder weekdag volgt (61T020) met eigen zinnen, omdat "livraisons" in FR
vrouwelijk is. De bevestigpagina van de machtiging volgt (61T021) in de taal van het verzoek: vaste teksten, bedragen
per taal en de neutrale foutpagina. Nog NL tot het besluit over de incassotekst: de toestemmingszin, de betaaluitleg en
de waarden uit het bewijs (ritme, afhaalpunt, periode, eerste dag). Het blok vaste bestelling op de bevestigingspagina volgt deels
(61T022): de staten als gast, wachten op de betaling, niet kunnen starten en niet aangezet. Wachten op de machtiging
en de ritmezin volgen (61T024): `_return_sentence` geeft per ritme een hele zin, met meervoud voor "om de %(n)s dagen". De terugkeerpagina na iDEAL bij de machtiging volgt (61T023): gelukt,
mislukt en de knop naar de webshop in de taal van het verzoek.
De activatiepagina van een vaste bestelling als gast volgt met haar meldingen (61T025): ongeldig, verlopen, ander account,
adres elders (twee hele zinnen, met en zonder telefoonnummer) en niet beschikbaar.
De geslaagde staat en de bevestigklik volgen (61T026): `recurring_orders/services/activatie_ritme.py` geeft ritme en eerste
dag als hele zin in de actieve taal; NL is bytegelijk aan `ritme_label` plus `format_date_nl`, die voor mails en bewijs
ongewijzigd blijven. Nog NL: titel en intro van het accountformulier.
Het accountformulier volgt ook (61T027): titel, intro en knop; de verbindingsmelding van "Eenmalig erbij"
(`recurring_extra.js`) gebruikt de bestaande vertaling.
De weigerteksten van de lade (61T028) staan in de taal van de klant of medewerker: `levering_scope.py`,
`VERANDERD_MELDING` (gettext_noop, vertaald bij het weigeren in skip, pauze, stop en lade) en de lege-bestelling-melding
van `vaste_bestelling_wijzig.py`. Een afhaalpuntnaam blijft letterlijk (placeholder).

De kassa-API van tafels, zaal, bewaarde mandjes (`held_cart.py`) en reserveringsmeldingen geeft haar JSON-meldingen
in de taal van de kassamedewerker (BO02T080); de foutteksten van de tafeldiensten volgen bestand voor bestand (klaar: `tafel_betalen.py`, BO02T085; `tafelplan.py`, BO02T086 t/m BO02T089; `tafel_samenvoegen.py`, BO02T090; `tafel_annuleren.py`, BO02T091; `floorplan.py`, BO02T092; `UpsellError` in `upsell.py`, BO02T093); ook `PickupSettleError` en `AfhaalEditError` volgen de taal van de medewerker (BO02T094, BO02T095, BO02T102); de validatiefouten van `kassa/serializers.py` volgen dezelfde taal (BO02T096 t/m BO02T098), net als de foutteksten van de retourdienst (`retour.py`, BO02T099); de meldingen van `ReceiptEmailForm` op de bedankpagina volgen de taal van de bezoeker (BO02T100); de betaalwijze op de bedankpagina is vertaald voor zover het geen merknaam is (BO02T101).
De foutteksten van de gedeelde kassadiensten (`checkout.py`, `pin_sale.py`, `counter_payment_service.py`, `losse_bon.py`) volgen de taal van de kassamedewerker
(BO02T081, BO02T082).

Productie (onderdeel 03): het scherm Winkelvoorraad nu en zijn foutteksten (`winkelstand.py`, `WinkelTellingForm`) volgen de taal
van de medewerker (BO03T001 t/m BO03T003); de productiematrix met dag-quickview, kopieer-modal en hun scripts volgt de taal van de medewerker
(BO03T004 t/m BO03T013, ook de meldingen van `views_qv.py` en `CopyStockForm`); `ruimte.py` en het ballonnetje van de Ruimte-kolom wachten op het
vakwoord deegpot.

Uitrol en onderhoud (COMMIT_96, lokaal deel): [runbook](../runbooks/meertaligheid.md) met de
echte migratielijst, feature-server-E2E, de volgorde vlag na workers en cron-whitelist,
uitrolvolgorde, terugval en tekstonderhoud; het bewijsmanifest staat in
releasebewijs. Er is niets uitgerold.

Bestelschermen (onderdeel 04): de statuslabels, het ordertype en de betaalwijze van `Order` (model-`choices`) en de korte statuslabels van de lijst-API volgen de paginataal; de opgeslagen waarde blijft ongewijzigd en er is geen migratie nodig. De meldingen en formulierfouten van de bulkacties en verzendacties in de bestellijst volgen ook de paginataal, evenals de weigerredenen van de verzend-, adres- en ingepakt-acties. De detailpagina van een bestelling (`orders/detail/`) wordt per scherm onderdeel vertaald; de kop, tabs, annuleringsnotitie, kindbanner, werkbalk, statusstappen en de kopjes van de statushistorie, de omschrijvingen van de wijzigingshistorie de tab Communicatie en de kaarten (info, betaling, opmerkingen, bestelregels, afhaalgegevens) van het tabblad Overzicht en hun bevestigmodals (datum-mail, vol tijdsblok, capaciteit) en de modals Status wijzigen, Terugzetten, Annuleren, Wijziging opslaan en Niet-opgeslagen wijzigingen volgen de paginataal, evenals de kaart Herroeping, de modal Details splitslog, de template-teksten van de verzendkaart, de retourkaarten, de meldingen van `order-detail.js` en de statusmeldingen van de detail- en bulkviews; het filter `status_label` geeft het statuslabel nu in de paginataal. De terugbetalingskaart en de splitflow (banners, succeskaart, splitslogs en de statussen van `SplitOperationLog`) volgen de paginataal, evenals de meldingen van `order-detail-split.js` en `mail-actions.js` en de foutmeldingen van het splitsen (`api/serializers/order_split.py` en `orders/services/order_split.py`), in de taal van het verzoek. Het scherm Nieuwe bestelling (`order_create.html`, `order-create.js`, de capaciteitsmodal, de meldingen van `orders/views/order_create.py` en de formulierfouten van `OrderCreateForm` en `NewCustomerForm`) volgt de paginataal. Vaste bestellingen (herhalingen): de ritmes (`FREQUENCY_CHOICES`) en betaalwijzen (`PAYMENT_METHOD_CHOICES`) zijn `gettext_lazy` en volgen de paginataal; de opgeslagen waarde en de migraties blijven gelijk. `ScheduleState.bakker_label` blijft de Nederlandse bron; de backoffice toont `bakker_status_label`. De telling onder de kop van het herhalingen-overzicht is vier hele zinnen; de uitzonderingen in het paneel (`bakker_overzicht`) en de meldingen van de mailknop volgen de taal van de medewerker. Het paneel van een vaste bestelling toont het ritme (`bakker_overzicht`) met dezelfde helpers als de mailkaart (`kaart_taal`), onder de presentatietaal van het scherm. De machtigingslabels en tooltips (`mandate_display`, ook op de klantkaart) en de melding in de wijzig-modal (`wijzig_formulier`) volgen de taal van de medewerker.

Factuurschermen (onderdeel 04): de factuurstatussen (`INVOICE_STATUS_LABELS`, lazy met context `factuurstatus`) en de stappen van de herinneringsautomaat (`STEP_LABELS`) volgen de paginataal van de medewerker; de factuur-PDF, de factuurmails en de statuscodes blijven ongemoeid.

Rapportage en limietenvenster (onderdelen 03 en 04): de rapportagepagina (`reports.html`, `reports.js`, `reports-chart.js`), de grafiekdagen en -maanden en de meldingen van de rapportage-API volgen de paginataal; CSV- en exportkolommen blijven Nederlands. Het limietenvenster (`_limits_modal.html`, `limits-modal.js`) bouwt zijn zinnen uit hele gettext-zinnen en toont datums en getallen in de paginataal; de uitleg bij de Ruimte-badge (`production/services/ruimte.py`) volgt de taal van de medewerker. De foutteksten van de kassa-factuurdienst (`kassa/services/factuur.py`) en het over-aantal (`kassa/services/leftover.py`) volgen de taal van het verzoek.

Weigerredenen van vaste bestellingen (onderdeel 04): de Nederlandse moduleconstanten (`REASON_*`, `DUPLICATE_SCHEDULE_MESSAGE`) blijven de bron, gemarkeerd met `gettext_noop`, en worden vertaald op het moment van tonen (`gettext(...)` in de serializers, de backoffice-orderdetail, de webshop-wijzigpagina, de checkout en de bestel-API). Vergelijkingen op de constante, logregels, de database en de mail aan de bakker blijven Nederlands. Dit geldt ook voor de machtigingsredenen van `recurring_orders/services/mandate.py` en `serializers_mandate.py`.

Productformulier (onderdeel 05): de veldfouten van het formulier (`api/serializers/product_mgmt.py`), de linkcontrole (`meer_info_url_fout`), de kenmerkfouten (`schoon_kenmerken`) en de meldingen van de categorie- en sorteer-API (`products/views.py`, `views_sort.py`) volgen de taal van de medewerker; de gedeelde voorraadmeldingen in `products/services/stock_write.py` en `bestelbaar.py` blijven Nederlands.

Cap-weigering (onderdeel 04): `CapacityError` en `CapacityProblem` (`orders/services/capacity_error.py`) houden `str(exc)`, `melding` en `bakker_melding` in het Nederlands voor logs en vergelijkingen. De webshop-API (`klant_tekst`), de backoffice-API's en de bestelpagina (`bakker_tekst`, `CapacityProblem.getoond`) bouwen dezelfde zin in de taal van het verzoek. `order-detail.js` herkent een cap-weigering aan `capacity_problems` in het antwoord, niet meer aan de Nederlandse zin.

Klanten (onderdeel 06): de klantenlijst met snelpaneel en scripts en de klantpagina (kop, tabbladen, periodes) volgen de taal van de medewerker; de tabbladlabels en periodenamen in `customers/services/customer_detail.py` zijn `gettext_noop` en worden bij het opbouwen van de context vertaald. Klantgegevens blijven zoals ingevoerd. De labels en uitleg van de per-klant instellingen (`accounts/services/overridable.py`) zijn `gettext_noop` en worden getoond in de taal van de medewerker (kaarten Bestel- en betaalinstellingen en Facturatie en betaling, afwijkingslijst van de klantenlijst, formulierlabel). De facturatiechip en de blokkade-/frequentiemeldingen van `accounts/services/facturatie_mode.py` zijn hele zinnen in de taal van de medewerker. Ook het scherm Klant aanmaken (`customer_create.html`), de formulierfouten van `CustomerCreateForm` en `CustomerEditForm` en de meldingen van `customers/views/crud.py` volgen die taal. De validatiefouten van de per-klant instellingen (`accounts/services/overridable.py`, `account_settings.py`), de melding van `customer_generate_invoice` en de foutmeldingen van de adres-reactiveer-API (`customers/api/email_actions_views.py`) staan in de taal van de medewerker; de technische melding `price_category_id is verplicht` in `views/api.py` en de tekst van `ReactivateNotAllowed` in de mailservice blijven Nederlands. De keuzelijsten van de klantinstellingen (`FULFILMENT_MODE_CHOICES`, `BEZORGDAG_KIEZEN_CHOICES`, `INVOICE_FREQUENCY_CHOICES_LIST`, `REMINDER_WEEKDAY_CHOICES` in `overridable.py`) zijn `gettext_lazy` en tonen hun label in de taal van het verzoek; de codes blijven gelijk. De tab Mail van de klantpagina en de tijdlijn tonen de soort mail (`EMAIL_TYPE_LABELS` in `notifications/services/email_type_labels.py`, waarden met `gettext_noop`; `label_for` vertaalt; de meeste soorten staan er al in, zie de voortgangstabel in BACKOFFICE_BATCHES.md). Het bestelzijpaneel vertaalt dezelfde soorten via `get_delivery_status_for_order` (labels in `notifications/constants.py`, `gettext_noop`, alle soorten vertaald behalve de pakbon-melding aan de bakker, een vakwoord dat nog moet worden vastgesteld); de mails naar de bakker zelf (`_get_email_label`) blijven Nederlands en de mailstatus (`email_event_label`, de constanten in `core/constants.py` blijven de Nederlandse bron) in de taal van de medewerker. Ook de meldingen van de klantacties (`customers/views/api.py`: archiveren, categorie, verwijderen; `customers/views/account.py`: account, notitie, instellingen, mailvoorkeuren) volgen die taal. De tab Tijdlijn volgt de taal van de medewerker: de zinnen en koppen worden bij het tonen opgebouwd uit gebeurtenissen (`customers/services/customer_timeline.py`, constanten met `gettext_noop`, hele zinnen met benoemde plaatshouders); teksten die in de database zijn bewaard (reactietekst van een beoordeling, de melding van een geweigerde bestelpoging) en klant-, product- en bestelnummers blijven zoals bewaard. De korte datum van de tijdlijn (`korte_datum`: "ma 5 okt") gebruikt eigen dag- en maandafkortingen per taal (context `tijdlijn weekdag` en `tijdlijn maand`); dezelfde functie en de mandjezin (`mandje_zin`, `bedrag_zin`) worden ook door het overzicht van geweigerde bestelpogingen gebruikt en volgen daar dus ook de taal van de medewerker. Geweigerde bestelpogingen met een bewaarde melding tonen die melding zoals bewaard. Bedragen in de tijdlijn volgen buiten het Nederlands de bedragnotatie van de taal (`bedrag_heel`). De mailregels (bezorgd, niet aangekomen, vertraagd, als spam gemeld) zijn hele zinnen met het mailsoort als plaatshouder.

Recepten en ingrediënten (onderdeel 07): de receptenlijst, het receptscherm, de ingrediëntenlijst, beide snelpanelen, de receptcategorieën en de Nederlandse foutmeldingen van de recept- en ingrediëntviews, -serializers en -services volgen de taal van de medewerker (`gettext` bij het opbouwen van de melding). De 14 wettelijke allergeenlabels in `core/constants.py` blijven Nederlands tot een eigen besluit; Engelstalige technische API-meldingen ("Recipe not found") zijn niet vertaald.

Instellingen (onderdeel 08, in uitvoering): de zijbalk en de tabbladen Bedrijf, Locaties en Medewerkers volgen de taal van de medewerker. De namen van groepen en tabbladen (`SETTINGS_SIDEBAR`) zijn `gettext_noop` en worden in `sidebar_for` vertaald. De rolnamen van een medewerker (`TenantStaff.ROLE_CHOICES`, Nederlands, ook voor mails en logboek) worden in de backoffice vertaald via `core/role_labels.py` (context `rol`). Fouten van de medewerkers-services (`staff_service.py`) en de 2FA-reset (`accounts/services/totp.py`) zijn hele zinnen in de taal van de aanvrager. De soorten locatie (`LOCATION_TYPE_CHOICES`) zijn `gettext_lazy` en tonen daardoor ook op de webshoppagina's in de taal van de bezoeker. Het tabblad Actiecodes volgt dezelfde taal: de meldingen en formulierfouten (`promotions/views_settings.py`, `forms.py`, `services/admin.py`, `reward_product_problem` in het model) zijn `gettext` of `gettext_lazy`; de constanten `DUPLICATE_CODE`, `IN_USE`, `CODE_ERROR` en `NOT_FOUND` zijn daardoor lazy teksten (`str(...)` in vergelijkingen). Sinds de kortingssoorten (merge van main, 18 nov 2026, BO10T001 t/m BO10T003) zijn ook de soortnamen (`PromoCode.KIND_CHOICES`, `gettext_lazy`), de soortfouten, `SATS_WITHOUT_BITCOIN` (lazy) en het lijstlabel `discount_label` in de taal van de bakker; de bedragnotatie (komma) volgt de Nederlandse rekenregel. Ook het tabblad Bestelproces volgt die taal: de keuzelijsten in `orders/forms.py` (`BEZORGDAG_KEUZES`, `WEBSHOP_OPENING_KEUZES`) blijven Nederlandse bron met `gettext_noop` en worden in `orders/views_settings.py` bij het tonen vertaald; de fouten van de verzendsoorten (`update_verzendsoorten`) zijn hele zinnen in de taal van de bakker. Ook het tabblad Tijdsblokken voor afhaal volgt die taal: de meldingen en formulierfouten (`core/views_settings_tijdsblokken.py`, `core/forms_tijdsblokken.py`) en de waarschuwingen van `orders/services/slot_warnings.py` (dagnamen in de zin met context `weekdag in zin`) zijn `gettext`; de weekdagnamen van `PickupSlot.WEEKDAY_CHOICES` blijven Nederlandse bron voor het model en worden in de view vertaald. Ook de tabbladen Facturatie, Google en Boekhouding volgen die taal: de frequentienamen van `INVOICE_FREQUENCY_CHOICES` blijven Nederlandse bron en worden in `FacturatieSettingsView` vertaald; de labels en hints van de vaste systeemrekeningen in `orders/services/accounting_ledger_options.py` zijn `gettext_noop` en worden in `BoekhoudingSettingsView` vertaald; `static/js/settings-accounting.js` gebruikt `gettext`. Wat naar de boekhoudkoppeling, een factuur of het logboek gaat (zoals de logregels van de tegenrekening) blijft Nederlands.

## Verificatie en vrijgave

- Test voorkeurvolgorde, twee tenants, rollen, ongeldige taal, cache en contextcleanup.
- Bewijs order-/documenthistorie, consent, queue/direct-send/retry/bounce en idempotentie.
- Controleer catalogusextractie, placeholders, 0/1/2-meervouden en alle benodigde eigen inhoud.
- Doorloop klant- en medewerkerstaken in alle talen, inclusief fouten en herstel.
- Render shop op desktop/375/320px, backoffice op 375px, kassa op tablet en mails/PDFs werkelijk.
- Laat EN/DE/FR door taalvaardige beoordelaars toetsen zonder Nederlandse hulp.
- Controleer querybudget, machineformaten en ontbrekende/fuzzy teksten; geen gedeeltelijke vrijgave.

Deze controles staan nog open. Productieactivatie, verzending en deploy zijn niet uitgevoerd.

Instellingen, restronde (BO08T134 e.v.): de uitleg in invoervelden (placeholders) volgt de taal van de medewerker; voorbeeldinhoud (namen, adressen, IBAN) blijft Nederlands. De validatiemeldingen die een medewerker in Instellingen ziet zijn `gettext` (runtime, dus in de actieve taal) of `gettext_lazy` op moduleniveau: uploads (`core/validators.py`, `branding/logo_processing.py`), `Tenant.clean` en de afzender- en prefixvalidators, de openingstijden- en extra-dagenvalidators van `PickupLocation`, `validate_payment_method_codes`, `Page`/`PageSection`/`PageSectionItem.clean`, `PromoCode.clean` en de twee meldingen van `core/services/totp_policy_service.py` (alleen de tekst; de 2FA-logica is niet aangeraakt). Zulke modelmeldingen volgen daardoor ook buiten Instellingen (onboarding, platform_admin, API) de actieve taal.

De OAuth-meldingen van Google (`core/views_google_business_oauth.py`) en van Moneybird en Exact Online (`orders/views/accounting_oauth.py`, plus de melding dat de koppeling op de server niet is ingesteld in `orders/services/accounting_oauth.py`) zijn `gettext` in de taal van de ingelogde medewerker. De technische tekst van een mislukte tokenwissel (`{e}`) staat zoals die was in de melding. De `HttpResponseBadRequest("Ongeldige OAuth-callback parameters")` op `madeflow.nl` heeft geen sessie en dus geen taal; die is niet vertaald.

De servermeldingen (`data.error`) van de boekhoud-instellingen-API (`orders/views/accounting_settings_api.py`) en van de FAQ-API (`shop/views/faq_api.py`, `shop/serializers.py`) zijn `gettext` of `gettext_lazy` in de taal van de ingelogde medewerker. Wat een provider zelf terugmeldt (`str(e)` van `AccountingSyncError`, ook bewaard in `last_error`) blijft zoals het is.

De fouten van `/api/dough-pools/` (serializers in `api/serializers/dough_pool.py`, de weekschemavalidatie `validate_bake_schedule` in `products/models/dough_pool.py` en de ledenregels in `products/services/dough_pool_admin.py`) zijn `gettext` en volgen de taal van de medewerker. De weekdagnamen in de twee uitleg-meldingen komen uit `production/weekdag_namen.py`; de sleutels `bakes`, `kilos` en `serves` en de dagnummers staan als code in de zin.

De formulierfouten van Uitstraling (`branding/forms.py`), Mededelingen (`announcements/forms.py`, `announcements/models.py`) en de SnelStart-koppeling (`orders/forms.py`) zijn `gettext` in de taal van de medewerker. Het formulier `PriceCategoryForm` heeft nu ook labels voor de velden die in de foutmelding van Prijscategorieën als veldnaam staan.

De testknoppen van Betalingen (`payments/views_mollie_oauth.py`, `payments/views_btcpay.py`: `data.error`), de Mollie-startmelding en de zoekmelding van de Google-plaatsenzoeker (`core/views.py`, `data.message`) volgen de taal van de medewerker. De reden die Mollie zelf bewaart (`mollie_oauth_last_error`) blijft Nederlands en is niet aangeraakt.

Het formulier Nieuwe mededeling / Mededeling bewerken (`templates/mededelingen/form.html`, bereikbaar vanaf Instellingen > Mededelingen) en de opgeslagen-meldingen van `announcements/views.py` volgen de taal van de medewerker. De inline stijlen van dat formulier staan nu als klassen in `static/css/backoffice/mededelingen-form.css`. De mails en de banner die uit een mededeling komen blijven de tekst van de bakker.

De 14 EU-allergenen (`core/constants.py`, `gettext_noop`, hulp `core/allergen_labels.py` met filter `allergeen_label`) staan in vier talen in de webshop (`/api/products/`, productpaneel) en de backoffice (productformulier, snelpaneel, ingrediëntenlijst, receptdetail, koppelvenster); opslag werkt met codes en etiketten, PDF's, exports, mails, beheermeldingen en de reken-API blijven Nederlands (test `core.tests_language_allergenen`, onderdeel 09). De zoektermen `EU_ALLERGEN_HINTS` zijn Nederlandse trefwoorden voor ingrediënttekst en niet vertaald.

In de Nederlandse gebruikersteksten staat geen "tenant" meer, het woord is "bakkerij" (foutmeldingen in `api/serializers/product_mgmt.py`, `kassa/services/leftover.py`, `orders/services/drift_ack.py`, `products/services/category_sort.py`, `products/services/product_sort.py`, `recurring_orders/services/checkout_intent.py`, `recurring_orders/services/create.py` en meer). In het Frans is "réduction" het woord voor korting; "remise" blijft alleen waar het afgeven of overhandigen betekent. De Franse webshop spreekt de klant overal met "vous" aan, ook in de meldingen rond betalen en reserveren van brood.

Een tekort in een deegpot telt in `order-detail.js` niet als productcap: het scherm toont dan de melding met pot en kilo's en opent de capaciteitsmodal alleen voor een product dat zelf vol zit.

Het statuswoord in de opgeslagen bakkermeldingen over een betaling zonder actieve bestelling en een niet doorgevoerde wijziging (`alerts/services.py`) is altijd Nederlands, ook als het verzoek van de klant in een andere taal binnenkomt.

De periodeknoppen en redenzinnen van Mislukte bestelpogingen (`orders/services/mislukte_pogingen.py`, `orders/views/mislukte_pogingen.py`) volgen de taal van de medewerker; de foutzin die de klant zag staat als opgeslagen tekst en blijft zoals vastgelegd.

De kaart Agent-toegang op Instellingen > Koppelingen (`templates/settings/_card_agent_toegang.html`, `_agent_sleutel_rij.html`, `_agent_sleutel_form.html`, `api/views/agent_kaart.py`) en de fouten van `api/services/agent_token.py`, `api/forms.py` en `AgentToken.clean` volgen de taal van de eigenaar. `AgentScope` zelf (ook gebruikt in de mail en de MCP-API) blijft Nederlands.

Het log van de AI-assistenten (`templates/settings/_agent_log.html`, namen van acties en uitkomsten in `api/services/agent_oproeplog.py`) volgt de taal van de eigenaar; de gegevens in het log (tijd, sleutelnaam, ip, statuscode) zijn waarden en blijven zoals vastgelegd.

Aan de kassa volgen het kortingsvenster en het blad Actiecode of waardebon (`templates/kassa/_korting_*.html`, tegels en knoppen op Afhalen), de weigeringen van `kassa/services/kassa_korting.py` en `afhaal_korting.py` en de weigeringen van `kassa/services/offline_kassa.py` de taal van de medewerker. De teksten van `PromoError` (promotions) en de ordernotitie van een offline verkoop (`offline_notitie`, opgeslagen tekst) blijven Nederlands.

Leveringen (groep M09): het scherm Leveringen controleren (`templates/sourcing/pakbon_wachtrij.html`, `static/js/sourcing/pakbon_review.js`) volgt de taal van de medewerker, inclusief de foutmeldingen van de wachtrij-API in `sourcing/views_review.py`, `sourcing/serializers.py` en `sourcing/services/nieuw_ingredient.py`. Namen van ingrediënten, leveranciers en de regels van een pakbon zijn invoer en blijven zoals gelezen of ingevoerd. Test: `sourcing.tests_language_leveringen`.

Massabalans (`templates/sourcing/massabalans.html`, `static/js/sourcing/massabalans.js`, `sourcing/views_massabalans.py`): scherm, statuslabels, uitleg bij de badges en meldingen volgen de taal van de medewerker; kg-getallen gebruiken het decimaalteken van de taal en de maandnamen in de periodetitel volgen de taal (`periode_label(..., lokaal=True)`). Het opgeslagen label van een archief, de CSV-export en de PDF-export houden de vaste Nederlandse maandnamen en statusnamen.

Ook de keuzelijst Periode, de formulierfouten en de foutmeldingen bij het tellen van voorraad op het scherm Massabalans (`sourcing/forms.py`, `serializers.py`, `services/voorraad.py`) volgen de taal van de medewerker.

Trace (`templates/sourcing/trace.html`, `sourcing/views_trace.py`): het scherm volgt de taal van de medewerker; de PDF van het recall-document blijft Nederlands. Test: `sourcing.tests_language_trace`.

Op het scherm Trace volgen de datums, de kg-getallen, de vensters en de fouten van de keuzeformulieren de taal van de medewerker (`sourcing/views_trace.py` met `lokaal=True`, `sourcing/forms.py`); het recall-document als PDF houdt de Nederlandse datums en teksten.

Leveringen, rest van het scherm: de statuslabels van een levering (`LeveringStatus`) en de meldingen bij annuleren en opnieuw lezen volgen de taal van de medewerker. Test: `sourcing.tests_language_leveringen_overzicht`.

Overzicht Leveringen (`templates/sourcing/pakbon_leveringen.html`): kop, knoppen, bron-pillen, aantallen en lege toestand volgen de taal van de medewerker.

De meldingen van het overzicht Leveringen, het invoerscherm Levering invoeren en de factuuruploader (`static/js/sourcing/pakbon_overzicht.js`, `levering_invoeren.js`, `factuur.js`) volgen de taal van de pagina; de datumchip op het invoerscherm volgt `<html lang>`. Test: `tests-browser/unit/leveringen-invoer-talen.spec.js`.

Levering invoeren (`templates/sourcing/levering_invoeren.html`): de kop, de stappen voor leverancier en datum en de regels met eenheden volgen de taal van de medewerker. Test: `sourcing.tests_language_levering_invoeren`.

Ook het kiezen van ingrediënten, het opslaan en het scherm na opslaan van Levering invoeren volgen de taal van de medewerker.

De foutmeldingen van Levering invoeren (`sourcing/views.py`, `sourcing/services/levering_handmatig.py`, `sourcing/serializers.py`) en van het uploaden van een inkoopfactuur volgen de taal van de medewerker.

Leveranciers en het profiel van een leverancier (`templates/sourcing/leveranciers.html`, `leveranciersprofiel.html`) volgen de taal van de medewerker. Test: `sourcing.tests_language_leveranciers`.

De velden, de voorbeeldtekst en de meldingen van het leveranciersprofiel (`sourcing/forms_profiel.py`, `sourcing/views_profiel.py`) volgen de taal van de medewerker.

Certificaten (`templates/sourcing/certificaten.html`, `certificaat_bewerken.html`): kop, uitleg, tabel en lege toestand volgen de taal van de medewerker. Test: `sourcing.tests_language_certificaten`.

De velden van het certificaatformulier, de fout bij een dubbel nummer en de meldingen na opslaan (`sourcing/forms_certificaat.py`, `sourcing/views_certificaat.py`) volgen de taal van de medewerker.

De statuslabels van een certificaat en de fouten bij het invullen (TRACES-link, einddatum) volgen de taal van de medewerker; de opgeslagen melding `biocertificaat_verloopt` blijft Nederlands.

Inkoopfacturen (`templates/sourcing/facturen.html`) en de statuslabels van een factuur volgen de taal van de medewerker. Test: `sourcing.tests_language_facturen`.

Het afstemscherm van een inkoopfactuur (`templates/sourcing/factuur_afstemmen.html`): kop, leveranciersformulier en tabel volgen de taal van de medewerker.

Ook de totalen, de waarschuwing over de btw-grondslag en het blok `Wel ingevoerd, niet op deze factuur` van het afstemscherm volgen de taal van de medewerker.

De meldingen en fouten bij het afstemmen van een inkoopfactuur (`sourcing/views_factuur.py`, `sourcing/services/factuur_intake.py`, `sourcing/forms.py`) volgen de taal van de medewerker.
