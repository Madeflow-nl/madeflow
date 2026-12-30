# Email-queue (Celery + Redis)

## Wat het doet
Asynchrone verwerking van uitgaande mails via een Celery-worker, met Redis als broker. **Status na COMMIT_4 (`PLAN_EMAIL_QUEUE`)**: Fase 1 compleet (queue-laag + eerste mail-type) plus token-bucket rate-limiter (per-tenant + globaal). `OrderStatusService` bij transitie naar `ready_pickup` enqueuet een task via `transaction.on_commit`. Mailgun-call zit niet meer in de request-cyclus en niet meer binnen `transaction.atomic`. Korenschoof-bug van 2026-05-09 is gefixt. Rate-limits voorkomen dat één tenant Mailgun-capaciteit monopoliseert.

## Waarom het bestaat
Op 9 mei 2026 verloor Korenschoof vier "klaar voor afhalen"-mails bij een bulk-status-update: synchroon mailen IN `transaction.atomic()` betekent dat een rollback de mails al verzonden had OF dat een Mailgun-rate-limit de DB-commit liet falen. Geen retry-laag, geen zicht. Bij groei naar 30+ tenants wordt dit structureel pijnlijk. De queue lost dit op door mailen uit de request-cyclus te halen, retries en idempotency te garanderen, en monitoring mogelijk te maken.

## Waar de code leeft
- `bakery_backoffice/celery.py` - Celery-app skeleton (`app = Celery("bakery_backoffice")`, autodiscover, config uit Django settings met namespace `CELERY`).
- `bakery_backoffice/__init__.py` - importeert `celery_app` zodat `@shared_task` overal werkt.
- `bakery_backoffice/settings/deploy.py` sectie "Celery" - broker URL (hergebruikt `REDIS_URL`), serializer JSON, `task_acks_late=True` (zekerheid bij worker-crash), `worker_prefetch_multiplier=1` (eerlijke verdeling), hard time-limit 60s + soft 45s (voorkomt hang op Mailgun TCP timeout), `broker_connection_retry_on_startup=True` (Celery 5.4+ vereiste).
- `bakery_backoffice/settings/dev.py` - `CELERY_TASK_ALWAYS_EAGER=True` voor lokaal werk (geen Redis nodig in dev).

- `docker-compose.prod.yml` sectie `worker:` - container draait `entrypoint.worker.sh` met autoscale via env-var `CELERY_WORKER_AUTOSCALE` (default `4,2`, override per `.env.feature` of `.env.prod`). Wacht op db en redis healthcheck.
- `entrypoint.worker.sh` - exec van `celery -A bakery_backoffice worker --pool=prefork --autoscale=$CELERY_WORKER_AUTOSCALE`.
- `notifications/email_queue/__init__.py` - re-exporteert `enqueue` als public API.
- `notifications/email_queue/healthcheck.py` - `@shared_task healthcheck() -> "ok"`, geen DB.
- `notifications/email_queue/enqueue.py` - `enqueue(tenant_id, mail_type, recipient, context_ids, idempotency_key)`. Valideert input (recipient niet leeg, idempotency_key niet leeg, mail_type in registry) en dispatched `send_email_task.delay(...)`.
- `notifications/email_queue/tasks.py` - `send_email_task` met `autoretry_for=(MailgunRateLimit, MailgunTransient)`, exponential backoff cap 10min, max 8 retries. Idempotency via SETNX (24u TTL). `MAIL_TYPE_REGISTRY` dispatch-table; `_register_default_renderers()` aan eind van module vult `"ready_for_pickup"`. Na renderer-call wordt `apply_tenant_mailgun_routing(msg, tenant)` aangeroepen om `esp_extra={"sender_domain": tenant.mailgun_domain}` te zetten - zonder dat zou anymail terugvallen op de globale `MAILGUN_SENDER_DOMAIN` met DKIM/SPF mismatch en phishing-flags bij strikte ontvangers (SimpleLogin, Proton). Fall-back op global bij `Tenant.DoesNotExist`.
- `notifications/email_message.py` - gedeelde MIME-hardening voor het directe en het queue-pad. Transactionele mail zet provider-open-tracking expliciet uit. Het MadeFlow- of tenantlogo wordt als inline `cid:`-afbeelding meegestuurd, zodat een mailclient het logo niet als externe tracker hoeft op te halen. Productfoto's en de footer-decoratie blijven extern. Kan het lokale logobestand niet worden gelezen, dan blijft de bestaande externe URL staan en gaat de mail wel door.
- `notifications/_mailgun_routing.py` - centrale helper `apply_tenant_mailgun_routing(msg, tenant)` voor tenant-specifieke `esp_extra.sender_domain`. Gebruikt door BEIDE send-paden (direct `services.send_email` en async `email_queue.send_email_task`). Bij toevoegen van een nieuwe mail-route altijd deze helper aanroepen vóór `msg.send()`.
- `notifications/email_queue/_renderers.py` - per mail-type een renderer die `(tenant_id, context_ids) -> (subject, html, plain, from_email)` returnt. Eerste entry: `render_ready_for_pickup`. Bij ontbrekende order: `MailgunPermanent` (geen retry).
- `orders/services/order_status.py` `_send_ready_for_pickup_email` - geen synchrone `send_ready_for_pickup` meer; in plaats daarvan `transaction.on_commit(lambda: enqueue(...))`. Idempotency-key: `f"ready-for-pickup:{order.id}:{order.updated_at.isoformat()}"`. Skip bij ontbrekende customer/email.
- `orders/tests_order_status_email_queue.py` - 7 tests: enqueue na commit, bulk (3x), skip-paths (no-customer, no-email, demo-tenant), rollback (geen task), tenant isolation, query budget (10 queries voor 5 transities).
- `notifications/email_queue/_redis.py` - `get_redis()` helper, hergebruikt `CELERY_BROKER_URL`.
- `notifications/email_queue/rate_limit.py` - token-bucket `acquire(scope, refill_per_sec)`. Capacity = rate * 2. Atomic via Redis WATCH/MULTI/EXEC (geen Lua-script). TTL 24u op bucket-keys voorkomt geheugenlek bij verlaten tenants. Per-tenant scope `tenant:<id>`, globaal `global`. Bij blocked: `send_email_task` doet `self.retry(countdown=wait, max_retries=20)` voor lineaire backoff (exponential zou token-budget verspillen).
- `notifications/email_queue/alerts.py` - provider-alerts naar platform-admin (`LANDING_NOTIFY_EMAIL`). Alleen bij Mailgun infra/config-issues (401/402/403/404/413 + alle 5xx), NIET bij tenant-data-issues (400 bad address, 422 content reject). Throttle 1u per HTTP-status via Redis SETNX - voorkomt mail-storm bij langdurige outages. Synchroon via `notifications.services.send_email` (NIET via queue zelf - recursie-risico bij queue-uitval).
- `templates/emails/queue_provider_alert.html` - alert-template met status, tenant, mail-type, error message en next-steps (link naar Mailgun dashboard en runbook).
- `notifications/exceptions.py` - `MailgunRateLimit`, `MailgunTransient`, `MailgunPermanent` voor autoretry-routing.
- `notifications/tasks.py` - bridge module voor Celery autodiscover (`healthcheck` + `send_email_task` re-exports).
- `notifications/tests_email_queue.py` - 33 tests: healthcheck, enqueue-validatie, retry-after-parser, idempotency-SETNX (via fakeredis), end-to-end task-flow, routing en pacing.
- `Makefile` target `docker-prod-worker-shell` - shell in worker-container voor handmatige `celery inspect ping`.
- `.env.example` regel `CELERY_WORKER_AUTOSCALE` - documenteert per-omgeving override.
- Flower (het Celery-dashboard) is op 3 dec 2026 weggehaald: het bewaarde taken alleen in het geheugen en niets hing ervan af. Wachtrij, workers en mislukte mails bekijk je met de commando's in een intern runbook (niet in de open-source-uitgave).

## Welke mail-types via de queue lopen

`MAIL_TYPE_REGISTRY` (in `tasks.py`, gevuld door `_register_default_renderers()`) bepaalt welke types via de queue gaan; per type een renderer in `_renderers.py` en een enqueue-helper bij de trigger. De klantmails worden in C7 één voor één omgelegd van de directe `send_*` naar de queue (de directe functie blijft voor resend/fallback):

- `ready_for_pickup`, `auto_recurring_order_created`, `tenant_vacation_skip_notice`, `order_modified` (al eerder via de queue).
- De herhaal-familie in `_renderers_recurring.py`: `recurring_schedule_created`, `recurring_mandate_request`, `recurring_mandate_confirmed`, `recurring_mandate_withdrawn`, `recurring_mandate_expired`, `recurring_closure_shifted`, `recurring_order_cancelled_by_closure` en `recurring_extra_added`. Die laatste is de bevestiging bij een eenmalig toegevoegd product, enqueued vanuit `recurring_orders/services/extra_lines.py` op `transaction.on_commit` met idempotency `recurring-extra:{schedule}:{extra}`; het weghalen stuurt niets.
- `auto_recurring_paused` (herhaal-pauze op afhaaldatum) - de pauze-bevestiging naar de klant bij pauzeren/skippen van een herhaalafspraak. Renderer `render_auto_recurring_paused` leest `context_ids={schedule_id, resume_date}` (order-loos, alleen ids/datum), enqueued via `recurring_orders/services/create.py::_enqueue_pause_confirmation` op `transaction.on_commit`. Idempotency `recurring-paused:{schedule}:{until}` / `recurring-skip:{schedule}:{run}`.
- `order_confirmation` + `order_confirmation_on_account` (C7a/C7a-bis) - helper `orders/services/_order_confirmation_email.py`.
- `payment_failed`, `order_shipped`, `order_cancelled`, `bakery_new_order` (C7b) - helper `orders/services/_order_status_email.py`. `payment_failed` herbouwt de retry-link in de renderer uit `order.tracking_token` (geen request nodig), via `orders/services/order_pay_page.py::build_order_pay_url()`. Die helper is gedeeld met de herinnerings-cron (`send_order_reminders`) omdat beide paden hem eerder zelf bouwden en allebei fout: de renderer gaf een relatief pad (in een mailclient gaat dat nergens heen) en de cron linkte naar `/betaling/opnieuw/<token>/`, dat POST-only is (een mailklik is een GET, dus een kale 405). De link wijst nu naar `/betaling/mislukt/<token>/`, de pagina waar de knop staat; die knop doet de POST. Het endpoint blijft bewust POST-only: een GET die een betaling aanmaakt, maakt er een bij elke mail-prefetch of linkscanner. Die pagina heeft daarom twee gezichten (`nooit_betaald` uit `shop/views/status.py::payment_failed`): zonder enige betaling "Je bestelling staat nog open" met knop "Bestelling afronden", met een mislukte betaling de gewone foutmelding. De 1-uurs checkout-herinnering gaat namelijk per definitie naar orders zonder payment, en die klant las anders "de betaling is afgewezen" over een betaling die nooit bestond. Een order die niet meer `pending`/`failed` is, gaat door naar de bevestiging, dezelfde grens die `payment_retry` al hanteerde. De send-functies (`send_payment_failed`, `send_checkout_reminder`, `send_payment_reminder`) vullen een lege `retry_url` zelf aan met dezelfde helper, zodat ook de resend uit de backoffice (die alleen een order meegeeft) een knop in de mail heeft. `order_cancelled` verlegt alleen de mailweg; de dagomzet-correctie blijft apart (`_handle_daily_revenue_correction`). `bakery_new_order` gaat naar de bakkerij zelf (`tenant.notification_email`, niet de klant); de enqueue-helper respecteert `notification_preference` (`_should_send_baker_email`) en enqueuet niets bij voorkeur 'inbox'.
- `kassa_receipt` (C7c) - de kassa-bon (inline-HTML, geen PDF). Helper `orders/services/receipt.py::enqueue_receipt(order, to_email) -> bool` (True = geaccepteerd). Alle 5 kassa-call-sites (pickup-settle, balie-aanmaak ×2, afrekenen, de bon-opnieuw-knop) enqueuen; de directe `send_receipt_email` blijft als fallback. De kassa toont "Je ontvangt de bon in je mailbox" i.p.v. "verstuurd" (de bon komt async). Dedupe via `order.receipt_email` (gezet zodra de bon is aangenomen).
- `consumer_welcome` (C7e) - de klant-welkom-mail na de eerste bestelling. Helper `accounts/services/__init__.py::enqueue_consumer_welcome(account)` (idempotent via `consumer_welcome_sent_at`); renderer herbouwt de reminder-links uit het account. De directe `send_consumer_welcome_email` blijft als fallback.
- `invoice_send` (facturatie single-source-queue) - de factuurmail **mét PDF-bijlage**, alleen het verzamelfactuur-cron-pad (`generate_invoices`); de directe web-/handmatige knop blijft `send_invoice_email`. De cron persisteert PDF + Mollie-betaallink (rw media) en enqueuet daarna; de renderer `render_invoice_send` LEEST `invoice.pdf_file` en bouwt subject/body/bijlage via de gedeelde invoice-context-helpers (geen tweede implementatie). Helper `orders/services/invoice_email.py::enqueue_invoice_email(invoice, *, countdown)`, idempotency-key `invoice-send:{id}`. Vereist de media-mounts uit `docker-compose.*.yml`: **cron rw** (persist), **mail-worker `:ro`** (lezen); los van elkaar deployen = OSError.
- Cadeaumails (v2.92.0, `docs/features/broodje-als-cadeautje.md`), renderers in `_renderers_gifts.py`: `gift_signup_confirm` (bevestigmail na aanmelden, zonder code, sinds v2.98.0; sleutel `gift:confirm...`, transactioneel, de guard eist een pending aanvraag), `gift_signup` (cadeaumail met code en bestelknop, pas na bevestigen; de guard eist een bevestigde of later afgemelde aanvraag), `gift_referral` (cadeaumail aan de ontvanger van een doorgegeven cadeau; het mailtype volgt de delivery-sleutel en `GiftGrant.source`, zie `gift_mail_type` in `gifts/services/mail_dispatch.py`) en `gift_forward` (de doorgeefmail twee dagen na het ophalen, gepland door de cron `send_gift_forward_mails`). Enqueue vanuit `gifts/services/mail_dispatch.py` en `gifts/services/forward_mail.py` op `transaction.on_commit`; idempotency-key is de `GiftDelivery.delivery_key` (bij doorgeven `gift:forward:<grant-id>`). Vlak vóór de provider toetst een guard onder de delivery-lock de actuele vrijgave (`gift_delivery_guard`, `gift_forward_guard`); dicht = `MailPermanent`, niets verstuurd. Routing volgt de vrijgave: `classification: broadcast` gaat via de broadcast-route met List-Unsubscribe en afmeldlink, `transactional` via de gewone stream (`outbound`). Cadeaubeleid voor routinemails (spec 36): vlak vóór verzending weigert `_gift_routine_suppressed` elk type uit `GIFT_SUPPRESSED_MAIL_TYPES` (`gifts/services/mail_policy.py`; de klaar-mail `ready_for_pickup` staat daar sinds het besluit van 26 sep 2026 niet meer in en gaat dus wel) voor een order met gekoppeld `GiftGrant`, ook bij retry of een item dat al in de queue stond: niets verstuurd, log `email_queue_gift_routine_suppressed`, geen dead-letter. Zonder geldig `order_id` in de context: `MailPermanent`.

**Bewust NIET via de queue:** creditfactuur (PDF-bijlage, eigen ontwerp-spoor - tracker) en de wachtwoord-link-motor voor webshopklanten (`send_password_link`/`send_account_welcome_email`, gedeeld met "wachtwoord vergeten" in de webshop): die mails wil de gebruiker NU, niet een paar minuten later, dus die blijven synchroon. Ook de uitnodiging en "nieuwe link sturen" voor medewerkers (`staff_service`) blijven synchroon: daar klikt een ingelogde eigenaar en moet het scherm kunnen zeggen of de mail weg is.

**Uitzondering, wel via de queue:** "wachtwoord vergeten" van een medewerker (`core/services/staff_password_forgot.py::request_staff_password_link`, mailtype `staff_password_forgot`, besluit eigenaar 3 dec 2026). Die aanvraag komt van iemand die niet is ingelogd. Synchroon mailen zou het antwoord bij een bekend adres merkbaar trager maken dan bij een onbekend adres, en zo verraden of een adres bij de bakkerij hoort. Met de queue doet het verzoek in beide gevallen hetzelfde: één zoekvraag, en bij een treffer na de commit één taak met alleen ID's. De link wordt pas in de worker gemaakt en staat dus niet in de taakargumenten. Het mailtype is geregistreerd (NL-4): renderer `_renderers_staff.py::render_staff_password_forgot`, template `templates/emails/staff_password_forgot.html`, `context_ids={"staff_id": ...}`. De renderer zoekt de medewerker binnen de tenant en toetst opnieuw of hij actief is; anders `MailPermanent` en geen mail. Zie `docs/features/wachtwoord-vergeten.md`. (De gewone **factuur** liep hier eerder ook bij; sinds de single-source-queue gaat die wél via de queue, zie `invoice_send` hierboven.)

Resend van een geregistreerd type loopt automatisch via de queue (verse `resend:<type>:<id>:<uuid>`-key); niet-geregistreerde types blijven de directe weg.

## Hoe je het test
**Unit-test (lokaal, geen broker nodig)**:
```
python manage.py test notifications.tests_email_queue
```
33 tests gegroepeerd in 7 klasses: `HealthcheckTaskTests`, `EnqueueValidationTests`, `RetryAfterParserTests`, `IdempotencyTests` (fakeredis), `SendEmailTaskTests` (mocked renderer + EmailMultiAlternatives), `MailQueueRoutingTests` en `PacingReenqueueTests`.

### Afbeeldingen en open-tracking

- Een `email_type` zonder afmeldsoort in `notifications.context._footer.EMAIL_TYPE_TO_SOORT` is transactioneel. Beide verzendpaden (`email_message._apply_tracking`) zetten daarvoor `track_opens=False` en `track_clicks=False`; Anymail stuurt dan `TrackOpens: false` en `TrackLinks: "None"`. Zo'n mail draagt vaak een geheime link (boekhouderlink, wachtwoordlink, volgtoken), en die mag niet via `track.pstmrk.it` lopen.
- Postmark laat `TrackLinks` per mail de serverinstelling overschrijven, `TrackOpens` niet: staat "Open tracking" op de Postmark-server aan, dan krijgt elke HTML-mail toch een pixel (Postmark-docs, "Tracking opens per email"; gezien 2 dec 2026, alle mails stonden op `TrackOpens: true`). Die serverinstelling hoort dus uit. De vier afmeldbare mailtypes zetten hun pixel zelf aan (`track_opens=True`) en volgen voor links de serverinstelling.
- De tekstversie (`html_to_plain_text`) houdt elk webadres: een knop wordt "tekst: url", een gewone link "tekst (url)", een link zonder tekst (logo) valt weg.
- Alleen het headerlogo gaat inline mee. Externe productfoto's blijven bewust extern om mails klein te houden.
- Queue-mails met een gewone bijlage, op dit moment de factuur-PDF, houden de bestaande MIME-opbouw en het externe logo. Zo worden `multipart/related` en de PDF-bijlage niet in deze kleine hardening vermengd.

**Worker-container (Docker, broker actief)**:
```
ENV_FILE=./.env.local make docker-prod-up
ENV_FILE=./.env.local make docker-prod-worker-shell
# In de shell:
celery -A bakery_backoffice inspect ping
# Verwacht: {"celery@<container_id>": {"ok": "pong"}}
```
`.env.local` is gitignored; gebruik dat voor lokale Docker-tests.

## Wat je hier niet moet doen
- **Geen volledige email-context als task-arg**: alleen `tenant_id`, `mail_type`, `recipient`, `context_ids`, `idempotency_key`. Renderers in `MAIL_TYPE_REGISTRY` doen zelf de DB-lookup. Anders lekt klantdata via Redis en de worker-logs.
- **Geen tenant-prefix in caller's idempotency_key**: `enqueue()` prefixt automatisch met `tenant_id`. Caller geeft korte key als `"ready:42:ts"`.
- **Geen `redis-py` upgraden naar 7.x**: `requirements.txt` heeft `redis>=5.0.0,<6.5` als upper-bound omdat `kombu` (transitive dep van `celery[redis]`) `redis<6.5` eist. Pas weghalen als kombu-release `redis<7` of hoger toelaat.
- **Geen Celery-config in `base.py`**: alle Celery-settings horen in `deploy.py`, omdat `REDIS_URL` daar gedefinieerd is. `dev.py` heeft alleen `CELERY_TASK_ALWAYS_EAGER`.
- **Geen migraties of collectstatic in worker entrypoint**: de web-container doet dat al (`entrypoint.prod.sh`). Worker draait alleen `celery worker`. Twee containers die tegelijk `migrate` doen geeft race-conditions.
- **Geen entries in `MAIL_TYPE_REGISTRY` zonder bijbehorende caller**: registry-entries zonder gebruik = dead code. Voeg de entry toe in de commit waarin je de eerste caller toevoegt.

## Publicatiefouten voor de worker

Ook wanneer `enqueue()` de broker niet bereikt, wordt dezelfde failure-handler als
bij worker-fouten aangeroepen. De mail komt met tenant, ontvanger, context en
idempotentiesleutel in `FailedOutboundEmail`, met het bestaande herstelpad en alarm.
De oorspronkelijke publicatiefout blijft een fout voor de caller; een verzendmarkering
op de order verbergt het herstelrecord niet. Tests: `notifications.tests.test_enqueue_failure`.
Dit dekt mislukte publicatie; een procescrash voor de callback is geen bevestigde levering.

## Publicatiefout na de commit (9 dec 2026)

De ordermail-hooks (`orders/services/_order_confirmation_email.py`, `_order_status_email.py`)
staan op `transaction.on_commit(..., robust=True)`. Faalt de publicatie naar de queue, dan is
de bestelling al vastgelegd: de fout wordt gelogd en landt via `enqueue` in het dead-letter-vangnet
(`FailedOutboundEmail`), maar loopt niet meer door naar de view. Daarvoor zag de balie
"Er ging iets mis. Probeer opnieuw." bij een wel aangemaakte bestelling, met kans op een dubbele.
