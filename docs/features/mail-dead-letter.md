# Mail dead-letter (pre-send)

**Wat.** Een plek waar een uitgaande mail die **nooit verstuurd is** (een mislukking
vóór Mailgun: render-fout, terminale retry, Redis-uitval) zichtbaar landt:
`FailedOutboundEmail` + de capture-service `record_failed_email()`. De Celery-mail-task
bedraadt dit via een **terminale-fout-vangnet** (`on_failure`): elke mail die definitief
faalt landt in de dead-letter + een stil alarm. Na COMMIT_2 kan geen queue-mail meer
geruisloos verdwijnen. **C7** bracht vervolgens alle klantmails (orderbevestiging,
on-account, order-status, bon, consumer-welkom) op de queue, dus die vallen nu allemaal
onder deze garantie; zie `features/email-queue.md` voor de volledige type-lijst en wat
bewust direct bleef (factuur/PDF + wachtwoord-mails).

**Waarom.** `EmailDeliveryLog` (`notifications/models.py`) logt alleen Mailgun-**webhook**-
events (post-send, met verplicht uniek `mailgun_event_id`). Een mail die de provider nooit
bereikt, bestond tot nu toe alleen als Sentry-fout (zie Sentry **MADEFLOW-6J**, ochtendbatch
>~21 mails/bakkerij dropte de stille tail). De dead-letter maakt zo'n drop een blijvende,
tenant-gescoopte rij i.p.v. een vluchtige foutmelding.

## Waar de code leeft

- Model: `notifications/models.py` → `FailedOutboundEmail` (tenant-FK, `TenantQuerySet`-manager,
  uniek `idempotency_key`, index op `(tenant, resolved_at)`).
- Migratie: `notifications/migrations/0003_failedoutboundemail.py` (additief, nieuwe tabel).
- Capture-service: `notifications/email_queue/dead_letter.py` → `record_failed_email(...)`.
  Bewust **niet** in `notifications/services.py` (legacy, >500 regels).
- Vangnet: `notifications/email_queue/tasks.py` → `_MailQueueTask.on_failure` (de task-base
  die Celery exact één keer aanroept op een terminale fout, niet op een `Retry`).
- Alarm: `alerts/services.py` → `AlertService.create_or_update_mail_dead_letter_alert(tenant,
  count=...)` (stil alarm, dedup-patroon; `Alert.link` wordt in COMMIT_5 de dead-letter-tab-URL).

## Hoe testen

`python manage.py test notifications.tests.test_dead_letter notifications.tests.test_dead_letter_vangnet --keepdb -v0`

## Invarianten (geteste garanties)

| Garantie | Test |
|---|---|
| Een gefaalde mail levert precies één tenant-gescoopte rij | `test_capture_maakt_tenant_gescoopte_rij` |
| `for_tenant(A)` toont nooit een dead-letter van tenant B | `test_for_tenant_scheidt_tenants` |
| Tweede capture met dezelfde `idempotency_key` maakt geen tweede rij | `test_dubbele_capture_zelfde_idempotency_key_geen_tweede_rij` |
| Ontbrekende `tenant_id`/`idempotency_key` → expliciete fout, geen halve rij | `test_ontbrekende_tenant_faalt_zonder_rij` |
| `resolved_at` markeert een opgeloste rij (geen verwijdering) | `test_resolved_at_markeert_opgelost` |
| Terminale fout (ConnectionError/render/MaxRetries/MailgunPermanent) → dead-letter + alarm | `test_*_belandt_in_dead_letter` |
| Zelfde mail faalt 2× → 1 rij + 1 alarm (idempotent + dedup) | `test_zelfde_mail_faalt_tweemaal_geeft_een_rij_en_een_alarm` |
| Succesvolle mail → geen dead-letter, geen alarm | `test_succesvolle_mail_geen_dead_letter_geen_alarm` |
| Opnieuw-versturen re-enqueuet, wist de stale sleutel, zet `resolved_at` | `test_resend_reenqueuet_wist_sleutel_en_zet_resolved` |
| Resend weigert bij al-opgelost / geannuleerde order / afgemelde ontvanger | `test_al_opgeloste_rij_weigert...`, `test_resend_block_reason_*` |
| Tenant A kan dead-letter van tenant B niet resenden (404) | `test_endpoint_andere_tenant_404` |
| Overzicht toont alleen eigen, onopgeloste dead-letters | `test_lijst_toont_alleen_eigen_onopgeloste` |
| Overzicht schaalt niet in queries met aantal rijen (batch-fetch) | `test_geen_n_plus_1_bij_meer_rijen` |
| Bel-alarm linkt naar het overzicht | `test_bel_alarm_link_wijst_naar_lijst` |

## Wat NIET doen

- `EmailDeliveryLog` niet uitbreiden of hergebruiken (post-send, verplicht `mailgun_event_id`).
- Geen gevoelige content in `failure_reason` (geen klant-PII, geen secrets) — het is een
  diagnose-tekst (`{ExcType}: {msg}`), geen mail-inhoud. Geen `EncryptedCharField`: `recipient`
  is een e-mailadres, geen secret.
- Het vangnet niet exception-specifiek maken: het vraagt nooit *welke* fout het was, alleen
  *dat* de mail niet uitging. De rate-limit-cap blijft (die gaat pas weg in COMMIT_4).

## Read-side

- **Order-Communicatie-tab** (COMMIT_5a): `orders/views/order_detail.py` laadt de onopgeloste
  dead-letters van de order (`context_ids__order_id`, tenant-gescoped) → "Niet verzonden"-rijen
  in `templates/orders/detail/_tab_communicatie.html` met een opnieuw-knop.
- **Resend** (COMMIT_5a): `notifications/services/dead_letter_resend.py` `resend_dead_letter`
  (re-enqueue via `enqueue`, NIET `resend.py` - dat is post-send). Idempotency-safe via
  `clear_idempotency_claim` (wist de stale `pending:`-sleutel) + `resolved_at`. Buitendeur =
  `ResendDeadLetterSerializer` (`notifications/dead_letter_api.py`), DRF-view
  `POST /notifications/dead-letter/<id>/resend/`, JS in `static/js/mail-actions.js`.
- **Cross-klant overzicht** (COMMIT_5b): `notifications/views.py` `dead_letter_list_view`
  (`GET /notifications/niet-verzonden/`, tenant-gescoped, gepagineerd, order/klant via één
  batch-query → geen N+1). Bereikbaar via het **bel-alarm**: `create_or_update_mail_dead_letter_alert`
  zet de `link` naar deze lijst. Template `templates/notifications/niet_verzonden_mail.html` +
  page-CSS `static/css/backoffice/dead-letter-list.css` (`.dlm-*`). Resend hergebruikt 5a.
- **Digest + support-snapshot** (COMMIT_6, volgt): dead-letter-telling + drempel-alarm.
