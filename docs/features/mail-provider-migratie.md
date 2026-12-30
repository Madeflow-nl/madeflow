# Mail-provider-migratie (Mailgun → Postmark, provider-agnostisch)

> Anker-doc voor de migratie. Legt de besluiten vast zodat de implementatie-commits
> (C2–C13, zie `docs/commitplan/postmark_migratie/`) een vast referentiepunt hebben.
> Bron-plan: `docs/plans/PLAN_POSTMARK_MIGRATIE.md` (gevalideerd via /checkplan 2026-06-24).

## Wat

Transactionele e-mail verhuist van **Mailgun** (gedeelde-IP-reputatie buiten onze
controle) naar **Postmark** (strak bewaakte transactionele pools). Tegelijk wordt de
webhook/event-verwerking **provider-onafhankelijk** gemaakt via Anymail's
genormaliseerde tracking-signaal, zodat een toekomstige providerwissel triviaal wordt.

Geen functioneel verlies: bounce-classificatie, auto-retry, klant-flagging,
spam-complaint-afhandeling, suppression-beheer en de per-tenant verzenddomeinen blijven
werken. Voor de gebruiker verandert er niets zichtbaars — succes = mails komen weer aan
bij home.nl.

## Waarom

Terugkerende **SpamCop-RBL-listings op Mailgun's gedeelde IP** blokkeren de bezorging
naar home.nl (3e keer). Incident:
`product/e-mail/incident-rbl-bounce-klant-reminders-gemist-2026-06-22.md` (vault).
De bestaande auto-retry ([[project_autoretry_rbl_bounces]]) draait live maar kan een
blijvende RBL-listing niet oplossen: de retry rijdt via dezelfde geblokkeerde shared IP.

**Dedicated IP is bewust afgewezen**: volume is te laag (~40 mails/dag), een koude
dedicated IP levert slechter af dan een goed bewaakte gedeelde transactional pool.
Postmark scheidt transactional en broadcast streng en bewaakt de pool-reputatie actief.

## Architectuur-besluiten

### Provider-agnostische laag (Anymail)

Anymail 14.0 (al geïnstalleerd) abstraheert zowel de verzendbackend
(`anymail.backends.postmark.EmailBackend`) als een **genormaliseerd
tracking-webhook-signaal** (`anymail.signals.tracking`) dat ESP-events normaliseert naar
`event_type` (delivered/bounced/rejected/complained/…) + `reject_reason` + `esp_event`.
Dezelfde abstractie bestaat voor `amazon_ses`/`sendgrid`/`resend` — de
"blijven-wisselen"-belofte is hard. De huidige code gebruikt dit niet: ze parst rauwe
Mailgun-JSON en verifieert HMAC met de hand.

### Verzendpaden (C5)

`notifications/services/__init__.py::send_email` (sync) + de `email_queue`-task (async)
zijn het hoofd-chokepoint; `accounts/services/__init__.py` routeert hierdoorheen (geen
eigen send). **Correctie op de oorspronkelijke recon** (ontdekt bij C5): er is een tweede
direct-send-familie in `orders/services/invoice_email.py` (factuur / creditnota /
betalingsherinnering / facturatie-samenvatting) die zelf een `EmailMultiAlternatives`
bouwt en `.send()` doet — langs het chokepoint heen. C5 maakt **alle** paden
provider-agnostisch via dezelfde twee helpers:

- `notifications/services/provider.py`: `active_provider(tenant)` (override > globale
  default) + `connection_for(tenant)` → kiest de Anymail-connection per tenant; **respecteert
  console/locmem in dev/test** (geen provider forceren) en is **fail-closed** bij een
  onbekende provider.
- `notifications/mail_routing.py`: `apply_routing(msg, tenant)` — Mailgun-tak zet
  `esp_extra={"sender_domain": …}` (compat), Postmark routeert via het From-domein
  (`Tenant.sender_domain`, fallback `mailgun_domain`).

Tracking gaat overal via `msg.metadata` + `msg.tags` (portabel) i.p.v. de
`X-Mailgun-Variables`-header; bij Mailgun komt de metadata terug als `user-variables`,
dus de bestaande webhook blijft werken tot C7 hem vervangt.

### Dual-provider: globale default + per-tenant override (besluit Q1)

Een resolver bepaalt per send de actieve backend = `tenant.email_provider` (override) of
de globale `EMAIL_PROVIDER`-default. Leeg override = volg de globale default. Normaal
draait het systeem systeembreed op één provider; indien nodig zet je **één tenant los**
over (canary: Korenschoof eerst). `send_email` kiest de juiste Anymail-connection
(`get_connection(backend=...)`) zodat één tenant los kan zonder de rest te raken.
Terugrollen = één env/override-waarde.

### Additieve velden, geen rename

Tijdens dual-provider blijft het Mailgun-pad `mailgun_event_id`/`mailgun_domain`
schrijven. We **voegen toe**: `EmailDeliveryLog.provider_event_id`, `Tenant.sender_domain`,
`Tenant.email_provider`. Het nieuwe pad gebruikt die; de oude velden droppen we pas in een
**aparte migratie ná bewezen cutover**. Geen bestaande migratie wijzigen.

### Transactional stream (besluit Q2)

Alle huidige mailtypes (bevestiging / ready-for-pickup / `order_reminder` /
`baking_reminder` / factuur) gaan op Postmark's **transactional** stream: per-order/klant
getriggerd, geen bulk. Broadcast (nieuwsbrief) is een los toekomstig traject, niet hier.

### Provider-agnostische tracking-webhook, fail-closed (C7)

De webhook is Anymail's `PostmarkTrackingWebhookView`; een `@receiver(tracking)`-listener
(`notifications/webhook_tracking.py`) mapt het genormaliseerde signaal naar
`record_delivery_event` — dezelfde log+alert/retry-kern als de Mailgun-route
(`notifications/delivery_events.py`, C7a). Dedup op `provider_event_id` (Postmark's
event-`ID`, fallback `RecordType:MessageID:recipient`). Tenant via `metadata.tenant_id`;
zonder herleidbare tenant slaan we niets op (geen cross-tenant lek).

**Event-bucket** (C7, géén categorie-mapping — dat is C8): `delivered`→DELIVERED,
`complained`→COMPLAINED, `deferred`→TEMPORARY_FAIL, `bounced`→PERMANENT_FAIL behalve ruwe
Postmark `Type=SoftBounce`→TEMPORARY_FAIL, `rejected`/`failed`→PERMANENT_FAIL, rest
(open/click/…) niet opgeslagen. De ruwe `esp_event` (Type/TypeCode/Description) wordt
opgeslagen zodat C8 fijnmazig kan classificeren.

Auth = **Basic-Auth via `ANYMAIL["WEBHOOK_SECRET"]`, fail-closed**. ⚠️ Anymail's
basisklasse is fail-OPEN bij een lege secret (alleen een warning, geen weigering); daarom
weigert onze `FailClosedPostmarkTrackingWebhookView` zelf (HTTP **400** via
`AnymailWebhookValidationFailure`/`SuspiciousOperation`) als de secret leeg is. De oude
`MAILGUN_WEBHOOK_SIGNING_KEY`-HMAC blijft alleen op de Mailgun-functie-view; die route
draait tijdens dual-provider parallel. Geen Form/Serializer (geen user-facing input).

**Model (C7a)**: `EmailDeliveryLog.mailgun_event_id` ging van kolom-`unique` naar een
partial-`UniqueConstraint` + blank, zodat het Postmark-pad het leeg laat en op
`provider_event_id` dedupt (symmetrisch met C4). Additieve migratie, geen rename.

### Postmark-specifieke verschillen t.o.v. Mailgun

| Aspect | Mailgun | Postmark |
|---|---|---|
| Tracking-metadata | `X-Mailgun-Variables` (header) | `Metadata` — Anymail: `msg.metadata = {...}` werkt voor beide |
| Per-tenant domein | `esp_extra={"sender_domain": …}` | From-adres bepaalt het (geverifieerd) domein; `esp_extra` vervalt |
| Bounce-data | vrije-tekst `message` + code (keyword-match) | gestructureerd `Type`/`TypeCode` (HardBounce/SoftBounce/Transient/Blocked/SpamComplaint) |
| Webhook-auth | HMAC-signing-key | Basic-Auth op de webhook-URL (geen HMAC) |
| Rate-limit/transient | 420/429-parsing | eigen error-codes (422 + ErrorCode) |
| Suppression | bounces-API | Suppressions-API (per stream) |

### Suppression-beheer provider-neutraal (C9)

`notifications/provider_suppression.py::remove_from_suppression_list(tenant, email)`
(hernoemd van `mailgun_api.py`) kiest op `active_provider(tenant)` de juiste API:
Mailgun = DELETE op de bounces-API van het tenant-domein; Postmark = POST
suppression-delete op de transactionele stream (`outbound`) — Postmark auto-suppresst
hard bounces, dus deze call **reactiveert** een adres. Eén publiek contract, True bij
succes/"al weg", False bij ontbrekende sleutel/andere status/netwerkfout (fail-closed).
Aanroepers (`customers/views/crud.py`, `notifications/services/resend.py`) ongewijzigd.

## Custom verzenddomein = premium white-label-feature

Per-tenant eigen verzenddomein blijft **first-class premium** (premium-prijs); niet
terugvouwen naar één gedeeld domein. Nuance: een eigen domein levert branding +
DKIM-alignment, maar de bezorging rijdt nog steeds over de gedeelde provider-IP —
**custom-domein en deliverability staan los** ([[project_custom_mail_domein_premium]]).

Harde provider-eis hieruit: de provider-API moet domeinen + DKIM/Return-Path
**programmatisch** kunnen toevoegen en de verificatiestatus kunnen opvragen. De
self-service domein-onboarding-UI (besluit Q3: bakkerij vult domein in → scherm toont
DNS-records → systeem verifieert via API → groen vinkje) is een **los vervolgtraject**;
hier borgen we alleen de provider-API-keuze. Verificatiestatus bij cutover = fail-closed
log, geen scherm.

Stand nu: 1 tenant met eigen domein (Korenschoof); de andere ~10 via gedeeld
`mg.madeflow.nl`.

## Cutover (operationeel, rood — de productowner; geen commit)

Beslissing vastgelegd in **ADR-0012** (`docs/adr/0012-mail-provider-agnostisch.md`);
stap-voor-stap + rollback in het **runbook** een intern runbook (niet in de open-source-uitgave).
Volgorde (samengevat):

1. Postmark-account **GOEDGEKEURD 2026-06-24** (free dev-plan 100 mails/mnd). `POSTMARK_SERVER_TOKEN` toevoegen via **SOPS** (`make secret-edit-feature` → `secrets/feature.env.sops`; prod via `make secret-edit` → `secrets/<prod>.env.sops`). GEEN platte `.env`. Eerste token lekte in chat → regenereren.
2. Domein(en) verifiëren in Postmark (DKIM/SPF/Return-Path CNAME).
3. **DMARC-alignment herverifiëren** — `mg.madeflow.nl` staat op `p=quarantine`; na Postmark-DKIM opnieuw verifiëren vóór cutover, anders breekt eerdere hardening.
4. Korenschoof als **canary** via per-tenant override op Postmark → home.nl-leveringscheck.
5. Systeembreed `EMAIL_PROVIDER=postmark`.
6. Mailgun afbouwen → oude velden droppen (aparte migratie).

## Buiten scope

- **Dedicated IP** — bewust niet (volume te laag, koude IP levert slechter af).
- **Mailgun volledig verwijderen** in dezelfde release — eerst dual-provider met
  fallback; opruimen pas na bewezen cutover (aparte log).
- **Self-service domein-onboarding-UI** (besluit Q3) — los vervolgtraject.
- **Broadcast/nieuwsbrief-stream** — los toekomstig traject (eigen opt-in + afmeldlink).
- **Nieuwe mailtypes / SKAL-feature-flag** — los traject.
- **UI-wijzigingen** — geen nieuwe schermen; bestaande bounce-alert-copy is
  provider-neutraal en blijft.

## Hoe te testen

Per implementatie-commit staan de tests bij de code die ze dekken (pre-commit
coverage-gates). Echte verzend-E2E pas zinvol ná Postmark-domeinverificatie; vóór
goedkeuring alleen naar een eigen adres. Volledige suite: `python manage.py test`.

## Eigen Postmark-stream per installatie (PLAN_KLANTENLAAG_SCHEIDING, nov 2026)

Prod en de klantenlaag delen de Postmark-server "MadeFlow Prod", maar niet de streams.
`POSTMARK_MESSAGE_STREAM` wordt via `resolve_mail_config` (`bakery_backoffice/settings/mail_config.py`)
een `POSTMARK_SEND_DEFAULTS`-`esp_extra`: prod `outbound`, klanten `klanten-outbound`. Een mail die
zelf een `MessageStream` meegeeft (nieuwsbrief via `notifications/services/broadcast.py`) houdt
die; de nieuwsbriefroutes van de klantenlaag gebruiken `klanten-berichten`. De cron kent de
instelling via de whitelist in `entrypoint.cron.sh`. Elke installatie heeft een eigen
`ANYMAIL_WEBHOOK_SECRET`; de Postmark-webhook op `klanten-outbound` wijst naar
`https://customers.madeflow.nl/notifications/webhooks/postmark/`. Tests: `tests/test_mail_config.py`.
