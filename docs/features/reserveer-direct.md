# Reserveer direct

Status: gebouwd en getest op de feature-server (15 nov 2026), staat standaard uit. Plan:
`docs/plans/archive/PLAN_RESERVEER_DIRECT.md`.

## Wat het doet

Een klant ziet in het venster 'Vandaag nog te koop' (zie `winkelpot.md`) wat er nu in de winkel
ligt, kiest een of meer broden en tikt 'Reserveer direct'. Na naam, telefoon en e-mail volgt
'Betaal direct' via Mollie. Vanaf dat moment ligt het brood een paar minuten vast (standaard 5).
Is de betaling binnen en ligt het brood er nog, dan krijgt de kassa een melding over het hele
scherm met geluid, die blijft tot iemand op 'Gezien' tikt. Was het brood intussen aan de toonbank
verkocht, dan gaat het geld automatisch terug.

## Waarom het bestaat

Wie in het venster ziet dat er nog brood ligt, moest tot nu toe bellen of appen om het zeker te
hebben. Reserveren met vooraf betalen haalt dat weg zonder dat de bakker aan de telefoon hoeft,
en zonder dat er brood twee keer verkocht wordt.

## De regels

- Reserveren staat per bakkerij standaard uit (`Tenant.vandaag_reserveren`) en werkt alleen als
  ook de openbare stand aan staat (`Tenant.vandaag_te_koop_publiek`).
- De vastlegtijd is per bakkerij in te stellen (`Tenant.reserveer_minuten`, 1 tot 30, standaard 5).
- De bakker zet het aan in Instellingen, tabblad Bereidingsdagen: 'Klanten laten reserveren en
  direct betalen' plus de vastlegtijd. Aanzetten kan alleen samen met het venster; buiten 1 tot
  30 minuten wordt geweigerd -- `test_post_zet_reserveren_aan_met_vastlegtijd`,
  `test_reserveren_zonder_venster_of_buiten_grenzen_wordt_geweigerd`, `ReserveerSchakelaarFormTests`
- Een reservering hoort bij een order van dezelfde bakkerij (`OnlineReservering.clean`).
- De klant is een gast, net als in de webshop: een getypt mailadres geeft geen recht op de
  korting van een klantaccount (koude blik 15 nov 2026) -- `test_getypt_mailadres_geeft_geen_klantkorting`
- Weigert een orderregel van de bakkerij (product kan vandaag niet, minimumbedrag), dan ziet de
  klant 'Dit kun je nu niet online reserveren' en wordt er niets aangemaakt. Twee tikken tegelijk
  geven één order; een herhaalde tik zonder betaallink krijgt 'even geduld'; na een Mollie-fout
  krijgt opnieuw proberen een nieuwe sleutel; de knop gaat uit tijdens versturen.
- Versturen gaat langs dezelfde Turnstile-botcontrole als de webshopcheckout (naast ratelimit en
  honeypot); mislukt die, dan 403 en er wordt niets vastgelegd -- `test_mislukte_botcontrole_maakt_niets_aan`
- Een reservering heeft een uitkomst: vastgelegd, betaald, verlopen of terugbetaald.
- Zolang de vastlegging loopt (`vast_tot` na nu) telt een onbetaalde reservering in de
  winkelstand als gereserveerd, dus het brood verdwijnt uit het venster en de kassa ziet het.
  Daarna telt ze niet meer; er is geen opruimtaak nodig. Het productie-overzicht verandert niet.
- Een reservering neemt uit wat er al ligt, net als de kassa: ze hoogt het plan ('besteld') niet
  op, en haar bakdag is vandaag, ook bij productiedagen vooraf. Anders kwam betaald brood weer
  vrij (koude blik 15 nov 2026) -- `test_betaalde_reservering_maakt_het_brood_niet_weer_vrij`,
  `test_productiedagen_vooraf_houden_de_vastlegging_op_vandaag`

## Invarianten

Geteste garanties (elke bullet met de test die hem bewijst):

- Een nieuwe reservering staat op vastgelegd en is nog niet gezien door de kassa --
  `test_nieuwe_reservering_staat_op_vastgelegd_en_ongezien`
- Een order van een andere bakkerij kan niet aan een reservering hangen --
  `test_order_van_andere_bakkerij_wordt_geweigerd`
- Reserveren staat standaard uit, met 5 minuten vastlegtijd --
  `test_reserveren_staat_standaard_uit_met_vijf_minuten`
- De vastlegtijd ligt tussen 1 en 30 minuten -- `test_vastlegtijd_buiten_grenzen_is_ongeldig`

(alle in `production/tests/test_models_online_reservering.py`)

- Een lopende vastlegging telt als gereserveerd -- `test_lopende_vastlegging_telt_als_gereserveerd`
- Een verlopen vastlegging telt niet -- `test_verlopen_vastlegging_telt_niet`
- Een betaalde reservering telt één keer, niet dubbel --
  `test_betaalde_reservering_telt_eenmaal_als_gereserveerd`
- Een vastlegging van een andere bakkerij telt niet -- `test_vastlegging_van_andere_tenant_telt_niet`

(in `production/tests/test_services_winkelstand_vastlegging.py`)

- Een brood met een eigen besteltermijn is vandaag te reserveren (`create_order(check_lead_time=False)`),
  maar een product dat op deze kalenderdag niet kan blijft geweigerd --
  `test_besteltermijn_overslaan_laat_vandaag_toe`, `test_kalenderdag_blijft_gelden_zonder_besteltermijn`
  (`orders/tests_create_order_check_lead_time.py`)

Vastleggen en betaling starten (`production/tests/test_services_reserveer_vandaag.py`,
`production/tests/test_forms_reserveer.py`):

- Vastleggen maakt een pending Mollie-order voor vandaag in de winkel, een vastlegging van
  `reserveer_minuten` en een betaallink -- `test_vastleggen_maakt_order_vastlegging_en_betaallink`
- Meer dan er vrij ligt = 'net verkocht', er wordt niets aangemaakt --
  `test_meer_dan_vrij_is_net_verkocht_en_maakt_niets_aan`
- Het laatste brood gaat maar naar één klant, ook tegelijk (rijslot op de winkel, alleen op
  PostgreSQL te bewijzen) -- `test_laatste_brood_kan_maar_een_keer`, `test_twee_tegelijk_op_het_laatste_brood`
- Dezelfde idempotentiesleutel geeft dezelfde order -- `test_zelfde_sleutel_geeft_dezelfde_order`
- Uitgezet of winkel dicht = geweigerd -- `test_uitgezet_of_winkel_dicht_weigert`
- Een product van een andere bakkerij is niet te reserveren --
  `test_product_van_andere_bakkerij_is_niet_te_reserveren`
- Start Mollie niet, dan komt het brood meteen weer vrij -- `test_mollie_fout_geeft_brood_meteen_vrij`
- Het venster toont per brood de gastprijs (incl. btw zoals de webshop) en het product-id;
  met reserveren aan komt er een `reserveer_url` bij en vallen WhatsApp en telefoon weg (keuze
  de productowner 15 nov 2026) -- `VandaagTeKoopReserverenTests`
  (`production/tests/test_services_vandaag_te_koop.py`); in de browser: '+ Kies', aantal tot wat
  vrij is, knop met totaal en keuze in de link (`tests-browser/unit/vandaag-te-koop.spec.js`)
- De reserveerpagina (`/vandaag/reserveer/?keuze=...`) toont de keuze met naam en prijs van de
  server, hooguit wat er vrij is; versturen legt vast en stuurt door naar Mollie, 'net verkocht'
  maakt niets aan, een ongeldig formulier geeft 400, een gevulde honeypot doet niets, en met
  reserveren uit is de pagina er niet (404) -- `shop/tests_reserveer_views.py`
- 'Betaal direct' stuurt via de gedeelde doorstuurpagina (`webshop/payment_redirect.html`,
  meta-refresh) naar Mollie, niet met een 302: de CSP heeft `form-action 'self'` en browsers
  weigeren dan stil een redirect naar een andere host na een formulier (gevonden bij de test op de
  feature-server, 15 nov 2026) -- `test_versturen_stuurt_door_naar_mollie`
- Terug van Mollie toont de pagina 'Je brood ligt klaar', 'Je geld komt terug', 'Betaling niet
  gelukt' of 'We checken je betaling…'; in dat laatste geval vraagt `reserveer.js` elke 2 seconden
  de status op (hooguit 2 minuten). De status geeft alleen het uitkomstwoord, nooit naam of
  mailadres, en een token van een andere bakkerij geeft 404 -- `shop/tests_reserveer_terug.py`
- Betaald via de Mollie-webhook: vóór de order actief wordt kijkt de server onder het winkelslot of
  er (zonder deze reservering) nog genoeg ligt. Zo ja: gewoon actief met bevestigingsmail, ook als
  de vastlegtijd voorbij is. Zo nee: annuleren met terugbetaling via Mollie en de bestaande
  annuleringsmail met de reden 'Het brood ging net de deur uit terwijl je betaalde.' (die mail
  noemt het bedrag en 2 tot 5 werkdagen). Nooit een bevestiging én een terugbetaling; een tweede
  webhook doet niets meer -- `production/tests/test_services_reservering_betaald.py`
- Een afgebroken of mislukte betaling geeft geen mail: niet de 'betaling mislukt'-mail en niet
  de herinneringen na 1 en 24 uur (keuze van de productowner 15 nov 2026: alles gebeurt op het scherm).
  Ook het opruimen na een paar dagen gaat zonder annuleringsmail. Gewone webshoporders houden
  hun mails -- `notifications/tests_reminder_reservering.py`
- De kassa haalt ongeziene meldingen van vandaag op (betaald of 'op', met naam, telefoon,
  regels, bedrag en sluitingstijd; 4 queries, los van het aantal) en 'Gezien' zet ze weg voor
  elke kassa (idempotent, met wie en wanneer). Alleen met kassarol; een andere bakkerij ziet en
  raakt niets. Naam en telefoon zijn wat de klant bij het reserveren typte (op de order), ook als
  het mailadres al bij een ouder klantrecord hoort -- `kassa/tests_services_reserveringsmelding.py`
- In de kassa verschijnt een betaalde reservering over het hele scherm ('Leg apart voor <naam>',
  naam 30px, brood 22px, knop 64px) met een toon die elke 10 seconden terugkomt tot 'Gezien, ligt
  apart'; Escape sluit niet; meerdere op volgorde met teller; 'betaald maar op' met 'Gezien'.
  Geluid speelt pas na een eerste tik op de kassa (browserregel), dus na opstarten één keer
  aantikken -- `tests-browser/unit/reserveringsmelding.spec.js`,
  `test_kassascherm_laadt_het_meldingsvenster`
- Aan de toonbank toont de kassategel 'N vast voor online, nog M min' en vraagt de kassa 'Toch
  verkopen?' als een verkoop in vastgelegd brood zou happen (ook bij de extra's bij afhalen). 'Toch
  verkopen' mag altijd; betaalt de klant daarna, dan krijgt die zijn geld terug. Zonder lopende
  vastlegging kost dit één query -- `production/tests/test_services_vast_online.py`,
  `tests-browser/unit/vast-online.spec.js`
- Het formulier weigert een lege of ongeldige keuze, een te kort telefoonnummer en een fout
  mailadres; een gevulde honeypot markeert een bot -- `ReserveerFormTests`, `LeesKeuzeTests`

- De token-routes `/vandaag/reserveer/terug/` en `/status/` worden geredigeerd in Sentry
  (`core/sentry_filter.py`), de browsertelemetrie (`static/js/telemetry-scrub.js`) en de
  Caddy-logs; elke query op een reservering of het winkelslot is tenant-gescoopt
  (`tests/test_token_route_redaction.py`, `tests/test_tenant_scoping.py`).

## Waar de code leeft

- `production/models.py` - `OnlineReservering` en `ReserveringUitkomst`.
- `core/models/tenant.py` - `vandaag_reserveren`, `reserveer_minuten`.
- `orders/models/order.py` - `OrderCreatedVia.VANDAAG_RESERVERING` markeert de order.
- `production/services/winkelstand.py` - `vastgelegd_online` telt lopende vastleggingen mee.
- `production/services/vandaag_te_koop.py` - prijs, id en `reserveer_url` in de openbare stand.
- `static/js/webshop/vandaag-te-koop.js` + `_vandaag-te-koop.css` - '+ Kies', aantal en de knop
  'Vandaag ophalen' (drie tegels op een rij, goudkleurige knoppen, doelen 44px hoog), met daaronder
  'Ik wil voor een andere dag bestellen' naar de webshop (keuze productowner 19 nov 2026). De knoppen
  staan per rij op dezelfde hoogte en een groen lampje knippert rustig in kop en zwevende knop.
- De reserveerpagina zegt welke dag het is (19 nov 2026, productowner: klanten zagen niet dat ze voor nu
  bestelden): kop 'Vandaag ophalen · donderdag 19 november', een opvallende regel 'Open tot 17:00,
  haal het vóór sluiting op' (sluittijd uit de stand) en de knop 'Betaal en haal vandaag op'. De
  terugkeerpagina noemt 'Ophalen vandaag in de winkel · <dag>'; de mail noemde de datum al --
  `test_pagina_noemt_dag_en_sluittijd`, `test_terugkeer_na_betaling_toont_klaar`
- `production/forms_reserveer.py` - `ReserveerForm`, `KeuzeForm` en `lees_keuze` (buitendeur).
- `shop/views/reserveer.py` + `templates/webshop/reserveer.html` + `_reserveer.css` - de
  reserveerpagina (frame B, mockup versie 5); ratelimit 10 per minuut op versturen.
- `production/services/reserveer_vandaag.py` - `reserveer_vandaag`: slot op de winkel, opnieuw
  de winkelstand, gastorder, vastlegging, Mollie. Prijzen komen altijd van de server.

## Hoe testen

`DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test .venv/bin/python manage.py test
production.tests.test_models_online_reservering production.tests.test_services_reserveer_vandaag`

De gelijktijdigheidstest draait alleen op PostgreSQL: zet `DATABASE_URL` op een wegwerp-Postgres.

## E2E-bewijs (feature-server, 15 nov 2026)

Testbakkerij `testbakker-feature`, Mollie-testmodus, iDEAL. Winkel 'testwinkel1' open tot 22:00,
vandaag 3 Liberté, 2 Masteluin en 1 Rozijnenbrood in de winkelvoorraad.

- **Eerste poging:** 'Betaal direct' deed niets. De reservering werd vastgelegd en de server stuurde
  met een 302 naar Mollie, maar de CSP (`form-action 'self'`) blokkeerde dat stil. Opgelost in
  436defe87 (doorstuurpagina).
- **a) Reserveren en betalen (KRS-2026-0195, 1 Rozijnenbrood):** venster met prijs en '+ Kies',
  reserveerpagina, Mollie, 'Je brood ligt klaar'. Order `processing`, uitkomst betaald, de getypte
  naam staat op de order, de kassamelding staat klaar en Rozijnenbrood staat op 0 vrij (betaald
  brood komt niet terug).
- **b) Toonbankverkoop tijdens de vastlegging (KRS-2026-0196, 2 Masteluin):** de tegel toonde
  '2 vast voor online, nog 5 min'. Daarna 1 Masteluin aan de toonbank verkocht (vrij -1) en betaald:
  'Je geld komt terug'. Order pending -> cancelled via de webhook (nooit `processing`, dus geen
  bevestiging), refund van € 12,00 bij Mollie, reden op de order en kassamelding 'op'.
- **c) Betaling afgebroken (KRS-2026-0198, 1 Liberté):** status 'mislukt' bij Mollie. Geen
  'betaling mislukt'-mail. Tijdens de vastlegging 2 vrij, na de vastlegtijd (16:40) weer 3 vrij.
- **d) Twee klanten tegelijk op het laatste brood:** bewezen op PostgreSQL in
  `test_twee_tegelijk_op_het_laatste_brood` (zonder rijslot krijgen ze het allebei, met slot één van
  de twee); niet apart op de server herhaald.

Nog niet gezien: de kassamelding op het scherm zelf, met geluid (vraagt een ingelogde kassa), en of
de bevestigings- en annuleringsmail werkelijk zijn bezorgd (geen bezorglog voor de testadressen).

## Nog open

- De kassamelding met geluid is nog niet op een echte kassa gezien.
- Doorlopende voorraad (bv. kokos, boterkoek) wordt nog niet gevuld door de gemelde bak; het
  venster en dus reserveren kunnen voor die producten een verkeerde stand tonen (apart besluit
  van de productowner, 15 nov 2026).
