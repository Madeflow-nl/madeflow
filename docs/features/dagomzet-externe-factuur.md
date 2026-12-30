# Dagomzet als externe verkoopfactuur (Moneybird)

Vanaf boekdatum 1 oktober 2026 gaat de dagomzet niet meer als memoriaal naar Moneybird,
maar als externe verkoopfactuur met btw-code per regel. Daarmee komt de btw van de
dagomzet in het btw-rapport van Moneybird. Tegelijk krijgen factuurregels (facturen en
creditnota's) hun omzetgrootboek mee, zodat niets meer op "Ongecategoriseerde inkomsten"
landt. Dit document groeit mee met de commits van `PLAN_MONEYBIRD_BTW_AANGIFTE.md`.
Het waarom staat in [ADR-0014](../adr/0014-dagomzet-externe-verkoopfactuur.md).

## Wat

- **Dagomzet** (per dag per locatie): één `external_sales_invoice` met het vaste contact
  "Dagomzet" (per tenant, zonder e-mail), referentie `DO<datum>-<locatie>`, en
  `prices_are_incl_tax`. Eén regel per combinatie van btw-tarief en Moneybird-grootboek,
  met het incl-bedrag, de `tax_rate_id` en de `ledger_account_id`.
- **Betalingen** direct daarna, één per betaalmethode uit de dagomzet:
  - contant (en handmatig geboekte pin zonder terminal): op het **grootboek** van het
    gekozen kasboek (`ledger_account_id`); de pinterminal is Mollie en valt onder Mollie hieronder;
  - bitcoin: op het **grootboek** van de bitcoin-wallet (`ledger_account_id`);
  - waarom grootboek en niet de rekening zelf: een betaling op een kasboek-rekening
    (`financial_account_id`) zet Moneybird op "Te rubriceren ontvangen betalingen", omdat het
    op een kasmutatie wacht die nooit komt (Korenschoof, vanaf 29-09-2026). Moneybird geeft bij elk
    grootboek mee bij welke rekening het hoort (`financial_account_id`); de cache bewaart dat;
  - Mollie: op grootboek Tussenrekening Mollie (`ledger_account_id`, mapping-sleutel
    `1300`, geen betaalrekening). Het afletteren van de Mollie-uitbetaling op de bank
    blijft daardoor zoals het was.
- **Correcties** (annulering, na-komende order, upsell): een eigen externe factuur met
  referentie `DO<datum>-<locatie>-C<id>`, negatief of positief, met een betaling van
  hetzelfde teken. Een correctie boekt op haar eigen boekdatum (de dag waarop ze
  ontstaat), niet op de oorspronkelijke dag.
- **Facturen en creditnota's**: elke detailregel krijgt het grootboek van zijn
  categorie uit dezelfde koppeling (`ledger_accounts_mapping`) als de dagomzet.

Voorbeeld: 4 juli 2026 (winkel) had pin 196,47 + contant 59,97 + Mollie 40,99 = 297,43
incl, alles 9% op Omzet Laag. Straks: factuur `DO20260704-Winkel` met één regel van
297,43 incl op 9% en Omzet Laag, dan een betaling van 256,44 op het kasboek en 40,99 op
Tussenrekening Mollie.

## Waarom

Een memoriaal met regels op "Te betalen btw" heeft geen btw-code en telt niet mee in het
btw-rapport van Moneybird. In Q3 2026 ging het om 1.634,34 btw uit 181 dagboekingen. De
facturensync stuurde geen grootboek mee, waardoor 9.434,86 omzet (Q3) op
"Ongecategoriseerde inkomsten" stond. Zie ADR-0014.

## Cutover

- `EXTERNAL_INVOICE_CUTOVER = 2026-10-01`. Boekdatum op of na die dag: externe factuur.
  Eerder: het bestaande memoriaalpad, ongewijzigd.
- Elk dagomzet-record legt vast welk documenttype het in Moneybird is (`journal` of
  `external_invoice`). Drift-teruglees en correcties kiezen hun pad daarop. Een retry van
  een record van vóór de cutover blijft een memoriaal.
- Boekdatum: voor een gewone dag de omzetdag; voor een correctie de aanmaakdatum
  (`DailyRevenue.booking_date`, migratie 0081; `date` blijft de omzetdag voor rapportage
  en de unieke constraint). Voorbeeld: annulering op 3 okt van een order van 28 sep boekt
  op 3 okt als externe factuur. De export (`to_export_dict()["date"]`) en de
  memoriaal-lookup gebruiken `effective_booking_date`.
- Code: `accounting_sync.daily_revenue_document_type` kiest; `mark_synced` legt
  `accounting_document_type` vast. Zolang COMMIT_6 er niet is, faalt het nieuwe pad
  dicht met "Er is niets geboekt" (niets gaat per ongeluk als memoriaal).
- **Setting `MONEYBIRD_EXTERNAL_INVOICE_CUTOVER`**: alleen op de feature-server voor de
  E2E vóór 1 oktober, via de omgevingsvariabele `MONEYBIRD_EXTERNAL_INVOICE_CUTOVER`
  (ISO-datum, `settings/base.py`). **Prod mag deze variabele nooit krijgen.**
- Tests: `orders/tests_services_daily_revenue_cutover.py`.

## Dagomzet-snapshot

`DailyRevenue.ledger_vat_breakdown` (migratie 0080) legt per grootboek x btw-tarief de
grondslag en de btw vast:
`[{"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}]`.
Per tarief sluit de som exact op `vat_breakdown` (base en btw), ook bij negatieve
correcties. Alle zes schrijvers (aanmaak, herberekening, merge, min-, plus- en
upsell-correctie) vullen het veld via `format_ledger_vat_breakdown`. Records van vóór het
veld: `fill_missing_ledger_vat_breakdown` vult alleen een niet-geboekt record
(`pending`/`failed`, geen correctie) uit de gekoppelde orders; een geboekt record of een
correctie wordt nooit aangeraakt. Exact en SnelStart lezen het veld niet.
Tests: `orders/tests_services_daily_revenue_ledger_vat.py`.

## Facturen: grootboek per regel

Nieuwe factuurregels leggen in de `line_items`-snapshot hun `ledger_category` vast, via
`accounting_lines.ledger_category_for_line` (dezelfde bron als de dagomzet: vrije-regel-
snapshot, dan verzendkosten `8010`, dan de eerste productcategorie met een code, anders
`0000`). `order_header`-items krijgen geen code. Een creditregel neemt de code over van
de originele regel; een oude snapshot zonder de sleutel blijft zonder (terugval op
`0000` gebeurt bij de push). Tests: `orders/tests_services_invoice_ledger_snapshot.py`.

Bij de push (`moneybird._build_detail_lines`): zonder `ledger_accounts_mapping` blijft
het oude gedrag (één regel per tarief, geen grootboek). Met mapping gaat er per btw-tarief
x Moneybird-omzetrekening één regel met `ledger_account_id`. De omzetrekening komt uit
`accounting_lines.revenue_account_for`:
- **per btw-tarief** zodra de tenant `omzet_9`/`omzet_21`/`omzet_0` heeft ingevuld
  (besluit 27 sep 2026; categorieën mengen tarieven, zie
  `docs/mockups/moneybird_grootboek_tarief_vs_categorie.html` op main);
- anders **per categoriecode**, zoals voorheen.
Een ontbrekende rekening faalt dicht, vóórdat er iets naar Moneybird gaat (ook geen
contact). Per categorie kan één tarief over meerdere rekeningen verdeeld raken; Moneybird
rondt per regel af, dus dan kan de btw 1 cent afwijken van de PDF. Per tarief speelt dat
niet. Tests: `orders/tests_moneybird_ledger_lines.py`.
De regelbouw zelf (`moneybird._build_ledger_details`) is gedeeld met de dagomzet als externe
factuur, zodat beide dezelfde rekening- en btw-regels volgen. `moneybird.ledger_lines` levert die
regels ook aan de eindtoets; `pricing.vat.vat_from_incl` rekent de btw per regel zoals Moneybird.

## Afronding

Moneybird rondt de btw per detailregel af (proef 27 sep: 3 x 1,00 incl op 9% = 0,24, niet
0,25). Besluit: voor de dagomzet is de Moneybird-afronding leidend. MadeFlow rekent de btw
per bestelling; het verschil is klein (Q3: -0,18 in totaal, max 0,03 per dag). De
eindtoets rekent de verwachte btw op dezelfde manier als Moneybird. Bij facturen met meer
dan één grootboek binnen één tarief kan de btw per extra regel 1 cent afwijken van de
factuur-PDF; bij Korenschoof wijzen alle 9%-categorieën naar hetzelfde grootboek.

## Push als externe verkoopfactuur

`orders/services/providers/moneybird_daily_revenue.py`, vanuit `sync_daily_revenue` voor
records met documenttype `external_invoice`:
- Regels uit `ledger_vat_breakdown` via dezelfde regelbouw als facturen
  (`moneybird._build_ledger_details`): per btw-tarief x omzetrekening, incl-bedrag,
  `tax_rate_id` en `ledger_account_id`. Een record van vóór het veld wordt eerst
  aangevuld (`fill_missing_ledger_vat_breakdown`).
- Contact "Dagomzet" zonder e-mail: id uit credentials (`daily_revenue_contact_id`), anders
  zoeken op exacte naam, anders aanmaken.
- Referentie `DO<datum>-<locatie>` (gedeelde `_daily_revenue_reference`); eerst een lookup
  op periode met exacte referentie-match, zodat een retry na een timeout het bestaande id
  overneemt. Payload: `contact_id`, `reference`, `date`, `source`, `prices_are_incl_tax`,
  `details_attributes` (spike 27 sep: direct `open`, geen `due_date`).
- Tests: `orders/tests_moneybird_daily_revenue.py`; borging dekt de nieuwe module.

## Betalingen

`orders/services/daily_revenue_payment_sync.py` registreert na de factuur per betaalmethode
één betaling (`transaction_identifier` = referentie + methode, `payment_date` = boekdatum):
contant en handmatige pin op het grootboek van het kasboek (`cash_financial_account_id`),
bitcoin op het grootboek van de wallet (`bitcoin_financial_account_id`); dat grootboek komt uit
`ledger_for_financial_account()` (`orders/services/providers/moneybird.py`), dat een oude
grootboekcache zonder `financial_account_id` één keer ververst en dicht faalt als er geen
grootboek bij de rekening hoort. Mollie (ook de pinterminal), cod en overige op grootboek
1300 (route ii, `ledger_account_id`). De pinterminal telt sinds v2.95.1 als `mollie` in
`_boekmethode()` (`orders/services/daily_revenue.py`): dat geld komt met de
Mollie-uitbetaling binnen, niet in de la. Een rekening die ontbreekt of niet meer in `financial_accounts`
staat faalt dicht. Eigen spoor (`accounting_payment_status`, migratie 0082): het record
blijft `synced` zodra de factuur bestaat, want een `failed` record zou bij een na-komende
order worden samengevoegd. Idempotent: elk betaling-id wordt direct per methode bewaard,
en een betaling die na een timeout toch in Moneybird staat wordt via de factuur-GET
overgenomen. Tests: `orders/tests_services_daily_revenue_payment_sync.py`.
Herkansing: de nachtrun (`generate_daily_revenue`, na de gewone sync) pakt geboekte
externe facturen met betaalstatus `pending`/`failed` op; `failed_permanent` niet. De
bestaande dagomzet-melding telt betaalfouten mee ("{n} dagomzet-betalingen niet
geregistreerd in de boekhouding").
Na de koude blik (27 sep): de nachtrun slaat een dag over die dezelfde nacht net geboekt is
(geen dubbele eerste poging), en de knop "Sync naar boekhouding" herkanst ook definitief
mislukte betalingen in de gekozen periode (teller terug naar 0); de melding van de knop
noemt het aantal dagen waarvan de betalingen dan nog niet geregistreerd zijn.
De knop zoekt op boekdatum (een correctie van 3 okt voor 28 sep hoort bij oktober) en maakt
nooit een dagomzet voor vandaag of later: tot en met gisteren, zodat latere orders van
vandaag niet buiten elke dagomzet vallen (koude blik 2; vault bug-12).

## Correcties

Een correctie-record (annulering, na-komende order, upsell of balie-edit) met een boekdatum
op of na 1 oktober wordt een eigen externe factuur met referentie
`DO<boekdatum>-<locatie>-C<id>`, met getekende bedragen en betalingen van hetzelfde teken.
Voorbeeld: een order van 28 sep (EUR 10,90 incl, 9%, contant) wordt op 3 okt geannuleerd.
Dat wordt factuur `DO20261003-Winkel-C42` met één regel van -10,90 op 9% en een betaling van
-10,90 op het kasboek, geboekt op 3 okt. Q3 blijft onaangeroerd. De lookup matcht exact op
de `-C`-referentie, dus een correctie neemt nooit het id van de oorspronkelijke dag over.
Een correctie met boekdatum vóór 1 oktober gaat via het memoriaal (dat kan al negatief).

## Drift-teruglees

De nachtelijke controle (`accounting_drift._check_one_daily_revenue`) kiest op
`accounting_document_type`: een memoriaal vergelijkt zoals voorheen de debet-som met
`abs(total_incl_vat)`; een externe factuur vergelijkt het getekende
`total_price_incl_tax` met `total_incl_vat` (dus een correctie van -10,90 moet ook -10,90
zijn). Verdwenen factuur = `missing`, na terugval op de referentie-lookup
(`moneybird_daily_revenue.fetch_external_invoice_booked_total`). Tests:
`orders/tests_services_accounting_drift_external.py`.

## Instellingen (Instellingen > Boekhouding)

- Grootboek-koppeling, bij Moneybird bovenaan: "Omzet 9%", "Omzet 21%" en "Omzet 0%"
  (sleutels `omzet_9`/`omzet_21`/`omzet_0`). Ingevuld = omzetrekening per btw-tarief. De
  oude rij "Kasboek" (memoriaal) staat niet meer bij Moneybird (besluit 27 sep); de rij
  "Overig" (code 0000, regels zonder rubriek) staat er altijd bij (koude blik 3); de
  opgeslagen waarde blijft voor oude memorialen, Exact houdt de rij.
- Omzet per tarief uitzetten: een leeg vak bij "Omzet 9/21/0%" wist die keuze echt (andere
  systeemrijen blijven bij leeg staan). Herkoppelen met Moneybird behoudt de gekozen
  systeemrekeningen zolang die rekening nog bestaat (koude blik 27 sep).
- Kaart "Kasboek voor de dagomzet" (alleen bij een actieve Moneybird-koppeling), zelfde
  vorm als de bitcoin-kaart: `cash_financial_account_id` uit `financial_accounts`,
  keuzelijst via `BoekhoudingForm`, wijziging gelogd ("Kasboek dagomzet: van -> naar").
- Anker: `docs/plans/PLAN_MONEYBIRD_BTW_AANGIFTE_MOCKUP.html` (op main). Render-check
  27 sep op de echte pagina, desktop en 375px, geen horizontale scroll.
- Tests: `core/tests_settings_kasboek_dagomzet.py`.

## Eindtoets (code)

`orders/services/accounting_vat_check.py`, per maand vanaf oktober 2026 (lopende maand plus
drie terug, zodat een kwartaal in beeld blijft tot en met de aangiftemaand; `reports/tax`
kan alleen per maand):
- (a) Verkoop-btw per tarief in `reports/tax` == wat MadeFlow verwacht. De verwachting
  bouwt per gesynct document (externe dagomzet-factuur incl. correcties op hun boekdatum,
  factuur, creditnota) exact dezelfde regels als de push (`moneybird.ledger_lines`) en
  rekent de btw per regel zoals Moneybird (`pricing.vat.vat_from_incl`). Memorialen tellen
  niet (die staan niet in het rapport). **Tolerantie EUR 0,00**: elke cent is een echt
  signaal (document mist, staat dubbel of is met de hand gewijzigd).
- (b) Omzet op "Ongecategoriseerde inkomsten" (`account_id` 81180.02, via de gecachte
  grootboeklijst) in `reports/profit_loss` == 0.
- API-fout of rekening niet gevonden = "niet gecontroleerd", nooit een vals ok.
- Aansluiting: de nachtelijke `check_accounting_drift` draait de eindtoets na de drift en
  slaat de uitkomst op als `AccountingDriftFinding` (types `vat_report` en `uncategorized`,
  `record_id` = JJJJMM, migratie 0083). Het bestaande alarm `accounting_drift_detected` en
  het controlescherm nemen een afwijking vanzelf mee ("btw-controle oktober 2026: geboekt
  ..., verwacht ..."). Verklaren kan per verschilbedrag ("Dit klopt"), bijvoorbeeld voor een terechte factuur die
  rechtstreeks in Moneybird is gemaakt (besluit van de productowner 27 sep); verandert het bedrag, dan
  meldt de controle weer. Dry-run
  schrijft niets.
- Sinds v2.115.0 (15 okt): "Dit klopt" legt bij de eindtoets het verschil vast (geboekt min
  verwacht), niet het maandtotaal, dus de verklaring blijft staan terwijl de maand groeit
  (`ack_value_for` in `orders/services/accounting_drift.py`). Faalt de controle in een
  verklaarde maand, dan wordt die "niet gecontroleerd" in plaats van stil ok. Een memoriaal
  na de cutover maakt de maand "ontbreekt" en is nooit te verklaren. Zie
  `docs/features/reconciliatie.md`.
- Na de koude blik (27 sep): een maand met een open afwijking blijft gecontroleerd tot hij
  klopt, ook buiten het venster; een mislukte controle overschrijft nooit een eerdere
  afwijking; elke fout per controle wordt "niet gecontroleerd" (de drift van die nacht blijft
  bewaard); een memoriaal met boekdatum na de cutover telt als afwijking. Een maand op "niet gecontroleerd" wordt ook buiten het venster opnieuw gekeurd.
- Momentopname (koude blik 2): direct na een geslaagde push legt MadeFlow per document de
  verstuurde btw per tarief vast (`accounting_sent_vat` op DailyRevenue en Invoice, migratie
  0084; `orders/services/accounting_sent_vat.py`). De eindtoets telt die op, zodat een latere
  wijziging in de koppeling (bijv. omzet per tarief aanzetten) geen vals, blijvend alarm
  geeft. Zonder opname (oudere documenten) wordt herberekend.
- "Niet gecontroleerd" van de eindtoets telt mee in het alarm en staat als rij met reden op
  het controlescherm; het scherm zegt dan nooit "alles sluit aan".
- Reads: `orders/services/providers/moneybird_reports.py`. Tests:
  `orders/tests_services_accounting_vat_check.py`.

## Fail-closed

De sync stopt met `AccountingSyncError` en een melding die de bakker kan lezen bij:
- geen `ledger_accounts_mapping`, of een grootboekcode zonder mapping;
- een btw-tarief zonder Moneybird-mapping (behalve 0%);
- een betaalmethode zonder betaalrekening of grootboek;
- het vaste contact dat niet te vinden of aan te maken is.

Config, credentials en rekeningen komen altijd van de tenant van het record; een andere
tenant kan nooit meeliften. De keuzelijst in de instellingen is de buitendeur, de
provider-check het vangnet.

## Definitie van klaar (eindtoets)

Per Moneybird-tenant, per maand vanaf oktober 2026, in de nachtelijke controle:
1. De verschuldigde btw in het btw-rapport van Moneybird (`reports/tax`) is gelijk aan de
   btw die MadeFlow verwacht op basis van wat het heeft verstuurd, op de cent.
2. De omzet op "Ongecategoriseerde inkomsten" (`account_id` `81180.02`) is 0.

Een verschil wordt een finding in de bestaande reconciliatie en zet het bestaande alarm.
Status `synced` of groene tests zijn geen bewijs. Na de eerste echte nacht volgt een
canary: de factuur teruglezen en in het btw-rapport terugzien.

## Waar de code leeft

In te vullen per commit:
- `pricing/vat.py::allocate_pro_rata`: verdeelt een bedrag naar rato met de rest op de
  laatste regel (enige afrondplek; borging in `pricing/tests_vat_borging.py`). Voorbeeld:
  0,10 btw over drie gelijke regels wordt 0,03 / 0,03 / 0,04.
- `orders/services/accounting_lines.py`: `build_accounting_lines` bouwt per (tarief,
  grootboek) een regel met grondslag en btw die per tarief exact op `vat_breakdown`
  sluiten; `canonical_from_vat_breakdown` zet een breakdown om naar Decimal per tarief.
  Tests: `orders/tests_services_accounting_lines.py`, `pricing/tests_vat.py`.
- `orders/services/daily_revenue.py`: aggregatie per (grootboek, tarief).
- `orders/services/providers/moneybird.py`: factuurregels met grootboek.
- `orders/services/providers/moneybird_daily_revenue.py`: externe factuur, contact,
  betalingen, idempotente lookup.
- `orders/services/accounting_sync.py`: routing op documenttype en cutover.
- Drift-teruglees en eindtoets: zie `docs/features/reconciliatie.md`.

## Hoe testen

Unit- en integratietests per commit (zie de secties hierboven). **E2E 27 sep 2026, lokaal**
tegen de Moneybird-testadministratie "Developer administratie MadeFlow" (echte MadeFlow-code,
lokale database, cutover-override 2026-09-01, token alleen voor die administratie):
- Dagomzet 26 sep (pin 3,27 + contant 3,39 + Mollie 5,45 = 12,11): externe factuur
  `499450678507210500`, twee regels (9% en 21%), drie betalingen (kasboek, kasboek,
  tussenrekening), momentopname `{"0.09": "0.90", "0.21": "0.21"}`.
- Annulering van de pin-order: correctie met boekdatum 27 sep, negatieve factuur
  `499450686523573884` (-3,27) met negatieve betaling.
- Factuur MF-2026-0673 (33,90): `ledger_account_id` per regel op de omzetrekening, state
  `open`, geen mail (Manual). Let op: Moneybird weigert contacten met een e-mail op een domein
  zonder MX (bijv. example.com), en een factuur-snapshot zonder e-mail faalt dicht (bestaand).
- Nachtelijke controle: drift dagomzet 2x ok, factuur 1x ok; eindtoets september sluit op de
  cent op MadeFlow + de proeffacturen van de spike (9%: 2,43 + 0,08 = 2,51; 21%: 2,31 + 0,35 =
  2,66; ongecategoriseerd 0,92 uit een bewuste proefregel). Verklaren per bedrag zet het
  alarm op 0.
- Nog open: dezelfde flow op de feature-server (cron, containers, secrets), zie het plan.

## Wat je hier niet moet doen

- Geen herboeking met terugwerkende kracht van memorialen of oude facturen. Historie
  wordt met een toelichtend memoriaal rechtgezet (besluit 27 sep 2026).
- Geen grootboek-id in `financial_account_id` stoppen: dat zijn twee aparte ID-ruimtes.
- Exact en SnelStart vallen buiten deze wijziging, met één uitzondering: de exportdatum van een
  correctie is de boekdatum (`effective_booking_date`), dus ook daar boekt een correctie op
  de dag van ontstaan.
