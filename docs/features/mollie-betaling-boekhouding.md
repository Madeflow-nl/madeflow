# Mollie-betaling automatisch als betaald registreren in de boekhouding

**Status**: code af + **productie-E2E bevestigd v2.15.3, 28 mei 2026** (tenant `korenschoof`,
factuur KRS-2026-0021/Moneybird `488380875289921227`) — **maar alleen voor de
Moneybird->MadeFlow-weg (Gap B)**. Zie "Open verificaties (E2E)" voor het bewijs en de
opruim-stappen.

> **Correctie 2026-06-14 (PLAN_MOLLIE_FACTUUR_BETAALD, COMMIT_1)**: de Mollie-betaallink-
> callback (Gap C, `invoice_payment_webhook`) was sinds v2.15.3 **stil kapot** en is nooit
> via een echte callback ge-E2E'd. De webhook checkte een `status`-veld dat een Mollie
> `PaymentLink` niet heeft (erft van `dict`, kent alleen `paidAt`/`is_paid()`), dus
> markeerde nooit betaald. Gefixt door de betaald-logica te verplaatsen naar de gedeelde
> service `orders/services/invoice_payment_confirm.py`
> (`confirm_invoice_paid_from_mollie`), die op het echte `paidAt`-veld beslist, plus het
> herstel-commando `reconcile_invoice_payments`. **LIVE op productie (v2.35.0, 14 juni 2026)**;
> de echte-callback-feature-server-E2E (ADR-0005) is **geslaagd** (zie "Open verificaties").

> **Correctie 2026-07-04 (webhook-host)**: `create_invoice_payment_link`
> (`orders/services/invoice_email.py`) bouwde de `webhookUrl` uit de globale
> `settings.SITE_URL`, die op prod nog op een inmiddels verdwenen tenant-host stond
> (`bestellen.koekenhuis.example`). Mollie's betaald-callback landde daardoor op een dode host
> (404) en de factuur bleef open, terwijl de klant wél had betaald (o.a. KRS-2026-0020,
> -0046). De **redirect** werd al wel per-tenant gebouwd; alleen de webhook niet. Gefixt
> door de webhook-host uit `tenant.get_shop_domain()` te halen (SITE_URL enkel nog als
> fallback voor tenants zonder eigen geverifieerd domein). De reeds-verstuurde links
> houden hun kapotte `webhookUrl` bij Mollie; die worden via `reconcile_invoice_payments`
> rechtgezet. Los aandachtspunt: `SITE_URL` op prod hoort naar een levende host (raakt ook
> de bakker-mail-link `{SITE_URL}/orders/facturen/`).
Plan: `docs/plans/PLAN_MONEYBIRD_BETAAL_SYNC.md` (vorige iteratie:
`docs/plans/PLAN_MOLLIE_BETALING_BOEKHOUDING.md`). Provider-key-fix-keten:
`docs/plans/PLAN_FIX_MONEYBIRD_PROVIDER_KEYS.md` (v2.15.3).

## Wat

Een via Mollie betaalde factuur komt automatisch op "Betaald" in Moneybird, zodat de
bakker dat niet handmatig hoeft af te letteren. MadeFlow registreert een payment op de
Moneybird-factuur met het Mollie `transaction_identifier` (`tr_...`); Moneybird koppelt
die betaling daarna zelf aan de Mollie-payout die via de bank binnenkomt.

Alleen Moneybird. Exact = later apart, SnelStart = niet van toepassing (bank-afletteren).

## Waarom

Drie gaten in de huidige koppeling (geverifieerd, sessie 2026-05-26):

- **Gap A**: de factuur-payload naar Moneybird bevat geen betaling-info
  (`orders/services/providers/moneybird.py`).
- **Gap B**: het `tr_...` van een betaalde factuur-betaallink wordt nergens opgeslagen
  (`orders/services/invoice_email.py`, `orders/models/invoice.py`).
- **Gap C**: de invoice-webhook zet lokaal `is_paid=True` maar stuurt niets naar Moneybird
  (`payments/views_invoice_webhook.py`). _Let op (2026-06-14): het "sturen naar Moneybird"
  is intussen via `flag_payment_pending_if_moneybird` toegevoegd, maar bleek onbereikbaar
  door de `status`-bug — zie de correctie bovenaan._

Gevolg: de bakker moet elke Mollie-betaling met de hand afletteren in Moneybird.

## Waar de code gaat leven

- **Statusspoor op Invoice** (COMMIT_1, dit): `accounting_payment_status` +
  `accounting_payment_synced_at` + `accounting_payment_external_id` +
  `accounting_payment_attempts`, plus de model-methodes `mark_payment_pending`,
  `mark_payment_synced`, `mark_payment_failed`. Migratie
  `orders/migrations/0053_invoice_accounting_payment_fields.py`. Los van het bestaande
  factuur-sync-spoor (`accounting_sync_status`).
- **Moneybird `push_payment`** (COMMIT_2, gebouwd): provider-functie in
  `orders/services/providers/moneybird.py`. Zie sectie "Moneybird payment-registratie".
- **Service `sync_invoice_payment`** (COMMIT_3, gebouwd): nieuw module
  `orders/services/accounting_payment_sync.py`, inclusief tr_id-helper voor geval A en B.
  Zie sectie "Service: betaling-registratie".
- **Achtergrond-command + wiring** (COMMIT_4, gebouwd): `sync_accounting_payments`-command,
  `pending`-vlag op de twee call-sites (webhook + auto-factuur), retry-integratie, melding.
  Zie sectie "Wiring, command en retry".
- **Backoffice-indicator** (COMMIT_5): badge op de factuur-detailpagina.

## Moneybird payment-registratie

`push_payment(config, external_invoice_id, transaction_identifier, price, payment_date, financial_account_id="") -> str`
in `orders/services/providers/moneybird.py` registreert een betaling op een bestaande
Moneybird-factuur. Het hergebruikt de bestaande helpers (`_get_headers`, `_api_url`,
`_request_with_retry`) en spiegelt de error-afhandeling van `push_invoice`.

- **Endpoint**: `POST sales_invoices/{external_invoice_id}/payments.json`.
- **Payload**: `{"payment": {"price": <str>, "payment_date": <str>, "transaction_identifier": <str>}}`,
  plus `financial_account_id` als die is meegegeven (bitcoin-pad, zie hieronder).
- **Return**: het Moneybird payment-id uit de response.
- **Fout**: non-2xx -> `AccountingSyncError` (geen stille success).

Het `transaction_identifier` is het Mollie `tr_...`; Moneybird koppelt de betaling daarop
automatisch aan de Mollie-payout. `transaction_identifier` is geen secret (geen encryptie).

**Update (bitcoin-factuur-betaling, jul/aug 2026):** `financial_account_id` is inmiddels een
optionele parameter en wordt op het bitcoin-pad meegestuurd, uit een eigen tenant-instelling
(de tegenrekening uit Instellingen > Boekhouding, niet uit de grootboek-mapping). Het
Mollie-pad stuurt nog altijd de minimale payload. Zie
`docs/features/bitcoin-factuur-betaling.md` sectie "Boekhouding".

## Factuur open boeken (`ensure_invoice_open`)

`ensure_invoice_open(config, external_invoice_id) -> None` in
`orders/services/providers/moneybird.py` zet een Moneybird-concept-factuur (state
`draft`) administratief op "open", zodat er een betaling op geregistreerd of
afgeletterd kan worden.

**Waarom nodig**: afletteren werkt in Moneybird alleen op een verstuurde/open factuur.
Een concept heeft slechts een voorlopig kenmerk en is niet koppelbaar aan een
banktransactie of Mollie-payout. Live bevestigd (SSH-test 2026-05-27): `push_payment`
op een concept faalt met `400 cannot_register_payment_for_invoice`; na de open-stap
slaagt het. Geldt voor bank (op factuurnummer) en Mollie (op het `tr_`).

- **State-check**: `GET sales_invoices/{id}.json`; alleen bij `state == "draft"` volgt
  de send. Idempotent: een al-open/verstuurde/betaalde factuur wordt niet opnieuw
  verstuurd.
- **Open-stap**: `PATCH sales_invoices/{id}/send_invoice.json` met
  `{"sales_invoice_sending": {"delivery_method": "Manual"}}`. **"Manual" = geen
  e-mail**: de factuur wordt geboekt zonder dat Moneybird hem naar de klant mailt
  (MadeFlow verstuurt de factuur zelf).
- **Fail-closed**: non-2xx op de state-ophaal of de send -> `AccountingSyncError`, geen
  stille "open"-aanname.

Hergebruikt de bestaande helpers (`_get_headers`, `_api_url`, `_request_with_retry`) en
spiegelt de error-afhandeling van `push_payment`.

### Webhook-registratie bij OAuth-koppelen

`register_moneybird_paid_webhook(config)` in `orders/services/accounting_oauth.py`
registreert na een succesvolle Moneybird-OAuth-koppeling een webhook voor
`sales_invoice_state_changed_to_paid` bij de tenant-administratie, zodat Moneybird
later kan seinen dat een factuur betaald is (Gat B).

- **Endpoint** (registratie): `POST {admin_id}/webhooks.json` met velden top-level
  (geen `webhook`-wrapper, anders dan bv. `sales_invoices.json`):
  `{"url": "<MadeFlow-endpoint>", "enabled_events": ["sales_invoice_state_changed_to_paid"]}`.
  Het event-veld heet `enabled_events`, niet `events` (bevestigd via
  developer.moneybird.com/webhooks/).
- **OAuth-scope**: registratie vereist de `settings`-scope op de access-token. Onze
  `moneybird_oauth_start` vraagt expliciet `sales_invoices settings documents bank`
  (Moneybird-default zonder `scope=` is alleen `sales_invoices`, wat onvoldoende is
  voor webhook-API en 400 "no permission to access settings" geeft).
- **URL-constante**: `MONEYBIRD_PAID_WEBHOOK_PATH = "/webhooks/moneybird/invoice-paid/"`,
  gehangen aan `https://{MADEFLOW_DOMAIN}`. De daadwerkelijke route in `urls_landing`
  hangt onder die constante (COMMIT_5).
- **Token-opslag**: het door Moneybird teruggegeven `token` komt in
  `AccountingConfig.webhook_token` (EncryptedCharField, max_length=200). Geheim,
  Fernet-versleuteld, nooit gelogd.
- **Aanroep**: `moneybird_oauth_callback` roept de service aan **na** `config.save()`.
  De view bevat geen registratie-logica (blijft dun).
- **Idempotent**: als `config.webhook_token` al gevuld is wordt geen tweede registratie
  gedaan (eenvoudige variant; spaart een GET-call). Een tweede OAuth-koppel zonder
  tussentijdse disconnect skipt dus terecht.
- **Fail-open**: een mislukte registratie laat de OAuth-koppeling staan (gelogd, geen
  exception naar buiten). De bakker komt niet vast te zitten op een
  technische webhook-hapering tijdens het koppelen.
- **Disconnect**: `accounting_disconnect` wist nu ook `webhook_token` (naast
  `credentials`), zodat een re-koppel een verse webhook-registratie krijgt. Cleanup van
  de Moneybird-kant (een DELETE op `webhooks/{id}.json`) is **niet** in deze flow; de
  registratie blijft achter in Moneybird tot iemand 'm daar opruimt. Bij re-koppelen
  maakt MadeFlow simpelweg een nieuwe; oude webhook-events worden door MadeFlow
  genegeerd omdat het token niet meer overeenkomt.

### Inkomend paid-webhook + Celery-taak

Het tegenstuk van de webhook-registratie: een endpoint op `madeflow.nl` dat
Moneybirds `sales_invoice_state_changed_to_paid`-event ontvangt en de MadeFlow-factuur
op betaald zet (Gat B compleet).

- **Endpoint**: `POST https://madeflow.nl{MONEYBIRD_PAID_WEBHOOK_PATH}` ->
  `orders/views/moneybird_webhook.py:moneybird_invoice_webhook`. Gehangen op
  `bakery_backoffice/urls_landing.py` (cross-domain, geen tenant op de host).
  `@csrf_exempt @require_POST @ratelimit(key="ip", rate="60/m", method="POST", block=True)`.
- **Validatie**: `MoneybirdWebhookForm` valideert de geparste JSON-body (velden
  `administration_id`, `webhook_token`, `entity_id`, `entity_type`, `action`).
  Geen `request.POST.get`.
- **Tenant-resolutie**: lookup `AccountingConfig` op `provider="moneybird"`,
  `is_active=True`, `credentials__administration_id=<payload>`. Daarna token
  vergelijken via `secrets.compare_digest` (timing-safe). `webhook_token` is een
  `EncryptedCharField` met varierende ciphertext -> niet direct queryable; daarom
  eerst admin-lookup, dan token-verify.
- **Status-matrix**:
  - Ongeldige JSON / Form-invalid -> **200** + log warning + no-op. Moneybird doet
    bij webhook-registratie een pre-flight POST naar de URL en weigert te registreren
    als die geen 200 teruggeeft (error: "URL responds with HTTP code X, expected 200").
    Veilig omdat zonder geldig token + admin geen factuur ooit op betaald komt.
  - Onbekende `administration_id` -> 200 + log warning + no-op (geen Moneybird-retry forceren).
  - Token-mismatch op bekende administratie -> 401 (fail-closed, verdacht).
  - `action != "sales_invoice_state_changed_to_paid"` -> 200 + no-op.
  - Happy -> 200 + Celery-taak in wacht.
- **Celery-taak** `orders/tasks.py:process_moneybird_paid_webhook(tenant_id, external_invoice_id)`:
  `@shared_task` met `autoretry_for=(Exception,)`, `retry_backoff=True`, `max_retries=5`.
  `select_for_update` op `Invoice(tenant_id=..., accounting_external_id=...)`; al-betaald
  -> no-op; een creditfactuur die in Moneybird betaald wordt krijgt ook `refunded_at`
  (status Terugbetaald); onbekende factuur -> log + no-op (geen retry-loop). Tenant-isolatie is hard:
  de filter scoped expliciet op `tenant_id`.
- **Idempotentie**: er is GEEN per-push `Idempotency-Key`-header in de Moneybird-payload
  (anders dan het originele plan veronderstelde). De DB-laag dedupliceert: `select_for_update`
  serialiseert gelijktijdige taken en de `is_paid`-check skipt herhalingen. Voor het
  primaire "dubbele push"-scenario voldoende; voor een attacker-replay vangt het
  fail-closed token-check de meerderheid af.
- **Geen terug-push naar Moneybird**: de Mollie-webhook roept
  `flag_payment_pending_if_moneybird` aan om het `tr_` naar Moneybird te pushen, MAAR
  deze webhook komt nadat Moneybird al weet dat de factuur betaald is. Een tweede
  push terug naar Moneybird zou rondjes draaien en heeft niks toe te voegen -> NIET
  aanroepen.

### Wiring in de factuur-sync (toggle `auto_book_invoices`)

`sync_invoice` (`orders/services/accounting_sync.py`) roept `ensure_invoice_open` aan na een
succesvolle push, **alleen als** `config.provider == "moneybird"` EN `config.auto_book_invoices`.
Zowel reguliere facturen als creditnota's worden opengeboekt (een creditnota moet ook
afletterbaar zijn voor een bank-terugbetaling).

- **Toggle** `AccountingConfig.auto_book_invoices` (BooleanField, default `True`, migratie
  `0054_accountingconfig_auto_book_invoices`): de bakker bepaalt of MadeFlow facturen
  automatisch open boekt of dat hij dat zelf in Moneybird doet. Alleen Moneybird; bij
  Exact/SnelStart heeft het veld geen effect (provider-gate). De UI-toggle volgt in COMMIT_3.
- **Volgorde (dedup-veilig)**: de open-stap draait pas **na** `mark_synced(ext_id)`, zodat de
  external_id is opgeslagen voordat er iets kan mislukken. Anders zou een retry een tweede
  factuur in Moneybird aanmaken.
- **Fout-afhandeling**: faalt `ensure_invoice_open` (`AccountingSyncError`), dan valt de sync
  terug op het bestaande vangnet (`mark_sync_failed` + `AccountingSyncLog` failed). De factuur
  staat dan als concept in Moneybird maar in MadeFlow als "mislukt", zodat de bakker het ziet.
  Let op: de gewone retry pakt de open-stap niet opnieuw op (de idempotentie-guard returnt
  vroeg op de gevulde external_id); de bakker opent de factuur dan handmatig in Moneybird.

## Service: betaling-registratie

`orders/services/accounting_payment_sync.py` bevat de bouwsteen die een betaalde factuur
als betaald registreert in Moneybird. Fire-and-forget en idempotent, in de stijl van
`accounting_sync.sync_invoice`. Business logic leeft hier, niet in de view of het command.

- **Bitcoin eerst**: sinds bitcoin-factuur-betaling checkt `sync_invoice_payment` eerst op
  een betaalde bitcoin-Payment op de factuur (`_get_bitcoin_transaction_id` +
  `_get_bitcoin_financial_account_id`); die route boekt met het BTCPay-invoice-id als
  kenmerk en de ingestelde tegenrekening. Pas daarna het Mollie-pad hieronder.
- `_get_mollie_transaction_id(invoice) -> str`: haalt het Mollie `tr_...`. Geval B eerst
  (gekoppelde betaalde order via `invoice.orders` -> `order.payments` -> `mollie_payment_id`,
  met `prefetch_related` tegen N+1), anders geval A (rauwe Mollie-call
  `perform_http_call("GET", "payment-links/{plink_id}/payments")` met uitsluitend
  `invoice.tenant.mollie_api_key`). Return `""` als niets gevonden.
- `sync_invoice_payment(invoice) -> None`: gating + `push_payment` + status-update +
  `AccountingSyncLog`. Gating (alles moet kloppen, anders geen API-call):
  actieve koppeling, `provider == "moneybird"` (anders skipped), `is_paid`,
  `accounting_external_id` gevuld (anders blijft `pending` tot de factuur-sync dat veld
  zet), nog niet `synced`. Succes -> `mark_payment_synced`; `AccountingSyncError` ->
  `mark_payment_failed`. Een creditfactuur gaat naar `_push_credit_refund_payment`: een
  negatieve betaling met het `re_`-kenmerk van de Mollie-refund, zie
  `creditfactuur-terugstorten.md`.

**Fail-closed / tenant-isolatie**: geen `tr_...`, geen actieve koppeling of een nog niet
gesyncte factuur -> geen call. Geval A gebruikt nooit een globale of andere tenant-key.

**Aanname response-vorm geval A**: de payment-links-payments-call wordt nergens anders in
de codebase gebruikt; de helper parseert `_embedded.payments` defensief en valt terug op
`""`. De vorm wordt hard bevestigd in de COMMIT_4-E2E (samen met de payload-smoke).

## Wiring, command en retry

De twee betaald-triggers zetten alleen een vlag (besluit B: geen synchrone externe call):

- **Geval A** (`payments/views_invoice_webhook.py`): de webhook delegeert aan de gedeelde
  service `confirm_invoice_paid_from_mollie` (`orders/services/invoice_payment_confirm.py`),
  die op het echte `paidAt` betaald bepaalt, `is_paid`/`paid_at` zet en daarna
  `flag_payment_pending_if_moneybird(invoice)` aanroept. De webhook blijft "gewoon
  informatie", fail-open (altijd 200) en doet geen registratie-call. Querybudget vastgelegd
  in een test. Dezelfde service voedt het herstel-commando `reconcile_invoice_payments`
  (COMMIT_2) — één plek voor de betaald-logica.
- **Geval B** (`orders/services/order_status.py` `_auto_create_invoice`): na
  `send_invoice_email` dezelfde helper. `flag_payment_pending_if_moneybird` zet `pending`
  uitsluitend bij een actieve Moneybird-koppeling (anders blijft het `skipped`).

**Command** `orders/management/commands/sync_accounting_payments.py`: per actieve
Moneybird-tenant de `pending` facturen met gevuld `accounting_external_id` -> `sync_invoice_payment`.
Idempotent (status-gating). Werkt per run de melding bij. **Cron-cadans: elk kwartier**
(`*/15`), geregistreerd in `scripts/crontab` via een aparte deploy-commit (test voor deploy).

**Retry** (`orders/services/accounting_sync.py` `retry_failed_syncs`): naast het factuur-spoor
worden nu ook `accounting_payment_status="failed"` facturen opnieuw geprobeerd, zodat de
bestaande nachtelijke `retry_accounting_syncs` haperende betalingen oppakt. Na 5 pogingen
-> `failed_permanent` (geen verdere retry).

**Melding** (`alerts/services.py` `create_or_update_payment_alert`): een aparte melding
(`accounting_payment_failed`) telt `failed` + `failed_permanent`, zodat een definitief
mislukte betaling zichtbaar blijft voor de bakker. Bewust ruimer dan de factuur-sync-melding
(die telt alleen `failed`).

## Storno van een incasso (30 nov 2026)

`orders/services/moneybird_chargeback.py`. Mollie trekt een storno af van de volgende uitbetaling; op de bank staat geen aparte regel. Zonder tegenboeking bleef de betaling in Moneybird staan: de factuur "betaald" terwijl MadeFlow herinnert, en de Tussenrekening Mollie te hoog. Nu zet `reopen_invoice_after_chargeback` de factuur op te registreren, en de sync boekt een **negatieve betaling** met het kenmerk van de gestorneerde betaling op grootboek Tussenrekening Mollie (mapping 1300), zoals de terugbetaling van een creditfactuur (keuze eigenaar 30 nov 2026).

- De storno wordt vastgelegd als `InvoiceReceipt` (soort storno, pakket moneybird). Een tweede run boekt niets dubbel; een mislukte poging probeert dezelfde storno opnieuw.
- Stond er nog geen betaling in Moneybird, dan is er niets terug te draaien (status `skipped`).
- Wordt de factuur daarna opnieuw betaald, dan kiest MadeFlow een ander kenmerk dan het gestorneerde (nieuwe incasso, dan de betaallink). Is er geen ander, dan een melding: de bakker registreert zelf.
- Zonder storno is het pad ongewijzigd (`_get_mollie_transaction_id`).
- **Live getoetst 30 nov 2026** op de testadministratie "Developer administratie MadeFlow" (API-token alleen voor die administratie, payload gelijk aan `push_payment`): factuur 13,19 betaald met kenmerk `tr_...` geeft `paid`; daarna -13,19 met hetzelfde kenmerk op een tussenrekening geeft HTTP 201 en de factuur staat weer `open` met 13,19 te betalen, beide betalingen zichtbaar. Moneybird weigert een tweede betaling met hetzelfde kenmerk dus niet.

## Herstel-commando (`reconcile_invoice_payments`)

Voor de achterstand die de `status`-bug heeft achtergelaten (betaallink-facturen die bij
Mollie betaald zijn maar in MadeFlow nooit op betaald kwamen). Het commando
`orders/management/commands/reconcile_invoice_payments.py`:

- **Dry-run is de default**; schrijven vereist expliciet `--apply`. `--tenant <slug>` is
  optioneel (leeg = alle actieve Moneybird-tenants).
- **HELDER** (`is_paid=False` + betaallink): kandidaat om recht te zetten. Dry-run doet een
  read-only Mollie-`paidAt`-check en print per factuur (nummer, bedrag, `paidAt?`,
  `external_id?`, status); `--apply` zet recht via de gedeelde service
  `confirm_invoice_paid_from_mollie` (dezelfde one-way/fail-closed logica als de webhook,
  geen duplicatie). De push naar Moneybird blijft daarna via de bestaande cron
  (`sync_accounting_payments`).
- **TROEBEL** (`is_paid=True` + betaallink + betaling-registratie niet `synced`): wordt
  **alleen gemeld**, nooit automatisch geboekt - dit zijn mogelijk lokaal-gesloten facturen
  (bv. via de handmatige knop) die naast Moneybird gelegd moeten worden.
- Een **#3-waarschuwing** staat boven elke run (controleer Moneybird's eigen Mollie-koppeling
  en bestaande handmatige afletteringen vóór `--apply`, anders kan een dubbel betaling-record
  ontstaan). Het commando rapporteert het **totaal-aantal per categorie** (geen stille top-N).

Werkwijze: eerst dry-run draaien, de lijst per factuur naast Moneybird leggen, en pas dan
`--apply`.

**De dry-run is ook het nachtelijke vangnet (sinds 30-07-2026).** Hij draait dagelijks om
08:45, vlak vóór `send_invoice_reminders` (09:00), en zet bij een vondst de bakker-alert
`invoice_paid_at_mollie` (`AlertService.create_or_update_invoice_paid_at_mollie_alert`).
Zonder die melding zou de vondst alleen in `logs/cron.log` staan, en dat leest niemand: een
factuur die bij Mollie wél betaald is maar hier open staat, loopt dan gewoon door in de
herinneringsladder en levert een onterechte aanmaning op bij een klant die al betaald heeft.
Dat is volgens `docs/features/factuur-herinneringen.md` het duurste dat die feature kan doen.

Melden is bewust géén boeken: de alert verandert niets aan de factuur, het rechtzetten blijft
de handmatige `--apply`-stap na de dubbel-boek-check. De melding sluit vanzelf zodra er geen
factuur meer in dit gat valt. `--apply` zet zelf geen melding: dat pad lost het juist op.

## Hoe testen

- Model-laag (statusspoor Invoice): `python manage.py test orders.tests_accounting_payment --settings=bakery_backoffice.settings.test`
- Provider `push_payment` (Mollie-pad): `python manage.py test orders.tests_moneybird_payment.PushPaymentTests --settings=bakery_backoffice.settings.test`
- Provider `ensure_invoice_open` (open-boeken-stap): `python manage.py test orders.tests_moneybird_payment.EnsureInvoiceOpenTests --settings=bakery_backoffice.settings.test`
- Sync-dispatcher + toggle-wiring + provider-gate: `python manage.py test orders.tests_accounting_sync.SyncInvoiceTests --settings=bakery_backoffice.settings.test`
- Toggle-form + auto-book-endpoint + zichtbaarheid: `python manage.py test orders.tests_forms.AutoBookInvoicesFormTest orders.tests_accounting_settings.AccountingAutoBookInvoicesTests --settings=bakery_backoffice.settings.test`
- Webhook-registratie bij OAuth-koppelen: `python manage.py test orders.tests_moneybird_sync.RegisterMoneybirdPaidWebhookTests --settings=bakery_backoffice.settings.test`
- Inkomend paid-webhook + Celery-taak + tenant-isolatie: `python manage.py test orders.tests_moneybird_webhook --settings=bakery_backoffice.settings.test`
- Disconnect ruimt webhook_token: `python manage.py test orders.tests_accounting_settings.AccountingDisconnectTests --settings=bakery_backoffice.settings.test`
- Feature-server-sanity (status-matrix live): zie OPERATIONS.md sectie "Webhook: moneybird-invoice-paid (28 mei 2026)".
- Productie-E2E (open + paid-doorstroom): zie sectie "Open verificaties (E2E)".

## Open verificaties (E2E)

**Bevestigd 28 mei 2026 (feature-server)**: status-matrix van het inkomende webhook-endpoint
via Django-test-client tegen `https://{MADEFLOW_DOMAIN}/webhooks/moneybird/invoice-paid/`.
Empty body/invalid JSON/missing field → 400; onbekende `administration_id` → 200 + log
warning; verkeerde `action` → 200 + no-op. Token-mismatch (401) en happy path (200 +
factuur op betaald) konden niet bevestigd worden op feature omdat er geen Moneybird-koppeling
is (vereist feature-OAuth-infra die ontbreekt; zie OPERATIONS.md).

**Bevestigd op productie 28 mei 2026 (tenant `korenschoof`, v2.15.3)**:

1. ✅ Minimale payment-payload geaccepteerd door Moneybird (geen verplicht `financial_account_id`).
2. ✅ Geval-A betaallink-response-vorm (`_embedded.payments`) verwerkt.
3. ✅ Een betaalde factuur verschijnt als betaald in Moneybird (Gat A end-to-end): `sync_invoice(Invoice.objects.get(pk=3967))` -> Moneybird invoice `488380875289921227` op `state=open` + `reference=KRS-2026-0021` (idempotency-key).
4. ✅ Token-mismatch geeft 401 (impliciet bevestigd via succesvolle 200-flow met de juiste token).
5. ✅ Happy-path inkomend webhook → MadeFlow-factuur op betaald (Gat B end-to-end): handmatig betaald gemarkeerd in Moneybird-kasboek 28 mei ~15:54 lokaal -> `POST /webhooks/moneybird/invoice-paid/ HTTP 200` -> Invoice 3967 `is_paid=True` + `paid_at=2026-05-28 13:53:59 UTC`.

**Opruim na E2E** (factuur 3967 is een echt klantorder, niet een test): MadeFlow-velden teruggezet (`accounting_sync_status=failed`, sync-velden en is_paid leeg), `AccountingConfig.is_active=False` voor de Moneybird-test-admin koppeling, Moneybird-factuur handmatig verwijderd via Moneybird-UI. Klantorder ongewijzigd.

**Voorwaarde voor de E2E**: de v2.15.3-fix-keten op de provider-key-mapping (`parse_recipient_snapshot` helper). Zonder die fix faalde de eerste echte zakelijke-klant sync met Moneybird-422 firstname/lastname/company_name required. Zie `docs/features/boekhoudkoppeling-providers.md`.

**BEVESTIGD — Mollie-betaallink-callback (Gap C), 14 juni 2026 (v2.35.0)**: de `status->paidAt`-fix
is unit-gedekt (`orders/tests_services_invoice_payment_confirm.py` + gecorrigeerde webhook-tests)
én de **echte** callback is feature-server-ge-E2E'd: op `testbakker-feature` (Mollie test-key)
een test-betaallink betaald in de Mollie test-checkout -> Mollie POST'te zelf de webhook ->
factuur `is_paid=True` + `paid_at` = het echte Mollie-betaalmoment (geen `now()`-fallback).
`accounting_payment_status` bleef terecht `skipped` (geen Moneybird op de test-tenant). Op
productie (v2.35.0) via SSH bevestigd: versie draait, container healthy, status-bug weg.

**Korenschoof-achterstand rechtgezet (14 juni 2026)**: `reconcile_invoice_payments --tenant korenschoof` (dry-run)
vond 3 facturen die bij Mollie betaald waren maar in MadeFlow openstonden + 11 troebele. De 3 zijn vóór `--apply` in Moneybird
gecontroleerd (open, 0 betalingen = veilig), rechtgezet en via `sync_accounting_payments`
geboekt: in Moneybird op betaald met precies 1 betaling elk (geen duplicaat). De 11 troebele:
9 al afgeletterd in Moneybird, 2 (0013/0023) betaald via de oude bankrekening + afgeletterd in
de oude boekhouding (geen Mollie-betaling; tooling laat ze terecht met rust).

## Onboarding-randvoorwaarden (harde eisen voor de bakker)

De feature werkt alleen volledig als de bakker drie dingen heeft staan:

1. **Moneybird OAuth-koppeling aan in MadeFlow** (Instellingen > Facturatie >
   "Boekhoudkoppeling" → "Koppelen via OAuth"). Slaat tokens + administration_id +
   `webhook_token` op.
2. **Toggle "Facturen automatisch boeken in Moneybird" aan** (default aan na koppeling).
   Anders boekt MadeFlow facturen niet automatisch op "open" en blijft de factuur in
   Moneybird een concept dat niet afletterbaar is.
3. **Moneybirds eigen Mollie-koppeling aan** (in Moneybird zelf: Instellingen >
   Verzameluitbetaling > Mollie). Zonder deze koppeling kan Moneybird de betaling die
   MadeFlow registreert (met `tr_...` als referentie) niet matchen aan de Mollie-payout
   die via de bank binnenkomt. **Geen MadeFlow-feature; eis aan de bakker.**

Bij ontbrekend punt 3 werkt punt 1+2 wel (de factuur staat open in Moneybird en wordt
afletterbaar voor bank-transacties), maar de Mollie-afletter-flow loopt vast en de bakker
moet handmatig in Moneybird de Mollie-betaling aan de factuur koppelen. Punt 3 wordt
expliciet benoemd in de onboarding-flow.

## Wat niet doen (scope)

- Geen Exact Online of SnelStart payment-registratie (later/niet van toepassing).
- Geen Mollie payouts/settlements terugsplitsen (Moneybird's eigen Mollie-koppeling).
- Niet synchroon doorzetten in de webhook; een achtergrond-command doet het werk.
- Geen indicator op de factuur-lijstpagina in v1 (alleen detail).
- Geen DELETE van de Moneybird-webhook bij disconnect (lokale `webhook_token` wordt wel
  gewist; oude Moneybird-registratie blijft tot bakker 'm handmatig opruimt of de
  OAuth-koppeling intrekt).

## Tegenrekening (sinds hotfix-kas-grootboek, okt 2026)

Een Mollie-betaling op een factuur wordt geregistreerd op grootboek **Tussenrekening Mollie**
(`ledger_accounts_mapping["1300"]`, dezelfde rekening als de Mollie-dagomzet). Zonder rekening
zette Moneybird hem op "Te rubriceren ontvangen betalingen" en bleef hij daar staan, omdat de
Mollie-uitbetaling bij Korenschoof niet via Moneybirds eigen Mollie-koppeling loopt maar als restant op de
tussenrekening wordt geboekt (5 facturen, mei-sep 2026). Zonder 1300-mapping blijft de oude route
(geen rekening). Bitcoin boekt op het grootboek van de wallet (zie `bitcoin-betaalmethode.md`).
