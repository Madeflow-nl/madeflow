# Reconciliatie en geld-aansluiting

Maakt de Mollie-black-box narekenbaar: elke nacht leest MadeFlow zijn eigen
boekingen en uitbetalingen terug en controleert of het geld klopt, zonder ooit
iets te schrijven of te corrigeren. Repareren blijft mensenwerk; dit zorgt dat je
het binnen een dag weet in plaats van bij de aangifte. Dit document groeit mee met
het traject `PLAN_FASE5_RECONCILIATIE.md`.

Twee blokken op dezelfde data-laag:

- **Blok A - stille controleur** (dit document, COMMIT_1 e.v.): leest de gesyncte
  boekingen terug uit Moneybird en vergelijkt. Eerst de dagomzet, later met dezelfde
  techniek ook de facturen. Afwijking = belletje voor de bakker + melding in de
  operator-digest (command/alert volgen in COMMIT_2).
- **Blok B - open black box** (later): Mollie-uitbetalingen ophalen en per payout
  aansluiten op de omzet-dagen, zichtbaar in een Uitbetalingen-scherm.

Alles **read-only** richting Moneybird en Mollie.

> **Zelf-bediening-koppeling (juni 2026, los traject)**: bovenop Blok B kan de bakker zijn
> Mollie via OAuth koppelen ("Verbind met Mollie" op de Betaling-tab) i.p.v. een plak-token
> handmatig te plakken. `sync_mollie_payouts` leest via de gedeelde `is_mollie_connected` de
> OAuth-token (met plak-token als fallback) - het ophaal-proces zelf is ongewijzigd. Zie
> `docs/features/mollie-connect.md`.

## Invarianten

Geteste garanties (elke bullet met de test die hem bewijst):

- Dubbele nachtelijke run = één `MolliePayout` per settlement (idempotent) -- `test_idempotent_second_run_no_duplicate` (payments/tests_payout_sync.py)
- Zonder settlements-token nul API-calls (fail-closed) -- `test_no_token_skips_without_api_calls` (payments/tests_payout_sync.py)
- Onverklaard verschil opent een alert; een herstelde run sluit die weer -- `test_onverklaard_creates_alert` + `test_rerun_resolves_and_closes_alert` (payments/tests_payout_classify.py)
- Tot 2 cent = "sluit", vanaf 3 cent = "onverklaard" (de drie-statussen-lat) -- `test_two_cents_within_tolerance_sluit` + `test_three_cents_onverklaard` (payments/tests_payout_classify.py)
- Een betaling van een andere tenant wordt nooit voor deze tenant gematcht -- `test_tenant_b_payment_never_matched_for_a` (payments/tests_payout_sync.py)
- Dagomzet-drift opent een alert bij een afwijkend geboekt totaal en sluit die bij herstel; zonder boekhoud-koppeling nul API-calls -- `test_creates_alert_on_drift` + `test_resolved_drift_closes_alert` + `test_no_credentials_skips_tenant_without_api_calls` (orders/tests_services_accounting_drift.py)

## De lat: wat betekent een verschil

Vastgelegd 12 juni 2026. Per uitbetaling drie statussen:

1. **Sluit** (groen): alles verklaard, geen actie.
2. **Sluit, met bijzonderheden** (groen met voetnoot): verklaarbare regels die buiten
   MadeFlow om gingen (terugbetaling of chargeback via het Mollie-dashboard, een écht
   onbekende betaling buiten MadeFlow, afwijkende kostenregel, dagen van voor de
   MadeFlow-start). Het detail wijst ze aan; geen actie, geen alarm. Betaalde facturen
   worden sinds payout-match herkend als omzet (geen bijzonderheid) - zie `payout-match.md`.
3. **Onverklaard verschil** (rood): MadeFlow krijgt het niet sluitend. Bakker-actie =
   de bestaande support-ingang; los daarvan landt elk onverklaard verschil altijd in
   de operator-digest. Oplopen kan nooit stil.

## Blok A - dagomzet-drift (COMMIT_1)

Per gesynct `DailyRevenue`-record van de **laatste 60 dagen** leest de controleur de
Moneybird-boeking terug en classificeert:

| Uitkomst | Betekenis |
|---|---|
| `ok` | boeking bestaat en het totaal klopt op de cent |
| `amount_mismatch` | boeking bestaat, maar het totaal is gewijzigd (beide bedragen in de melding) |
| `missing` | boeking niet teruggevonden (verwijderd) |
| `unchecked` | niet gecontroleerd deze run (teruglees-fout, of run-plafond bereikt) |

**Hoe het totaal vergeleken wordt.** Een Moneybird general-journal-document heeft geen
los totaalveld; de waarheid zit in de boekingsregels (`general_journal_document_entries`,
elk met `debit`/`credit`). De **som van de debet-zijde** is gelijk aan
`abs(total_incl_vat)` van de dagomzet - voor zowel een normale (positieve) dag als een
negatieve correctie, omdat MadeFlow de betaalkant debiteert en de omzet+btw crediteert
(of omgekeerd bij een correctie). Daarom vergelijken we de debet-som met
`abs(total_incl_vat)`, met **tolerantie 0,00**: MadeFlow schreef de boeking zelf, dus elke
afwijking is betekenisvol.

**Externe verkoopfactuur (vanaf 1 okt 2026, ADR-0014).** Een dagomzet-record met
`accounting_document_type = external_invoice` wordt teruggelezen via
`external_sales_invoices/{id}.json` (met een numeriek id via de batch, zie Batch-teruglees)
en vergelijkt het **getekende**
`total_price_incl_tax` met `total_incl_vat` (een correctie van -10,90 moet ook -10,90 zijn).
Naast de drift draait de **eindtoets** per maand (`accounting_vat_check.py`): btw-rapport van
Moneybird == wat MadeFlow verstuurde (momentopname `accounting_sent_vat`), en
Ongecategoriseerde inkomsten == 0. Uitkomsten als finding-types `vat_report` en
`uncategorized`; per verschilbedrag te verklaren: de ack legt bij de eindtoets geboekt min
verwacht vast (`ack_value_for`), niet het maandtotaal, want dat groeit elke nacht terwijl een
losse Moneybird-creditnota hetzelfde verschil blijft geven (Korenschoof okt 2026: -2,15). Zie
`docs/features/dagomzet-externe-factuur.md`.

**Teruglees-pad.** Eerst `GET .../general_journal_documents/{external_id}.json`; bij een
404 of leeg id terugval op de bestaande referentie-lookup (`DO<datum>-<locatie>`, gedeelde
helper `_daily_revenue_reference` zodat push en teruglees nooit divergeren). Een
**plafond** van standaard ~100 API-calls per run voorkomt een call-storm; records boven
het plafond worden expliciet als `unchecked` gemeld (geen stille truncatie). De
429-retry van de push wordt hergebruikt.
Externe facturen en verkoopfacturen gaan vanaf het drift-batch-plan in batches; zie
"Batch-teruglees" hieronder. Memorialen houden dit losse pad.

**Sweep-volgorde.** Het plafond bepaalt *hoeveel* er gecontroleerd wordt, `_sweep_sorted`
bepaalt *wat* er als eerste aan de beurt is:

1. records met een openstaand probleem (`amount_mismatch`/`missing`), langst niet
   herbevestigd eerst, zodat een gevonden afwijking niet onder het plafond uit beeld raakt;
2. records zonder vastgestelde uitkomst (nooit gecontroleerd, of vorige run `unchecked`),
   nieuwste eerst, zodat verse boekingen meteen langskomen;
3. de rest oplopend op `checked_at`, zodat de sweep rouleert.

Let op bij wijzigen: `checked_at` wordt bij élke run geschreven, ook voor een record dat
juist *niet* gecontroleerd kon worden. Een `unchecked`-finding telt daarom als "nog geen
uitkomst"; zou hij als "net gecontroleerd" gelden, dan sluit een record dat onder het
plafond viel achteraan aan en valt de roulatie stil.

**Fail-closed.** Geen credentials -> tenant overgeslagen met melding, nul API-calls. Een
niet-ondersteunde provider (exact/snelstart) -> expliciet "niet ondersteund", nooit een
halve check die vals `ok` geeft. Deze controle is van Moneybird. Exact leest terug via de
boekingenlijst (`orders/services/providers/exact_readback.py`, ADR-0021 aanvulling 26 nov 2026,
zie `docs/features/exact-koppeling.md`); de bevindingen staan in de nachtelijke melding van de
lijst, niet hier. Een onverwachte respons-vorm of een 500/timeout ->
`unchecked`, geen crash.

> **Aanname (te bevestigen, COMMIT_2 feature-server-E2E):** dat de GET-by-id-respons de
> boekingsregels onder de sleutel `general_journal_document_entries` levert. De live API
> is in COMMIT_1 niet geraakt (read-only spike = COMMIT_4); de tests mocken deze vorm en
> bij een afwijkende vorm faalt de check fail-closed naar `unchecked`.

## Nachtelijke run, alert en digest (COMMIT_2)

Het management-command `check_accounting_drift` draait elke nacht om **23:00** (na
`generate_daily_revenue` 22:30, voor `send_mail_digest` 00:05, zodat de digest verse
resultaten meeneemt). Het loopt de gekoppelde tenants langs (`get_accounting_config`:
`accounting_enabled` + `is_active`), draait de drift-service, en maakt of werkt per
tenant een bakker-alert bij. Per-tenant `try/except`: een fout bij de ene tenant stopt
de run voor de andere niet. `--tenant <slug>` en `--dry-run` (toont drift, schrijft geen
alerts) net als de zuster-commands.

- **Bakker-alert** (de bel): `AlertService.create_or_update_accounting_drift_alert`, type
  `accounting_drift_detected`. Eén open alert per tenant: blijvende drift werkt de
  bestaande alert bij (nooit een stapel nieuwe), opgeloste drift sluit hem. De tekst
  noemt per probleem-dag het afwijkende bedrag (beide bedragen) of "boeking niet meer
  gevonden", afgekapt op de eerste 5 dagen. Sinds v2.98.1 splitst de titel afwijkingen en
  eindtoetsen die niet konden draaien ("2 controles konden niet worden uitgevoerd"), via
  `summarize_drift_counts_from_findings`; een 429 heet dus geen afwijking meer.
- **Operator-digest**: derde koppeling `accounting_drift` ("Boekhouding-controle") in de
  `COUPLINGS`-registry van `core/services/integration_health.py`. Toont een tenant als
  "stuk" bij een open drift-alert én bij een structurele achterstand: meer records met
  status `unchecked` dan één run kan wegwerken (`DEFAULT_MAX_CALLS`), want dan haalt de
  sweep het nooit meer in. Onder die grens is een restant normaal, de sweep rouleert.
  Eén rij per tenant, beide redenen samengevoegd (2 bounded queries; digest-querybudget
  8 -> 9).

Read-only: het command schrijft niets naar de boekhouding, alleen lokale alerts.

**Feature-server-E2E (DoD):** het `--dry-run`-artefact tegen de feature-server-data is een
aparte (rode) productowner-stap vóór deploy; de lokale command-tests (`DriftCommandTests`) dekken
registratie, arg-parsing, alert-creatie, dry-run en de fout-isolatie.

## Factuur-drift (COMMIT_3)

`check_invoice_drift` doet hetzelfde voor gesyncte, niet-credit verkoopfacturen (met
`accounting_external_id`) van de laatste 60 dagen: `GET sales_invoices/{id}.json` (met een
numeriek id via de batch, zie Batch-teruglees) en
`total_price_incl_tax` vergelijken met `Invoice.total_incl_vat` (tolerantie 0,00).
Uitkomsten ok/`amount_mismatch`/`missing`. Facturen zonder extern id worden overgeslagen
(nooit gesynct, dus nooit `missing`); creditnota's vallen buiten scope. De aanname dat
het totaal onder `total_price_incl_tax` staat is te bevestigen bij de feature-server-E2E;
een afwijkende vorm faalt fail-closed naar `unchecked`.

De nachtrun draait beide checks met een **gedeeld plafond**, vooraf verdeeld via
`split_call_budget`: past alles binnen het plafond, dan krijgt elke soort zijn eigen
aantal; zo niet, dan elk minstens de helft, waarbij ongebruikt budget terugvloeit naar de
ander. `estimate_drift_calls` levert de verwachte calls zonder API-call (zie
Batch-teruglees); de dagomzet krijgt de rest van het plafond, zodat er ruimte is voor de
referentie-terugval. Eén gecombineerde
alert onderscheidt de bron per regel ("dagomzet 01-05-2026" / "factuur MF-2026-0001").

> **Waarom de verdeling er is** (prod-bevinding Korenschoof, 26-07-2026): daarvoor kreeg de
> dagomzet het volledige plafond en de facturen alleen het restbudget. Met 123
> dagomzet-records in het venster was dat restbudget structureel nul, en werd er sinds
> 17 juli geen enkele factuur meer gecontroleerd zonder dat iets dat meldde.

## Batch-teruglees (plan drift-batch, okt 2026)

Plan: `docs/plans/PLAN_DRIFT_BATCH_TERUGLEES.md`. Aanleiding: op 1 okt 2026 verbruikte de
sweep het hele plafond (70 dagomzetten + 30 facturen = 100 calls, 47 dagomzetten
`unchecked`) en kreeg de eindtoets daarna een 429. De eindtoets draait sinds v2.98.1 vóór
de sweep, en een niet uitgevoerde eindtoets heet in de alarmtitel "controle kon niet worden
uitgevoerd", niet "boeking wijkt af".

**Wat er verandert.** Externe dagomzet-facturen en verkoopfacturen worden niet meer per
record teruggelezen, maar per soort in één `POST .../synchronization.json` met de eigen
`accounting_external_id`'s, in porties van 100 (`orders/services/providers/moneybird_batch.py`).
Daarna classificeert de drift per record uit het opgehaalde document, zonder HTTP in de lus.
Bedrag-afleiding en tolerantie blijven gelijk (getekend `total_price_incl_tax`).

**Geverifieerd op de testadministratie (spike 1 okt 2026, 9 lees-calls):**
- een onbekend numeriek id valt stil weg (status 200, geen fout);
- het batch-document is veld voor veld gelijk aan de losse GET;
- `id` komt terug als tekst en de volgorde wordt **niet** bewaard: altijd koppelen op id;
- een niet-numeriek id kan de hele portie een 400 geven: zulke id's gaan niet mee in de
  batch maar direct naar de losse terugval;
- header `ratelimit-limit: 150`.

**Niet teruggekomen, per soort** (missing-semantiek ongewijzigd):

| Soort | Niet in de batch-respons | Geen of niet-numeriek id |
|---|---|---|
| externe dagomzet-factuur | referentie-terugval, daarna pas `missing` | geen id: meteen referentie-terugval; niet-numeriek: losse GET, bij 404 de referentie-terugval (oude pad) |
| verkoopfactuur | direct `missing` (zoals een 404 nu) | geen id: overgeslagen (zoals nu); niet-numeriek: losse GET |
| memoriaal | n.v.t.: niet in de batch | ongewijzigd losse pad |

Een mislukte portie maakt alleen de records van díe portie `unchecked`, met de foutreden;
een document met een id dat niet gevraagd is, wordt genegeerd.

**Memorialen blijven per record** (besluit van de productowner, 1 okt 2026). De laatste memoriaal-dagomzet
is van 30 sep 2026 en valt op 29 nov 2026 uit het venster. Gemeten op 1 okt: 117 memorialen
in het venster (correcties zijn eigen records), ongelijk over het venster verdeeld. Met 99
calls voor de dagomzet (1 batch + 98 memorialen) schuift tot ongeveer 20 okt een deel roulerend
door; gemeten op prod zakt het aantal memorialen in het venster op 20 okt naar 98. Daarna past
alles in één nacht. Een batch-pad voor memorialen zou na 29 nov
dode code zijn.

**Plafond.** Het plafond (`DEFAULT_MAX_CALLS`) blijft als vangnet en telt batch-calls én
losse calls; ook de referentie-terugval van een externe factuur die niet uit de batch terugkwam
stopt bij het plafond. Een mislukte batch-portie telt één keer (de batch-call), niet nog eens
per record. Het command verdeelt het plafond met `split_call_budget` op **verwachte calls**
(`estimate_drift_calls`: batch-soorten per portie van 100, de rest één per record), niet op
records; anders kregen de memorialen maar 68 van de 100 (koude blik 1 okt 2026). De facturen
krijgen hun schatting, de dagomzet de rest van het plafond: de schatting rekent geen
referentie-terugval, en zonder die ruimte zou een verdwenen externe factuur nooit `missing`
worden (tweede koude blik, 1 okt 2026). De nachtuitvoer toont ze apart per soort, bijvoorbeeld
`korenschoof factuur: 30 ok, 0 afwijkend, 0 verdwenen, 0 niet-gecheckt (1 batch, 0 los)`
(`DriftRunResult.batch_calls`). Verwachting Korenschoof: hooguit 4 batch-calls plus één losse call per
memoriaal, samen hooguit het plafond (117 memorialen op 1 okt, 98 op 20 okt, 0 na 29 nov).

## Blok B - Settlements API toegang (COMMIT_4, docs-only)

Voorbereiding op Blok B (Mollie-uitbetalingen). Vastgesteld uit de Mollie-documentatie
(12 juni 2026; de empirische prod-call is bewust overgeslagen op akkoord van de productowner - de docs
zijn eenduidig, een GET met een API-key zou enkel een 401/403 bevestigen):

- **Auth**: de Settlements API vereist een **organization-level Advanced access token**
  (of OAuth) met scope **`settlements.read`**. Een gewone per-tenant betaal-key
  (`tenant.mollie_api_key`) wordt **niet** geaccepteerd voor de settlement-endpoints.
- **Endpoints** (alle `settlements.read`): `GET /v2/settlements` (lijst; paginering via
  `from` + `limit`, max 250), `GET /v2/settlements/{id}`, en per settlement
  `.../payments`, `.../refunds`, `.../chargebacks`, `.../captures` - de bouwstenen voor de
  aansluiting (gematchte betalingen + verklaarbare refunds/chargebacks).
- **Settlement-object** (basis voor het `MolliePayout`-model in COMMIT_5): `id`,
  `reference`, `status`, `settledAt`, `amount`, en `periods` met per maand de
  revenue/`costs`-breakdown.

**Consequentie voor COMMIT_5/6**: Blok B is niet zelf-bedienbaar met de bestaande
betaal-key. Per tenant is een organization access token nodig: het veld
`TenantPaymentSettings.mollie_settlements_token` (`EncryptedCharField`, payments-app) dat de
bakker eenmalig plakt uit zijn Mollie-dashboard (Advanced access token met `settlements.read`).
Gekozen plek: `TenantPaymentSettings` (payment-config, OneToOne tenant bestaat al, geen
core-migratie) i.p.v. `core.Tenant`. De ophaal-service (COMMIT_6) gebruikt het via
`set_access_token` (niet `set_api_key`). Een volledige Mollie-OAuth-flow (zoals Moneybird/Exact
in `accounting_oauth.py`) is het zwaardere alternatief, buiten scope tenzij gewenst.

**Token-valkuil (bevestigd 13 juni 2026 bij de E2E):** de Advanced access token MOET in
**live-modus** worden aangemaakt in het Mollie-dashboard. Een per ongeluk in test-modus
aangemaakte token geeft `BadRequestError: This API endpoint is only available in live mode`
op de settlement-endpoints (settlements bestaan alleen live). Met een echte live-token is
geen `testmode`-parameter nodig - `client.settlements.list()` werkt direct. De
bakker-instructie bij het instellen is dus: maak de token aan terwijl het dashboard op
**live** staat, niet op test.

## Blok B - MolliePayout-model (COMMIT_5)

`MolliePayout` (`payments/models.py`) is de lokale spiegel van een Mollie-settlement: één
record per settlement, tenant-gescoped (`TenantQuerySet` + `UniqueConstraint(tenant,
settlement_id)`, FK `on_delete=PROTECT`). De nachtelijke ophaal-service (COMMIT_6) vult het;
classificatie en aansluiting (sluit / bijzonderheden / onverklaard) komen additief in
COMMIT_7.

Velden: `settlement_id`, `status` (Mollie-spelling open/pending/paidout/failed), `settled_at`
(leeg zolang niet uitbetaald), `gross_amount`/`cost_amount`/`net_amount` (EUR), `periods`
(JSONField) en `fetched_at`. Geen secrets, geen classificatie-velden.

**JSONField-begrenzing**: `periods` bevat alleen de revenue/cost-regels per periode die de
aansluiting nodig heeft, niet de volledige Mollie-API-respons. Een ongelimiteerde API-dump zou
onbeheersbaar groeien en overbodige data opslaan; de ophaal-service (COMMIT_6) destilleert de
begrensde vorm.

## Blok B - payout-ophaal-service (COMMIT_6)

`sync_payouts_for_tenant(tenant)` (`payments/payout_sync.py`) haalt de Mollie-settlements op
en spiegelt ze in `MolliePayout`. **Read-only** (alleen GET's). Auth via
`set_access_token(token)` met `TenantPaymentSettings.mollie_settlements_token` - NIET
`set_api_key` (de betaal-key werkt niet voor settlements). **Fail-closed**: zonder token wordt
de tenant overgeslagen met melding en nul API-calls. **Idempotent en herdraaibaar**: upsert op
`(tenant, settlement_id)`, de status volgt mee bij een latere run (open -> paidout).

Per settlement: `net_amount` = `settlement.amount`, `gross_amount`/`cost_amount` gesommeerd uit
`periods` (revenue/costs). De onderliggende betalingen worden gematcht aan lokale
`Payment`-records op `mollie_payment_id` (scoping via `order__tenant`, lege id overgeslagen) en
per dag geaggregeerd in `periods["matched_days"]`. Betalingen die we lokaal niet kennen (van
voor de MadeFlow-start) tellen als `periods["unmatched_payments"]` - "buiten MadeFlow-periode",
geen fout. Een Mollie-API-fout propageert zodat de nachtrun per tenant kan isoleren.

De nachtrun is het command `sync_mollie_payouts` (cron **23:15**, na de drift-check 23:00; eigen
run zodat falen het drift-command niet meesleept), met `--tenant` en `--dry-run`. `--dry-run`
haalt wél op maar schrijft niets lokaal weg - bedoeld voor de feature-server-verificatie.

> **De echte Mollie-call gebeurt pas bij de nachtrun/feature-server-E2E** (een org-token op de
> server). De code en tests raken nooit de live API (client volledig gemockt). Het
> `--dry-run`-artefact tegen de feature-server is een open (rode) productowner-stap vóór deploy.

## Blok B - aansluit-berekening, de drie-statussen-lat (COMMIT_7)

`classify_payouts_for_tenant` (`payments/payout_classify.py`) past per payout de vastgelegde
lat toe, direct na het ophalen (één nachtrun, één schrijver). De **rekensom**:

```
restverschil = nettobedrag op de bank
             - (gematchte betalingen + herkende facturen + buiten-periode-betalingen
                + refunds + chargebacks - Mollie-kosten)
```

(refunds en chargebacks zijn negatief). Dan de lat - **drempels vastgelegd door de productowner, niet
stilletjes wijzigen**:

- restverschil binnen **0,02** (centtolerantie afronding) én geen bijzondere regels -> **Sluit**.
- binnen 0,02 mét verklaarbare regels (refund / chargeback / betaling buiten MadeFlow) ->
  **Sluit met bijzonderheden**; het detail (`explained_lines`) wijst ze aan. Mollie-kosten staan
  altijd in het detail maar zijn normaal en triggeren géén bijzonderheid. Betaalde facturen idem:
  herkend als omzet (`matched_facturen`, in het detail als 'facturen'), tellen mee in toegewezen
  maar zijn geen bijzonderheid - zie `payout-match.md`.
- restverschil **> 0,02** -> **Onverklaard** (rood). `unexplained_amount` bewaart het bedrag.
- settlement nog niet uitbetaald (status open/pending) -> **Onderweg** (neutraal, geen oordeel).

De uitkomst staat op het record (`reconciliation_status`, `explained_lines`,
`unexplained_amount`, `classified_at`); scherm en digest hoeven straks niets te herberekenen.
Een onverklaard verschil blijft staan tot een her-run aantoonbaar sluit. Het voedt één open
bakker-alert per tenant (`payout_mismatch`, aantal + som onverklaard, create_or_update-dedup).

**Escalatie (COMMIT_7b)**: een **patroon** - 2 payouts op rij onverklaard óf cumulatief
>25 euro onverklaard in het lopende kalenderjaar (per tenant + jaar gescoped, `settled_at.year`)
- markeert de alert met "Patroon: ..." en een oploop-zin. De **operator-digest** krijgt een
vierde koppeling `payout` ("Uitbetalingen", `_payout_statuses` in `integration_health.py`): 1
bounded query op de open `payout_mismatch`-alerts (digest-querybudget 8 -> 9), die de
patroon-titel uitlicht.

## Blok B - Uitbetalingen-scherm (COMMIT_8)

Het bakker-scherm onder Rapportage (`rapportage/uitbetalingen/`, owner-only via
`@role_required(ROLE_OWNER)` - financiele data). Read-only: leest uitsluitend de
opgeslagen classificatie (geen herberekening, geen Mollie-call in de request). Opbouw
exact naar `docs/plans/PLAN_FASE5_RECONCILIATIE_MOCKUP.html` (v2), smaak-akkoord van de productowner
12 juni 2026 via render-check (desktop + 375px, drie states).

- **Lijst** (`payments/views_payout.py`, `templates/payments/uitbetalingen.html`):
  desktop-tabel + mobiel kaart-patroon, per payout uitbetaaldatum / periode / omzet via
  Mollie / Mollie-kosten / op de bank / status-badge (Sluit groen, Sluit met
  bijzonderheden groen, Onderweg neutraal, Onverklaard verschil rood + bedrag; mobiel
  toont rood alleen "Verschil"). Boven de tabel de cumulatief-teller "Onverklaard dit jaar".
- **Detail-uitklap op de plek** (`_payout_detail.html`): per dag MadeFlow-omzet vs in de
  uitbetaling (afwijkende dag rood met "!"), de "Ingehouden door Mollie"-regels, op de
  bank, en bij onverklaard de conclusie "Het verschil zit op <dag>" + de bestaande
  support-ingang (`{% whatsapp_support %}`, geen nieuwe mailroute).
- **States**: normaal / leeg ("Nog geen uitbetalingen") / niet-gekoppeld ("Geen
  Mollie-koppeling actief" + link naar instellingen).
- **Paginering**: GET-Form `PayoutListForm` (`payments/forms.py`, terugval naar 1, geen raw
  `request.GET.get`), Paginator 25, geen N+1 (dag-aggregaten staan op het record).
- **Belletje**: `payout_mismatch` toegevoegd aan de danger-kleurbinding in `base.html`.
- Bedragen NL-geformatteerd via `USE_L10N` (komma-decimaal); bewust geen duizendtal-punt
  (zou een globale setting vergen). De ophaal-service slaat per dag ook het
  settlement-bedrag op (`matched_days`), zodat het detail het per-dag-vergelijk kan tonen.

## Support-snapshot (COMMIT_9)

Drukt de bakker bij een onverklaard verschil op "Vraag MadeFlow om mee te kijken", dan
bevat het plak-klare context-snapshot in de supportmail (`build_support_snapshot`,
`core/services/support_service.py`) een compacte sectie "Geld-aansluiting (open punten)":
de open onverklaarde `MolliePayout`-records (datum + verschil, max 5) en de open
`accounting_drift_detected`/`payout_mismatch`-alerts (datum + titel, max 3). Twee bounded
queries, tenant-gescoped. Sluit alles, dan ontbreekt de sectie volledig (geen ruis). Geen
nieuwe mailroute - het bestaande support-snapshot-mechanisme rendert de sectie integraal mee.

## Verklaren (handmatig als afgehandeld)

Een afwijking die de controle vindt - een drift-boeking (Blok A) óf een onverklaard
payout-verschil (Blok B) - kan een mens als "dit klopt, niet meer melden" wegzetten,
zonder de controle slapper te maken en zonder iets in Moneybird/Mollie te raken. Eén
**generiek** mechanisme dient beide blokken. (Het verklaar-pad en het scherm volgen in
latere commits; deze sectie beschrijft het fundament.)

**Model `ReconciliationAck`** (`core/models/reconciliation.py`, tenant-gescoped via
`TenantQuerySet.for_tenant`). Bewust **geen FK** naar een orders- of payments-model: dat zou
de twee apps koppelen. In plaats daarvan een neutrale `scope` + string-`key`:

| Veld | Betekenis |
|---|---|
| `tenant` | eigenaar van de ack (FK) |
| `scope` | wélke controle: `drift_invoice` / `drift_daily_revenue` / `payout` (`AckScope`) |
| `key` | het record binnen die scope (bv. record-id of settlement-id) |
| `accepted_value` | het bedrag dat op het moment van verklaren is geaccepteerd |
| `reason` | optionele toelichting van de mens |
| `created_by` | wie verklaarde (FK user, `SET_NULL` zodat de ack een verwijderde gebruiker overleeft) |
| `created_at` | wanneer |

Uniek op (`tenant`, `scope`, `key`): per afwijking hoogstens één ack.

**Invariant - verklaard geldt alleen bij ongewijzigd bedrag.** De ack legt
`accepted_value` vast, niet een blinde "stil"-vlag. De probleem-telling vergelijkt
`accepted_value` met het huidige bedrag van de afwijking: gelijk -> gedempt; gewijzigd of de
boeking verdween (`missing`) -> de melding komt terug. Zo wordt de controle nooit stil blind
voor een afwijking die ná het verklaren veranderde. Bij de eindtoets is "het bedrag" het verschil
geboekt min verwacht; bij dagomzet en factuur het geboekte bedrag. Mislukt de eindtoets van een
verklaarde maand, dan wordt die maand `unchecked` ("controle kon niet worden uitgevoerd"),
zodat een verklaring een stilgevallen controle nooit verbergt; een onverklaarde afwijking
blijft bij een mislukte controle gewoon staan. Een memoriaal na de cutover maakt de eindtoets
`missing` (nooit te verklaren), zodat een verklaring op het verschil hem niet dempt.

**Findings opslaan + ack-bewuste telling (drift, Blok A).** De nachtrun `check_accounting_drift`
rekende de drift eerst alleen in-memory; nu upsert hij elke uitkomst naar
`AccountingDriftFinding` (`orders/models/drift.py`, de laatste uitkomst per
`(tenant, record_type, record_id)`) en telt de bakker-alert **uit die opslag**
(`summarize_drift_from_findings`): probleem = status `amount_mismatch`/`missing`, behalve een
`amount_mismatch` met een `ReconciliationAck` (scope `drift_daily_revenue`/`drift_invoice`,
key = record-pk) waarvan `accepted_value` gelijk is aan het huidige `booked_total`. `missing`
wordt nooit gedempt. Eén bron voor melding én scherm, zodat ze niet uiteenlopen; twee queries
(findings + acks), geen N+1. `--dry-run` blijft volledig read-only (geen opslag, geen
ack-weging - het is een ruwe preview).

**Verklaar-actie + scherm (drift).** De backoffice-actie "Dit klopt - niet meer melden" loopt
via `DriftAckForm` (buitendeur, ADR-0002) -> `acknowledge_drift_finding`
(`orders/services/drift_ack.py`, fail-closed vangnet: weigert `missing`/`ok`/cross-tenant) ->
legt een `ReconciliationAck` vast met `accepted_value = ack_value_for(finding)` (geboekt
bedrag; bij de eindtoets het verschil) + `log_activity`
("drift_verklaard"). Het owner-only scherm **Boekhouding-controle**
(`orders/views_boekhouding_controle.py` + `templates/orders/boekhouding_controle.html`, onder
Rapportage, zusterpagina van Uitbetalingen) toont de open afwijkingen (rood gemarkeerd, per
`amount_mismatch` de knop; `missing` zonder knop want niet verklaarbaar), een ingeklapte sectie
"Eerder verklaard", en de niet-gekoppeld-/groene states. Read-side `drift_findings_for_screen`
(geen Moneybird-call, 2 queries); POST bindt de Form -> service -> PRG. De
`accounting_drift_detected`-melding deep-linkt hiernaartoe.

**Verklaar-actie + telling (payout, Blok B).** Hetzelfde mechanisme op het payout-spoor:
`PayoutAckForm` -> `acknowledge_payout` (`payments/payout_ack.py`, fail-closed: alleen een
`onverklaard` verschil, niet cross-tenant) legt een `ReconciliationAck` (scope `payout`,
key = `settlement_id`, `accepted_value = unexplained_amount`) vast + `log_activity`
("payout_verklaard"). De nachtelijke `classify_payouts_for_tenant` telt een onverklaarde
payout **niet** in de `payout_mismatch`-alert (count/totaal) of het patroon-alarm
(`_is_escalated`) als er een ack is met `accepted_value` gelijk aan het huidige
`unexplained_amount` (helpers `acked_payout_keys` + `is_payout_acked`); `reconciliation_status`
blijft ongewijzigd (classificatie eerlijk, ack is de demper). Verandert het verschil, dan
matcht de ack niet meer en meldt het weer. Op het **Uitbetalingen-scherm**
(`payments/views_payout.py` + `_payout_detail.html`) staat bij een onverklaard verschil een
"Dit klopt - niet meer melden"-knop in de detail-uitklap (bij de support-ingang); na het
verklaren oogt de regel afgehandeld - een verzachte groene **"Verklaard"**-badge i.p.v. de
rode "Onverklaard verschil"-badge - en valt het bedrag uit de teller "Onverklaard dit jaar"
(ook ack-bewust). POST bindt `PayoutAckForm` -> `acknowledge_payout` -> PRG.

## Waar de code leeft

- `orders/services/accounting_drift.py` - `check_daily_revenue_drift(config, *, max_calls)`,
  buitenkant met dispatch op `config.provider`, in de praktijk alleen Moneybird; result-objecten
  `RecordDrift` + `DriftRunResult`.
- `orders/services/accounting_drift.py` - `check_invoice_drift()` + gedeelde gate
  `_preflight()`; `summarize_drift_for_alert(*results)` (combineert dagomzet + factuur,
  per regel een `label`).
- `orders/services/providers/moneybird.py` - `fetch_daily_revenue_booked_total()` +
  `_get_general_journal_document()` (dagomzet) + `fetch_invoice_booked_total()` (factuur,
  `sales_invoices/{id}.json`) + `_daily_revenue_reference()` (gedeeld met `push_daily_revenue`).
- `orders/services/providers/moneybird_batch.py` - `fetch_documents_by_ids()`: verkoopfacturen
  en externe facturen per portie van 100 via `POST .../synchronization.json` (drift-batch).
- `orders/services/accounting_drift.py` - `estimate_drift_calls()` (verwachte calls voor de
  budgetverdeling), `_prefetch()` en `_sweep()` (batch + losse terugval binnen het plafond).
- `orders/management/commands/check_accounting_drift.py` - de nachtelijke run.
- `alerts/services.py` - `AlertService.create_or_update_accounting_drift_alert()`.
- `core/services/integration_health.py` - `_drift_statuses()` + `COUPLINGS`-entry
  `accounting_drift` (operator-digest).
- `scripts/crontab` (23:00) + `platform_admin/architecture_cron.py` (dashboard-entry).

## Hoe testen

`python manage.py test orders.tests_services_accounting_drift --keepdb` - Moneybird gemockt
via `@patch` op `_request_with_retry`, tijd bevroren via `FrozenTimeMixin`. Dekt happy,
afwijkend bedrag, negatieve correctie, verdwenen, fail-closed (nul calls), tenant-isolatie,
plafond en het 60-dagen-venster - voor dagomzet én facturen (incl. geen-extern-id-overslaan,
creditnota-uitsluiting en het gedeelde plafond). De batch-teruglees: `orders.tests_moneybird_batch`
(porties, koppelen op id, niet-numerieke id's, mislukte portie) en
`orders.tests_services_accounting_drift_batch` (batch in de drift, plafond op de terugval,
budget op verwachte calls, verdwenen externe factuur via het nachtcommando).

### Dry-run E2E op de feature-server (12 juni 2026)

Na merge naar `feature` (`3c2c9e0b`) + `make deploy-test` gedraaid op de feature-server
(`deploy@feature-server`, container `bakery-feature-web-1`):

- **`sync_mollie_payouts --dry-run`** (Blok B): alle drie de feature-tenants (`default`,
  `demobakker-feature`, `testbakker-feature`) overgeslagen met "Geen Mollie settlements-token;
  tenant overgeslagen." De fail-closed-gate werkt zoals ontworpen. De échte Mollie-settlements-API-call
  is hiermee NIET geoefend: zonder org-token (`settlements.read`) op een tenant komt de code nooit
  bij Mollie. De feature-server heeft alleen test-tenants zonder Mollie-data, dus de eerste echte
  call hoort bij een tenant met een org-token én echte settlements (Korenschoof op prod) - aparte stap.
- **`check_accounting_drift --dry-run`** (Blok A): schoon gedraaid, geen drift-output - de
  feature-test-tenants hebben geen Moneybird-gesyncte boekingen om terug te lezen. Verwacht.
  Klein observability-punt: het command logt geen "Done: N gecheckt"-samenvatting (zou een
  geruststellende afsluitregel zijn).

Bewezen: de gedeployde code draait gezond (migraties toegepast, commands laden, geen runtime-fouten)
en de fail-closed-route van Blok B klopt.

### Echte Mollie-settlements-call geverifieerd (13 juni 2026)

Read-only probe lokaal met een **live** organization access token van Korenschoof (niet via prod - een
org-token leest de org-data ongeacht waar de call vandaan komt). Het exacte code-pad uit
`payout_sync.py` (`client.settlements.list()` + per settlement `.payments/.refunds/.chargebacks.list()`,
zonder `testmode`-parameter) haalde **10 live settlements** op:

- **Response-shape bevestigd**: `id`, `reference`, `status` (`paidout`), `settled_at`, `amount`
  (`{value, currency}`), `periods` (`{jaar: {maand: {costs, invoiceId, ...}}}`) - exact wat
  `MolliePayout` + `_extract_gross_cost` verwachten.
- **Sub-resources werken**: `payments.list()` (18 op de eerste settlement), `refunds.list()` en
  `chargebacks.list()` (0) - geen scope-fouten.
- **Consistent met de werkelijkheid**: settlement `stl_fjht8u` = EUR 609,23 is de payout die
  eerder handmatig is gereconcilieerd voor Korenschoof.
- **Geen code-bug**: een eerder vermoeden (ontbrekende `testmode`) was vals; het kwam puur door
  een per ongeluk in test-modus aangemaakte token (zie de token-valkuil bij COMMIT_4).

## Wat bewust niet

- **Schrijven of corrigeren** in Moneybird of Mollie, automatisch boeken, bank-koppeling:
  nooit in deze fase. Controleren, niet repareren.
- **Creditnota-drift**: pas als fase 4 de providers gelijktrekt (volgt het factuur-id-spoor).
- **Blok B (payouts + scherm)**: latere commits.
