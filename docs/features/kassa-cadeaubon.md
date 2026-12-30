# Cadeaubon met code en saldo (kassa en webshop)

Plan: `docs/plans/PLAN_KASSA_CADEAUBON.md`. Mockup: `docs/mockups/kassa_cadeaubon_2026-12-05.html`.

## Wat het doet

Een bakkerij of ijssalon verkoopt cadeaubonnen en neemt ze in als betaalmiddel, ook voor een
deel. Elke bon heeft een eigen code (op de bon, met QR) en een saldo in MadeFlow. Inwisselen is
een betaling met de methode `cadeaubon`; de verkoop is tegoed, geen omzet. De boeking daarvan
bestond al (`orders/tests_cadeaubon_boeking.py`): een regel met grootboekcode `tegoedbon` op 0%
bij verkoop, de betaalwijze `cadeaubon` bij inwisselen.

Een cadeaubon is geen actiecode. Een actiecode is een korting (minder omzet en btw); een bon is
vooraf betaald geld.

## Aanzetten en beheren (backoffice)

Instellingen, groep Kassa & printers, tab **Cadeaubonnen** (`/settings/cadeaubonnen/`, alleen de
eigenaar). View `vouchers/views_settings.py`, formulieren `vouchers/forms.py`, regels en logging
in `vouchers/services/admin.py`, sjabloon `templates/settings/_tab_cadeaubonnen.html`.

- **Aan of uit** (`Tenant.gift_vouchers_enabled`, standaard uit) en de **geldigheid** van een
  nieuwe bon (`Tenant.gift_voucher_valid_months`): leeg is geldig tot het saldo op is, anders 24
  tot 120 maanden. Aanzetten weigert bij een boekhoudpakket dat het tegoed niet kan boeken (nu:
  Moneybird). Uitzetten mag altijd: bestaande bonnen blijven staan, verkopen en inwisselen stopt.
- **Lijst** van alle bonnen, nieuwste eerst, 50 per pagina, met alleen de laatste vier tekens,
  saldo en beginwaarde, herkomst (bestelling of overgenomen), stand (actief, leeg, verlopen,
  geblokkeerd) en de mutaties. Bovenaan het saldo op alle bonnen samen: dat hoort gelijk te zijn
  aan de rekening voor cadeaubonnen in de boekhouding, want ook een verlopen of geblokkeerde bon
  blijft tegoed tot de boekhouder hem afboekt. Daarnaast wat er nu te besteden is. Drie query's
  ongeacht het aantal bonnen.
- **Blokkeren en deblokkeren** van een bon (kwijt, gestolen, fout verkocht).
- **Bonmail opnieuw sturen** bij een bon die buiten de kassa verkocht is (webshop).
- **Bon overnemen** uit de vorige kassa: saldo en eventueel een laatste dag; MadeFlow maakt een
  nieuwe code. Die staat één keer op de pagina (uit de sessie, daarna weg) om op de bon te
  schrijven. Het is beginsaldo, geen verkoop: de boekhouder zet het als beginbalans op de
  rekening voor cadeaubonnen. De oude code van de vorige kassa werkt niet in MadeFlow.

Het bonproduct zelf maak je bij Producten: een product in een categorie met grootboekcode
`tegoedbon` en 0% btw, of een vrije-verkoopknop met die code (Instellingen, Kassa).

## Model (`vouchers`)

- `GiftVoucher` (`vouchers/models/voucher.py`): code (versleuteld), `code_digest` (uniek per
  bakkerij, voor het opzoeken), `code_tail` (laatste vier tekens, het enige dat in lijsten en
  logs mag), beginwaarde, saldo, `valid_until`, `blocked_at`, herkomst (verkocht of overgenomen),
  orderregel met volgnummer. De database weigert een saldo onder nul of boven de beginwaarde.
- `GiftVoucherMutation` (`vouchers/models/mutation.py`): elke wijziging van het saldo (verkocht,
  overgenomen, ingewisseld, teruggezet, vervallen) met bedrag, bestelling, betaling en wie.
  Alleen toevoegen.

Beheer door de eigenaar (aanzetten, overzicht, blokkeren, overnemen) zit in
`vouchers/services/admin.py`.

Het saldo verandert alleen via `vouchers/services`, altijd samen met een mutatie. Elke query op een
bon of mutatie filtert op de bakkerij (bewaakt door `tests/test_tenant_scoping.py`).

## Codes (`vouchers/services/codes.py`)

Een code is twaalf tekens uit het alfabet zonder 0, O, 1, I en L, getoond als `XXXX-XXXX-XXXX`.
`new_voucher_code` trekt een code die bij de bakkerij nog geen bon en geen actiecode is;
`find_voucher` zoekt via de digest, ongeacht spaties, streepjes of kleine letters, en alleen
binnen de eigen bakkerij. Omgekeerd weigert het formulier voor actiecodes een code die al een bon
is (`promotions/forms.py`), want aan de kassa komen beide in hetzelfde veld binnen. De
Sentry-scrub maskeert het bonformaat in logregels.

## Verkopen en uitgifte (`vouchers/services/issuance.py`)

Een bonregel is een orderregel met grootboekcode `tegoedbon`: een product in zo'n categorie, of
een vrije-verkoopknop (Instellingen, Kassa) met die code voor een vrij bedrag. Dezelfde
herkenning als de boeking (`ledger_category_for_line`).
Staat een product in meer categorieën met een grootboekcode, dan wint `tegoedbon`, welke
categorie ook het laagste id heeft. Zo zijn kassascherm (`bonregels_voor_kassa`), uitgifte en
boeking het altijd eens; daarvoor werd zo'n product soms als omzet geboekt zonder bon.

**Varianten** (Cadeaubon € 10, € 25, € 50): de backoffice geeft een variant geen eigen categorie.
Een variant zonder eigen grootboekcode erft daarom `tegoedbon` van zijn hoofdproduct
(`orders/services/accounting_lines.py`), voor de uitgifte én de boeking. Alleen `tegoedbon` erft;
andere varianten boeken zoals voorheen.

- **Uitgifte**: zodra een bestelling naar verwerkt of voltooid gaat en helemaal betaald is, maakt
  `issue_vouchers_for_order` per verkocht stuk één bon ter waarde van de stukprijs, met een
  verkoopmutatie en een logregel zonder de code. De haak zit in `OrderStatusService.transition`
  en geldt dus voor de toonbank, een tafel en de webshop. Opnieuw aanroepen maakt niets bij.
- **Vangnet vóór het afrekenen**: `check_voucher_line` weigert bij het ontstaan van de regel
  (`orders/services/order_line_writer.py`, `orders/services/free_line.py`) een bon met btw, een
  bon bij een boekhoudpakket dat het tegoed niet kan boeken (nu: Moneybird), en een bon op een
  bestelling waar al korting op zit of waarop al een bondeel staat dat niet teruggezet is (aan
  tafel eerst met bon A betalen en dan een bon bijbestellen). Korting geven op een bestelling met een bon weigert ook
  (`kassa/services/kassa_korting.py`, `promotions/services/redemption_discount.py`).
- **Uit**: staat `gift_vouchers_enabled` uit, dan verkoopt een bonproduct zoals voorheen (tegoed
  in de boeking, geen code) en kost dit geen enkele query.
- **Geldigheid**: `gift_voucher_valid_months` na de verkoopdag; leeg is onbeperkt.

Met cadeaubonnen aan kost het aanmaken van een productregel één query extra (de categorie).

## Inwisselen (`vouchers/services/redemption.py`)

`quote_voucher(tenant, code)` geeft het saldo voor het kassascherm. `redeem_voucher(order, code,
amount, actor)` betaalt (een deel van) een bestelling: onder rijslot op bestelling en bon ontstaat
een `Payment` met methode `cadeaubon`, daalt het saldo en komt er een mutatie en een logregel
(alleen de laatste vier tekens). Zonder bedrag neemt hij zoveel als kan: het saldo of wat er
openstaat, het kleinste van de twee.

Geweigerd, met een zin voor de medewerker: onbekende code (ook een bon van een andere bakkerij),
lege, verlopen of geblokkeerde bon, meer dan het saldo, meer dan er openstaat, een bestelling
waarin zelf een bon verkocht wordt, cadeaubonnen uit, en een boekhoudpakket dat het tegoed niet
kan boeken (ook als dat pakket pas gekoppeld is nadat cadeaubonnen aan gingen).

Dekt de bon het laatste openstaande deel, dan wordt `Order.payment_method` `cadeaubon` (nieuwe
keuze, migratie `orders/0133`). Bij bon plus pin of contant bepaalt de laatste betaling de
betaalwijze, zoals bij splitsen; de dagomzet verdeelt per betaling. `cadeaubon` staat bewust
niet in `COUNTER_PAYMENT_METHODS`: Moneybird zou hem dan op de kas boeken en de gewone
kassa-serializers zouden een bon zonder code toelaten.

## Leeskant

Een bestelling met `payment_method="cadeaubon"` leest als betaald (`Order.is_paid`, pakbon
"Betaald") en heet overal "Cadeaubon": `orders/models/order_payment_properties.py`, de bon
(`orders/services/receipt.py`, bij bon plus pin beide delen met bedrag) en de groene strook op een
lopende rekening (`kassa/services/betaalde_delen.py`, soort `cadeaubon`). In de backoffice is
"Cadeaubon" niet te kiezen als betaalwijze van een nieuwe bestelling (`orders/forms.py`): de
betaalwijze ontstaat alleen door een bon met code in te wisselen.

## Terugzetten (`vouchers/services/restore.py`)

Een bon wordt nooit contant uitbetaald. `restore_vouchers_for_order` zet elk bondeel van een
bestelling terug op zijn bon, met een mutatie en een `Refund` op de bonbetaling
(`metadata.method = "cadeaubon"`). Die `Refund` voorkomt dubbel terugzetten en zorgt dat de
contante teruggave en de kastelling het bondeel overslaan. Het gebeurt:

- bij elke statuswissel naar geannuleerd of terugbetaald (`OrderStatusService.transition`).
  Bewust niet bij "mislukt": een open rekening kan na een mislukte pin gewoon verder betaald
  worden en het bondeel telt dan nog mee;
- als de klant wegloopt van een lopende balierekening (`kassa/services/balierekening.py`,
  `geef_terug` geeft alleen het contante deel terug). Dat werkt ook als de rekening na een
  geweigerde pin bij "eerst betalen" op mislukt staat: `geef_terug` zet hem dan eerst terug op
  open, want mislukt mag niet rechtstreeks naar geannuleerd;
- bij een retour aan de kassa (`kassa/services/retour.py`), vóór de contante teruggave geboekt
  wordt. De kastelling haalt bij zo'n retour het bondeel niet uit de la
  (`kassa/services/kastelling.py`).

Wordt een verkoop teruggedraaid waarin een bon verkocht is, dan vervalt die bon
(`void_sold_vouchers`: saldo nul, geblokkeerd, mutatie "vervallen"). Is er al iets van
uitgegeven, dan weigert de retour (`sold_voucher_used`), ook buiten de kassa om. Annuleren met
terugbetaling toetst dat vóór er iets wordt teruggestort (`orders/services/order_cancel.py`).

Terugzetten en vervallen blijven werken als de eigenaar cadeaubonnen uitzet: ze hangen aan
`Tenant.gift_vouchers_in_use` (ooit aangezet, door het systeem gezet), niet aan de schakelaar.
Een bakkerij die nooit cadeaubonnen had, kost dit geen query.

**Regel met uitgegeven bonnen blijft staan** (`vouchers/services/line_policy.py`): het aantal
verlagen, de prijs wijzigen of de regel weghalen weigert op elk bewerkpad (backoffice, kassa bij
Afhalen, de klant in zijn account, een betaalwijziging, een vaste bestelling). Die paden lopen
allemaal door de cadeaugrendels in `gifts/services/order_policy.py`, die deze toets aanroepen.
Wie terug wil, doet een retour, annuleert of blokkeert de bon. Een bonregel die nog niet betaald
is (nog geen bon) mag wel gewijzigd worden.

## Kassa-API

Beide alleen voor een ingelogde kassamedewerker (`role_required(ROLE_CASHIER)`), JSON via POST.

- `POST /api/cadeaubon/saldo/` met `{"code"}` geeft `{"saldo", "bon", "geldig_tot"}`
  (`bon` = laatste vier tekens). Kan het niet, dan 409 met de zin voor de medewerker.
- `POST /api/cadeaubon/inwisselen/` met `{"table_id", "code", "amount"}` (bedrag mag weg: dan
  zoveel als kan) geeft `{"order_id", "betaald", "openstaand", "klaar", "bon", "bon_saldo"}`.
  De tafel is een echte tafel of een balierekening; een toonbankverkoop opent eerst een
  balierekening (`/api/balie/open/`), precies zoals splitsen. De betaling die het saldo op nul
  brengt rondt af en geeft de tafel vrij. Loopt er nog een pin, QR of bitcoin op die rekening,
  dan weigert het.

Buitendeur `kassa/serializers_cadeaubon.py`, schil `kassa/services/cadeaubon.py`, views
`kassa/views_cadeaubon.py`. Tikt de medewerker een boncode in het veld voor actiecodes, dan
antwoordt `/api/korting/quote/` met status `cadeaubon` (`kassa/services/kassa_korting_quote.py`)
en opent het scherm het bonvenster.

## Kassascherm

Anker: `docs/mockups/kassa_cadeaubon_2026-12-05.html`. Alleen zichtbaar als cadeaubonnen aan
staan (`cadeaubon_available` in de context van `kassa/views.py`); anders is het scherm
ongewijzigd.

- **Tegel Cadeaubon** in de betaalstap van de toonbank, op de tafelrekening en in het venster
  Splitsen. Volgorde (keuze eigenaar 5 dec 2026): Pin bovenaan; met bitcoin Contant en Splitsen,
  daaronder Bitcoin, Cadeaubon en QR; zonder bitcoin twee bij twee: Contant en QR, Cadeaubon en
  Splitsen (`templates/kassa/_betaaltegels_toonbank_bon.html`, `_betaaltegels_tafel_bon.html`).
- **Venster** (`templates/kassa/_cadeaubon_venster.html`, `static/js/kassa/cadeaubon.js`): het
  codeveld heeft de focus en Enter zoekt, zodat een handscanner vanzelf werkt. Daarna het saldo,
  wat er nog te betalen is en één knop: "Betaal € x met de bon" of "Gebruik € x van de bon", met
  eronder wat er op de bon blijft en wat er nog te betalen is. Een fout van de server staat als
  zin in het venster, dat open blijft.
- **Toonbank**: betalen met een bon maakt van het mandje een balierekening (zoals splitsen) en
  wisselt daarop in. Een deel uit het venster Splitsen is het bedrag dat van de bon af gaat.
- **Actiecodeveld**: een boncode daar opent dit venster met de code ingevuld.
- **Groene strook** "Betaald, cadeaubon" op een lopende rekening; "Cadeaubon" als betaalwijze op
  het betaald-scherm en in Geschiedenis.
- **Klant maakt het niet af**: het venster zegt wat contant teruggaat en wat terug op de bon gaat.
- **Offline**: het venster gaat niet open, met een melding.
- **Retour in Geschiedenis**: het venster toont wat contant teruggaat (het totaal min het
  bondeel) en wat terug op de cadeaubon gaat.
- **Afhalen**: de tegel Cadeaubon staat ook in de betaalstap en het venster Splitsen van
  Afhalen (`templates/kassa/_betaaltegels_afhalen_bon.html`, zelfde volgorde als de toonbank).
  Het venster is hetzelfde; `static/js/kassa/afhaal_cadeaubon.js` vervangt alleen de haken van
  `cadeaubon.js` (`_bonDoel`, `_bonInwissel`, `_bonIngewisseld`) zodat saldo en inwisselen met
  `order_id` gaan. De server (`wissel_cadeaubon_in_bij_afhalen` in `kassa/services/cadeaubon.py`)
  zoekt de afhaalbestelling binnen de bakkerij, weigert bij een lopende pin of QR en rondt af als
  afgehaald zodra er niets meer openstaat; een deel laat de kaart open met de rest. Betaalt de
  klant de rest daarna contant of met pin, dan zet `settle_pickup` de betaalwijze met een
  deelbetaling (`_nog_zonder_betaalwijze`): eerder bleef een afhaalbestelling die in delen betaald
  was op `cod` staan en las als onbetaald. Een onbekende betaalwijze boekt in Splitsen nooit stil
  als contant. Staat er een bondeel op de afhaalbestelling, dan weigert regels weghalen tot onder
  wat al betaald is (`update_pickup_order_lines`, `has_open_voucher_payment`): "Contant terug"
  zou bontegoed als geld uit de la halen. Ook als de eigenaar buiten de kassa verlaagde:
  `record_pickup_cash_refund` weigert dan bij een bondeel, en het verschil dat de backoffice als
  terug te storten toont (`terug_te_storten` in `orders/services/verschil_terugstorten.py`) is
  hooguit wat met geld betaald is; de bon telt eerst mee voor het ordertotaal.

Browsertests: `tests-browser/unit/kassa-cadeaubon.spec.js`; rendertests:
`kassa/tests_cadeaubon_scherm.py`.

## Na een bonverkoop: de code

- **Scherm**: na elke afgeronde verkoop (toonbank, tafel, pin, QR, bitcoin) vraagt het scherm
  `GET /api/cadeaubon/verkocht/?order_id=` op. Zat er een bon in, dan opent het venster
  "Cadeaubon verkocht" met per bon het bedrag en de code
  (`templates/kassa/_cadeaubon_verkocht_venster.html`, `bonToonVerkocht` in `cadeaubon.js`).
  Staat "vergrendelen na elke verkoop" aan, dan wacht het vergrendelen tot dit venster dicht is
  (`static/js/kassa/autolock.js`), en zolang de codes nog onderweg zijn (`data-bon-ophalen` op
  de body, hooguit 15 seconden), zodat een trage verbinding de kassa niet vóór het venster op
  slot zet.
- **Tweede ingang**: in Geschiedenis heeft elke kassaverkoop de knop "Cadeaubon tonen", voor als
  het venster weg is (scherm herladen, print vastgelopen).
- **Wie mag de code zien**: een ingelogde kassamedewerker, alleen van een eigen kassaverkoop van
  de laatste 24 uur (`kassaverkoop_met_bon`), `no-store`. Elke keer dat een code getoond of
  herdrukt wordt, staat in het logboek wie dat deed, met alleen de laatste vier tekens. Een
  webshopbon is aan de kassa niet op te vragen: die koper kreeg de code per mail.
- **Offline**: een cadeaubon verkopen kan alleen online. Het scherm weet welke producten en
  knoppen een bon zijn (`bonregels_voor_kassa`) en bewaart zo'n verkoop niet in de offline
  wachtrij; de medewerker ziet waarom. Komt er toch een offline verkoop met een bon binnen (oude
  pagina, gewijzigde categorie), dan weigert de server hem (`refuse_offline_voucher_sale` in
  `checkout_counter_sale`) en staat hij als probleem in de wachtrij.
- **Nieuwe bestelling en Afhalen**: in een bestelling voor later (kassa "Nieuwe bestelling")
  kan geen bon; die heeft geen betaald-scherm en geen print, dus zonder e-mailadres kreeg de
  klant de code nooit. `refuse_voucher_for_later` weigert hem in `place_order_for_later`, de
  medewerker verkoopt de bon bij Verkoop. Een afhaalbestelling met een bon (uit de webshop of de
  backoffice) print de bon bij het afgeven aan de kassa (`kassaprint.cadeaubonnen_na_afhalen`,
  één keer per bestelling): na contant of pin zonder terminal in `pickup_settle`, na pin via de
  terminal, QR of bitcoin in `finalize_kassa_pickup_after_payment`; met een e-mailadres gaat ook de bonmail. Een
  betaald-scherm met de code is er bij Afhalen niet.
- **Bonmail**: vult de medewerker een e-mailadres in, dan staat elke verkochte bon met code in de
  bonmail (`build_receipt_mail_context` in `orders/services/receipt.py`,
  `templates/kassa/receipt_email.html`). De gewone boncontext (bedankpagina, geprinte klantbon)
  bevat de code bewust niet.

## Bonprinter

- **Cadeaubon**: na het afrekenen komt per verkochte bon een eigen bon uit de klantbon-printer:
  zaaknaam, bedrag, QR, code, en uitgegeven op en geldig tot (`escpos.cadeaubon`,
  `printopdracht.cadeaubonnen`, haak in `printopdracht.na_afrekenen`). Altijd, ook als de klantbon
  op vragen of nooit staat. De QR bevat alleen de code (`escpos.qr_code`, `GS ( k`, model 2), zodat
  een handscanner hem in het codeveld tikt.
- **Restsaldo**: de klantbon van een bestelling die met een bon betaald is, eindigt met
  "Nog op bon ...4HTD € 6,50" per gebruikte bon. De volledige code staat er niet op.
- **Opnieuw printen**: knop in het venster "Cadeaubon verkocht", `POST /api/cadeaubon/printen/`
  met `{"order_id"}` (kassamedewerker, eigen bakkerij).
- **Code in de printwachtrij**: de bytes van een cadeaubon bevatten de code. Zodra de printbrug
  meldt dat hij geprint is (of definitief mislukt), wist `meld_resultaat` de bytes uit de opdracht
  (`kassa/services/printbrug_opdrachten.py`). Tot dat moment staat de code leesbaar in de
  printopdracht; een mislukte bon print je opnieuw via de knop. Een cadeaubon die na 10 minuten
  nog niet geprint is (`CADEAUBON_GELDIG`, bijvoorbeeld omdat de brug uit stond) gaat niet meer
  uit: de opdracht komt op fout ("te laat") en de bytes worden gewist, zodat een geldige code niet
  uren later uit een printer komt waar niemand bij staat.
- **Bekende rest**: na pin via de terminal, QR of bitcoin print de webhook zonder toestel, dus
  volgens de printroutes van de zaak. Een zaak met alleen een vaste printer per toestel krijgt de
  bon dan niet vanzelf; opnieuw printen werkt wel.
- Zonder bonprinter: de code staat op het scherm en gaat mee in de bonmail.

## Webshop: bonmail

Een bonproduct kan ook in de webshop staan. Zodra de bestelling betaald is en naar verwerkt
gaat, ontstaan de bonnen (dezelfde uitgifte als aan de kassa) en krijgt de koper één mail met
per bon het bedrag, de code en eventueel de laatste dag (`vouchers/services/mail.py`,
`notifications/email_queue/_renderers_cadeaubon.py`, `templates/emails/cadeaubon.html`, mailsoort
`cadeaubon`). De mail volgt de taal van de bestelling (communicatiecontext zoals bij de andere
ordermails) en gaat via de mailwachtrij.

- Aan de kassa gaat deze mail niet uit: daar staat de code op het scherm, de geprinte bon en in
  de bonmail.
- Een bon op rekening weigert bij het bestellen (`sale_guard`), bij het toevoegen van een regel
  in de backoffice (`orders/services/order_edit.py`) en bij "op rekening" als afrekenkeuze
  (`orders/services/order_settlement.py`): de betaling komt dan later via een factuur en de bon
  zou nooit uitgegeven worden. Hetzelfde geldt voor "factuur gewenst" met later betalen (niet
  betaald of betalen bij afhalen): verwerken maakt de factuur, afronden vraagt dan geen
  afrekenkeuze en de betaling komt via de factuur; `check_voucher_line` weigert die combinatie
  (`SALE_INVOICE_LATER`). Met factuur en vooraf betaald (Mollie) gaat het gewoon. Betaalt de klant bij het afhalen, dan
  ontstaat de bon op dat moment en gaat de mail dan.
- Geen e-mailadres of een demo: geen mail. De eigenaar kan in de tab Cadeaubonnen bij zo'n bon
  op **Bonmail opnieuw sturen** drukken (`resend_voucher_mail`, gelogd).
- Een bestelling met alleen een bon vraagt in de webshop nog steeds om afhalen of versturen;
  de code komt per mail. Inwisselen in de webshop-checkout bestaat niet: een bon is aan de kassa
  te besteden.
- Nog niet op de testomgeving gezien (ADR-0005): bon kopen in de webshop, mail ontvangen, code
  aan de kassa inwisselen. Dat hoort bij de klikproef op test.

## Enkelvoudige bon (`vouchers/services/single_purpose.py`)

Een bon die maar voor één btw-tarief geldt, zoals een ijsbon op 9%. Voor de btw is hij bij de
verkoop al omzet: de bonregel heeft gewoon btw en boekt op zijn eigen omzetrekening (geen
`tegoedbon`). De eigenaar vinkt de categorie aan bij Instellingen, Cadeaubonnen ("Bonnen voor
één btw-tarief", veld `ProductCategory.single_purpose_voucher`; een categorie met `tegoedbon`
kan het niet zijn). Een variant erft het van zijn hoofdproduct. Zolang `BOOKING_READY` uit staat,
toont de tab het vinkje niet en negeert `save_voucher_settings` het: aangevinkt zou het elke
verkoop uit die categorie blokkeren (kassa, webshop, vaste bestellingen).

- Verkoop: de bon krijgt `GiftVoucher.vat_rate` (het tarief van de regel) en de waarde incl.
  btw. Een enkelvoudige bonregel op 0% weigert het vangnet.
- Inwisselen: alleen tegen regels van dat tarief, min wat er op die bestelling al met zulke
  bonnen betaald is (`room_at_rate`). Niet op een bestelling met factuur of met prijzen excl.
  btw. De kassa krijgt bij het saldo `tarief` en, met de open rekening, `max_bedrag`.
- Backoffice: het tegoed in omloop telt alleen gewone bonnen; een enkelvoudige bon toont
  "Alleen voor 9% btw".
- **Boeking** (`orders/services/enkelvoudige_bon_boeking.py`): de dagomzet haalt het ingewisselde
  bondeel (incl. btw) van de omzet van het tarief van de bon af, grootste regel eerst, en telt
  de bonbetaling niet als ontvangst. De dag sluit zo op de overige betalingen. De btw van de
  bestelling min die van het bondeel kan een cent schelen met de btw van alleen de rest; samen
  met de btw bij de verkoop is het precies de btw van wat er geleverd is. Inwisselen op een
  bestelling die al in een dagomzet staat weigert (`VOUCHER_SINGLE_BOOKED`): een
  verschuivingsrij kan geen omzet aftrekken. Komen er daarna regels bij of af, dan boekt de
  correctie alleen die verandering, zonder de bon nog eens af te trekken (`zonder_bonaftrek`):
  de bon zit al in de geboekte dagomzet. De schakelaar `BOOKING_READY` staat aan sinds deze
  boeking er is; die commit staat apart en landt na de SnelStart-bevriezing (21 dec 2026),
  tenzij de eigenaar die eerder opheft.
  Het bontarief komt uit een subquery op `payment_id`; die volgt de al per bakkerij gefilterde
  betalingen en draagt daarom de marker `# tenant-unscoped` (tenant-scoping-guardrail).

## Koude blik (5 dec 2026)

De onafhankelijke review vond elf punten; alle elf zijn opgelost met per punt een test
(`vouchers/tests_services_grenzen.py`, `kassa/tests_cadeaubon_scherm.py`,
`kassa/tests_services_cadeaubon_verkocht.py`, `tests-browser/unit/kassa-cadeaubon.spec.js`):
afhalen boekte een bondeel als contant, het retourvenster toonde het volle bedrag als contant
terug, annuleren stortte terug vóór de weigering, een mislukte pin zette de bon te vroeg terug,
een bon kon via een zijdeur op rekening, de code was na vergrendelen niet terug te vinden, een
offline verkochte bon kreeg geen code, elke medewerker kon elke code ongelogd opvragen, uitzetten
bevroor het terugzetten, een later gekoppeld pakket hield inwisselen niet tegen, en het
overzichtsbedrag en de mailsleutel klopten niet.

## Testen

`python manage.py test vouchers`
