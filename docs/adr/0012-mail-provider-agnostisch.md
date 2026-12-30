# ADR-0012: Provider-agnostische mail-laag (Mailgun → Postmark)

- **Status**: Geaccepteerd
- **Datum**: 2026-06-25
- **Context**: Terugkerende SpamCop-RBL-listings op Mailgun's gedeelde IP blokkeren de bezorging naar home.nl (3e keer); incident `product/e-mail/incident-rbl-bounce-klant-reminders-gemist-2026-06-22.md` (vault), plan `docs/plans/PLAN_POSTMARK_MIGRATIE.md`, feature-doc `docs/features/mail-provider-migratie.md`.

## Context

MadeFlow's transactionele e-mail liep volledig over Mailgun's gedeelde verzend-IP. Die
IP-reputatie ligt buiten onze controle: een andere afzender op dezelfde pool kreeg een
SpamCop-RBL-listing, waardoor home.nl onze klant-reminders blokkeerde — voor de derde
keer. De bestaande auto-retry ([[project_autoretry_rbl_bounces]]) draait wel, maar lost
een blijvende listing niet op: de retry rijdt over diezelfde geblokkeerde IP.

De ontvangkant was bovendien hard aan Mailgun gekoppeld: `notifications/views.py`
parste rauwe Mailgun-JSON en verifieerde de HMAC-signature met de hand
(`webhook_service.verify_mailgun_signature`). Een providerwissel zou die hele keten
moeten herbouwen.

Volume is ~40 mails/dag. Dat is te laag voor een eigen dedicated IP (een koude IP
levert juist slechter af dan een goed bewaakte gedeelde transactionele pool). De
oplossing is dus een andere provider met een strak bewaakte transactionele pool —
Postmark — én de mail-laag zó provider-onafhankelijk maken dat een volgende wissel
triviaal wordt.

## Beslissing

### Regel 1: Postmark als transactionele provider, Mailgun blijft tijdens de cutover

Transactionele mail verhuist naar Postmark (`anymail.backends.postmark`). Mailgun-config
blijft intact tot na een bewezen cutover (dual-provider met fallback). Pas daarna bouwen
we Mailgun af en droppen we de oude velden (aparte migratie).

### Regel 2: Provider-agnostische ontvangkant via Anymail's tracking-signaal

De webhook is Anymail's `PostmarkTrackingWebhookView`; een `@receiver(tracking)`-listener
(`notifications/webhook_tracking.py`) mapt het genormaliseerde event naar
`record_delivery_event` (`notifications/delivery_events.py`) — de gedeelde log+alert/retry-
kern die óók de Mailgun-functie-view voedt. We parsen geen rauwe ESP-JSON en schrijven
geen eigen signature-verificatie meer.

### Regel 3: Globale `EMAIL_PROVIDER`-default + per-tenant override

Een resolver (`notifications/services/provider.py::active_provider`) kiest per send de
backend = `tenant.email_provider` (override) of de globale `EMAIL_PROVIDER`-default. Leeg
override = volg de default. Normaal draait het systeem systeembreed op één provider; één
tenant kan los overgezet worden (canary: Korenschoof eerst). Terugrollen = één
env/override-waarde.

### Regel 4: Additieve velden, geen rename

Tijdens dual-provider blijft het Mailgun-pad `mailgun_event_id`/`mailgun_domain`/
`mailgun_message_id` schrijven. We voegen toe: `EmailDeliveryLog.provider_event_id`,
`Tenant.sender_domain`/`email_provider`, `OutboundMessage.provider_message_id`.
`EmailDeliveryLog.mailgun_event_id` ging van kolom-`unique` naar een partial-
`UniqueConstraint` (+blank) zodat het Postmark-pad het leeg laat en op
`provider_event_id` dedupt. Droppen pas na bewezen cutover (aparte migratie).

### Regel 5: Fail-closed webhook in een eigen subclass

Anymail's basisklasse is **fail-OPEN** bij een lege `WEBHOOK_SECRET` (alleen een
`AnymailInsecureWebhookWarning`, geen weigering — geverifieerd `anymail/webhooks/base.py`).
`FailClosedPostmarkTrackingWebhookView` weigert daarom zelf (HTTP 400 via
`AnymailWebhookValidationFailure`/`SuspiciousOperation`) zodra de secret leeg is.

### Regel 6: Transactional stream + structured-first bounce-classificatie

Alle huidige mailtypes (bevestiging/ready-for-pickup/reminder/factuur) gaan op Postmark's
**transactional** stream (`outbound`); broadcast is een los traject. `classify_bounce`
classificeert structured-first op Postmark's `Type` (HardBounce/Blocked/SoftBounce/...),
met de Mailgun keyword/severity-fallback eronder — fail-closed (onbekend → ONBEKEND,
nooit ten onrechte de klant flaggen).

## Alternatieven overwogen

1. **Dedicated IP bij Mailgun**. Eigen verzend-IP zou de gedeelde-pool-reputatie
   omzeilen. Afgewezen omdat het volume (~40/dag) te laag is om een dedicated IP warm te
   houden; een koude IP levert slechter af dan een bewaakte transactionele pool.
2. **Bij Mailgun blijven, alleen de auto-retry uitbreiden**. Afgewezen omdat de retry over
   dezelfde geblokkeerde shared IP rijdt en een blijvende RBL-listing dus niet oplost.
3. **Eigen Postmark-JSON-parsing + eigen Basic-Auth-check schrijven**. Afgewezen omdat
   Anymail het tracking-signaal al normaliseert over alle ESP's (`amazon_ses`/`sendgrid`/
   `resend`/...); eigen parsing betekent meer securitycode onderhouden en de
   "blijven-wisselen"-belofte opgeven.
4. **Velden hernoemen i.p.v. additief toevoegen**. Afgewezen omdat dual-provider dan
   breekt en terugrollen een migratie i.p.v. een env-waarde wordt.

## Gevolgen

**Positief**
- Bezorging naar home.nl c.s. herstelt via een bewaakte transactionele pool.
- Eén ontvangkant-kern voor beide providers; een volgende providerwissel is een
  backend-keuze + een Anymail-webhook-route, geen herbouw.
- Per-tenant canary maakt een veilige, omkeerbare cutover mogelijk.

**Negatief / risico**
- Per-tenant verzenddomein moet apart bij Postmark geverifieerd (DKIM + Return-Path
  CNAME); een onverifieerd custom domein faalt stil → fail-closed log, geen scherm.
- `mg.madeflow.nl` staat op DMARC `p=quarantine`; na Postmark-DKIM moet de alignment
  opnieuw geverifieerd worden, anders breekt eerdere hardening.
- Tijdelijke dual-state: twee id-velden + twee routes naast elkaar tot de cutover bewezen
  is.

**Mitigaties**
- Een intern cutover-runbook (niet in de open-source-uitgave) met canary + expliciete
  DMARC-herverificatie + rollback (override/env terug).
- Additieve velden + fail-closed defaults: een fout valt dicht, niet open.

**Open**
- Self-service domein-onboarding-UI (besluit Q3) — los vervolgtraject; hier alleen de
  provider-API-eis (domein-add + DKIM + verificatiestatus via API) geborgd.
- Broadcast/nieuwsbrief-stream — los toekomstig traject (eigen opt-in + afmeldlink).
- Mailgun-afbouw + oude velden droppen — aparte migratie ná bewezen cutover.

## Bronnen

- `docs/plans/PLAN_POSTMARK_MIGRATIE.md` - bron-plan (gevalideerd via /checkplan)
- `docs/features/mail-provider-migratie.md` - feature-anker (besluiten Q1–Q3)
- een intern runbook (niet in de open-source-uitgave) - operationele cutover (rood)
- `notifications/services/provider.py`, `notifications/mail_routing.py`,
  `notifications/delivery_events.py`, `notifications/webhook_tracking.py`,
  `notifications/bounce_classification.py`, `notifications/provider_suppression.py`,
  `platform_mail/services.py` - implementatie
- `anymail/webhooks/base.py` - fail-open-bevinding (Regel 5)
- ADR-0008 (tenant-scoping), ADR-0011 (SOPS+age secrets — token-opslag bij cutover)
