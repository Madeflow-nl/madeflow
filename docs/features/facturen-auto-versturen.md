# Feature: Facturen automatisch versturen (robuust)

## Wat
Het automatische factuur-versturen is betrouwbaar en zichtbaar gemaakt voor de eerste ~10 tenants. Er zijn twee verstuur-paden:

- **Pad B — verzamelfactuur-cron** (`generate_invoices`, dagelijks 06:00): bundelt openstaande on-account-orders per klant tot één factuur. De order-selectie loopt via `Order.objects.billable(tenant, customer=...)` (single source, gedeeld met paneel + knop): bezorg-orders (`pickup_date=None`, via `delivery_date`) en oude orders tellen mee, er is geen `period_start`-venster meer. De factuurmail gaat niet meer synchroon de deur uit maar via de mail-queue (`enqueue_invoice_email` -> mail_type `invoice_send`), zie `email-queue.md`. Kill-switch `INVOICE_SELECTION_LEGACY` (default uit) valt terug op de oude venster-selectie.
- **Pad A — directe per-order factuur** (`_auto_create_invoice`, bij `pending -> processing`): factuur per order, verstuurd zodra er een betaalde Payment is.

Eén bron van waarheid voor "mag deze factuur automatisch verstuurd worden": `should_auto_send(invoice, account, tenant) -> SendDecision` met reden-enum `OK / TENANT_OFF / CUSTOMER_OFF / NO_EMAIL`. Fail-closed: zonder e-mailadres of vlag nooit `OK`.

- **Pad B** gebruikt de hele beslissing: tenant-vlag (`tenant.auto_send_invoices`) **én** per-klant-vlag (`account.auto_send_invoice`) **én** een e-mailadres.
- **Pad A** gebruikt alléén de e-mail-eis (`has_billing_email`) — géén per-klant toggle-gate (bewuste keuze: directe facturen blijven los versturen).

Robuustheid die hieraan vastzit:
- **Backfill-migratie** (`accounts/migrations/0014`): bestaande actieve on-account-klanten van tenants met auto-versturen aan kregen `auto_send_invoice=True`, zodat het aansluiten van de per-klant-vlag niets stilzet.
- **Uitkomst gerespecteerd**: de cron telt alleen een factuur als `sent` (= ingepland in de mail-queue) als `enqueue_invoice_email` echt `True` gaf; een gewenste-maar-mislukte/onmogelijke verzending (of een persist-fout) telt als `not_sent` met reden (geen stille mislukking meer). De async bezorging wordt door de queue/dead-letter bewaakt; `sent_at` + accounting-sync lopen via de gedeelde `_finalize_sent_invoice` (één bron met het web-pad).
- **Eén melding per run**: bij `not_sent > 0` één backoffice-alert (`alert_type="invoice_not_sent"`) met aantal + redenen, niet één per factuur.
- **"Niet verstuurd"-tab** in het facturenoverzicht (`sent_at__isnull` + niet-credit) met reden-kolom en de bestaande verstuur-knop, zodat blijven-liggen-facturen direct te herstellen zijn.
- **Klantkaart-signalen**: "Nog niet ingepland" (periodiek zonder datum) en "Wordt niet automatisch verstuurd: geen e-mailadres".
- **Timeouts**: expliciete bounded timeout op de Mollie-betaallink (`MOLLIE_PAYMENT_TIMEOUT`); de e-mailverzending is bounded via anymail `REQUESTS_TIMEOUT` (30s default). Fail-soft ongewijzigd.

Flow + knelpunten visueel: `docs/mockups/facturen_automatisch_versturen_flow_2026-06-15.html`.

## Run die halverwege stopt (bewaking, 21 dec 2026)

Op 21 dec 2026 schoot de kernel de run om 06:00 UTC af: de cron-container (1,5 GB) liep vol met
~12 taken op het hele uur. Er kwam geen traceback, er stond geen eindregel en niemand kreeg een melding. Sindsdien:

- **De run start om 06:05 UTC**, buiten de uurpiek.
- **`run_cron_command.sh`**: elke rc ≠ 0 geeft de logregel `CRON_AFGEBROKEN: <taak> rc=<rc>, <reden>` en start
  `meld_cron_afgebroken`. Dat doet Sentry en de platformmail; bij `generate_invoices` doet hij ook de toets hieronder.
  Kwartier- en uurtaken krijgen `oom_score_adj` 500: bij geheugennood kiest de kernel die eerst, en niet de geld-taken.
- **Hooguit `CRON_MAX_TEGELIJK` taken tegelijk** (standaard 4): `run_cron_command.sh` wacht met jitter op een vrij
  flock-slot, tot `CRON_SLOT_WACHTTIJD` (600 s). Geldtaken hebben een extra eigen slot. Geen slot = `CRON_GEEN_SLOT`
  en `meld_cron_afgebroken --rc 75`, nooit stil. Wachten langer dan een minuut geeft `CRON_GEWACHT`.
- **Elke herhaaltaak op een eigen minuut** (kop van `scripts/crontab`): op :00 startten er 13 tegelijk; nu per minuut
  hooguit drie, en `tests/test_cron_stapeling.py` laat dat zo.
- **`controleer_factuurrun` om 06:35**: `orders/services/factuurrun_bewaking.py`. Een afgemaakte run schuift
  `next_invoice_date` van elke klant die aan de beurt was op, ook als die klant geen orders had. Staat er nog een actieve klant op
  vandaag of eerder, of bestaat er een factuur uit het run-uur zonder pdf en zonder `sent_at`, dan volgt een melding
  `invoice_run_incomplete` in de backoffice (één per tenant per dag), plus Sentry en de platformmail.
- **De kwartiercontrole (ntfy)** meldt elke stijging van `oom_kill` in de cron-container.
- **Eén betaallink**: `create_invoice_payment_link` leest de link eerst opnieuw uit de database. `_plan_betaallink` maakt
  hem na de commit op een vers object; het oude object in de run maakte vroeger een tweede Mollie-link.

## Volgende factuurdatum kiezen (volg-mijn-datum)
De bakker kan per klant de eerste/volgende factuurdatum zelf kiezen i.p.v. "X dagen vanaf nu". Daarna telt het ritme **per interval door vanaf die datum** (volg-mijn-datum), niet terug naar de tenant-factuurdag:

- **Reken-motor** `advance_invoice_date(frequency, from_date)`: één interval vooruit vanaf de gegeven datum (weekly +1 week, biweekly +2 weken, monthly = zelfde dag volgende maand met dag-clamp). Géén tenant-factuurdag-anker.
- **Cron** schuift `next_invoice_date` door via `_advance_next_invoice_date`: telt per interval door **tot de eerstvolgende datum in de toekomst** (downtime-inhaal; orders van de hele gemiste periode op één factuur via `last_invoiced_at`). Bootstrap (geen datum gezet) valt terug op `calculate_next_invoice_date` (tenant-factuurdag).
- **Instelbaar** via de bestaande per-klant-buitendeur (`save_account_setting` + `OVERRIDABLE_FIELDS["next_invoice_date"]`); `_validate_invoice_start_date` weigert een datum in het verleden. Een frequentie-wissel respecteert een bewust gekozen **toekomstige** datum (herrekent alleen bij geen/verleden datum).
- **UI**: de datum zit in de 3-standen facturatie-modal (zie hieronder); de chip op de klantkaart toont de gekozen datum of "nog niet ingepland". De losse "Volgende factuurdatum"- en "Nog niet ingepland"-regels zijn vervallen.

## Per-klant facturatie-stand (3 standen: chip + modal)
De per-klant facturatie-keuze is geconsolideerd tot één "Facturatie"-rij op de klantkaart (een **chip**) plus één **3-standen-modal** ("Aanpassen"). De drie standen mappen gedrag-behoudend op de bestaande velden (geen migratie):

| Stand | `invoice_frequency` | `auto_send_invoice` |
|---|---|---|
| Handmatig | `manual` | False |
| Concept klaarzetten | weekly/biweekly/monthly | False |
| Automatisch versturen | weekly/biweekly/monthly | True |

- **Chip** (`build_facturatie_chip`): tint per stand (neutral/concept/auto). Stand "Automatisch" degradeert naar de **concept**-tint zolang `tenant.auto_send_invoices` uit staat - de chip belooft nooit auto-mail die (door de tenant-vlag) niet gebeurt.
- **Modal** (`_facturatie_mode_modal.html`): radio-keuzekaarten met live uitleg; Frequentie + Volgende factuurdatum (verplicht) verschijnen alleen bij Concept/Automatisch. Stand "Automatisch" is grijs als op-rekening of e-mail ontbreekt.
- **Bakkerij-brede melding**: kiest de bakker stand "Automatisch" terwijl `tenant.auto_send_invoices` uit staat, dan toont de modal een melding ("staat bakkerij-breed uit, blijft concept") met een link naar Instellingen -> Facturatie (waar de bakkerij-brede toggle leeft). De per-klant-modal zet die globale vlag bewust niet zelf.
- **Buitendeur + service**: `FacturatieModeForm` -> `update_facturatie_mode`-view -> `save_facturatie_mode` (combi-opslag in één `account.save()`, model-neveneffect-correct). De op-rekening/e-mail-invariant heeft **één bron**: `auto_send_blocker` (`accounts/services/facturatie_mode.py`), gedeeld door de combi-service, de per-veld-guard (`_check_business_rules`) en de UI-greyout.
- **Stand-logica**: `accounts/services/facturatie_mode.py` (`derive_mode`, `mode_to_fields`, `validate_facturatie_state`, `auto_send_blocker`, `build_facturatie_chip`).

## Waar
- Beslis-service: `orders/services/invoice_autosend.py` (`SendDecision`, `should_auto_send`, `has_billing_email`)
- Pad B (cron): `orders/management/commands/generate_invoices.py` (`_apply_send_decision`, `_alert_not_sent`)
- Pad A (directe factuur): `orders/services/order_status.py::_auto_create_invoice`
- Verstuur-stap + timeouts: `orders/services/invoice_email.py` (`send_invoice_email`, `create_invoice_payment_link`, `MOLLIE_PAYMENT_TIMEOUT`)
- Samenvattingsmail aan de bakker: `invoice_email.py::send_invoice_generation_summary`; de knop "Bekijk alle facturen" gaat naar de eigen backoffice (`tenant.get_backoffice_url()`), niet naar de globale `SITE_URL`
- "Niet verstuurd"-tab: `orders/views/invoice_list_api.py` + `orders/forms.py::InvoiceTabForm` + `templates/orders/invoice_list.html` + `static/js/invoices-list.js`
- Klantkaart-signalen: `customers/services/customer_detail.py::_build_facturatie_signals` + `templates/customers/_partials/_facturatie.html`
- Backfill: `accounts/migrations/0014_backfill_auto_send_invoice.py`
- Volg-mijn-datum: `orders/services/invoice_schedule.py::advance_invoice_date` + `generate_invoices.py::_advance_next_invoice_date`; instelbaar veld `OVERRIDABLE_FIELDS["next_invoice_date"]` + `_validate_invoice_start_date` (`accounts/services/overridable.py`); frequentie-wissel-respect in `accounts/models.py::CustomerAccount.save`; datumkiezer in de 3-standen-modal `templates/customers/_partials/_facturatie_mode_modal.html`
- Facturatie-stand (3 standen): `accounts/services/facturatie_mode.py` + `accounts/services/account_settings.py::save_facturatie_mode` + `accounts/forms.py::FacturatieModeForm` + `customers/views/account.py::update_facturatie_mode` + `templates/customers/_partials/_facturatie.html` (chip) + `_facturatie_mode_modal.html` (modal)

## Hoe testen
```bash
python manage.py test \
  orders.tests_generate_invoices orders.tests_invoice_email_service \
  orders.tests_invoice_service orders.tests_invoice_send orders.tests_auto_invoice \
  core.tests_settings_facturatie accounts.tests_backfill_auto_send_invoice \
  orders.tests_services_invoice_autosend orders.tests_invoice_list_api \
  customers.tests_facturatie \
  orders.tests_invoice_schedule orders.tests_services_invoice_schedule \
  accounts.tests_overridable
```

## Wat niet doen
- **Geen async/queue-herarchitectuur** van de cron — bewust pas bij >10 tenants (vault-reminder `facturen-cron-opschalen-async-bij-meer-dan-10-tenants`).
- **Pad A niet door de per-klant toggle laten beslissen** — bewust alleen de e-mail-eis.
- De per-klant cron-eis nooit mergen zonder de backfill-migratie (zet anders bestaande auto-verzending stil).
- De "Niet verstuurd"-tab toont de reden "geen e-mailadres" / "nog niet verstuurd"; een echte "mail mislukt"-reden is niet per-factuur opgeslagen (vereist een nieuw veld).
- **Volg-mijn-datum** zet alleen de schedule-pointer; de order-bundeling loopt via `last_invoiced_at`. Let op: de eerste factuur van een nieuwe klant zonder `last_invoiced_at` dekt alleen het laatste interval (bestaand gedrag van `get_invoice_period_start`, los van deze feature).
