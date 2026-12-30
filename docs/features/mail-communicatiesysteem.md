# Mail-communicatiesysteem

Eén ruggengraat rond mailbezorging in drie lagen, allemaal op dezelfde classifier:

| Laag | Wat | Voor wie | Status |
|---|---|---|---|
| 1. Classifier | bepaalt categorie + eigenaar + flag-besluit per bounce | webhook (intern) | gebouwd in COMMIT_1 (deze) |
| 2. Herstel | knoppen "opnieuw versturen" en "adres reactiveren" | bakker (backoffice) | COMMIT_3+4 |
| 3. Digest | dagelijkse mail met mailbezorgings-overzicht per tenant | MadeFlow (platform) | COMMIT_5+6 |

Plan: `docs/archive/afgeronde-plannen/PLAN_BOUNCE_CLASSIFICATIE.md` (afgerond). Commitplan: `docs/archive/afgeronde-plannen/commitplan_bounce_classificatie/`.

## Laag 1: bounce-classifier

### Waar leeft de code

- `notifications/bounce_classification.py` - pure module zonder Django/DB-imports.
- Publieke API: `classify_bounce(error_code, error_message, severity, mta_response="") -> BounceClassification`.
- `mta_response` is de ruwe SMTP-respons van de ontvangende server (Postmark `Details`). `error_message` draagt slechts Postmark's boilerplate per bounce-type, die voor elke SoftBounce identiek is; de werkelijke reden staat alleen in `mta_response`.
- Enums: `BounceCategory` (`ADRES_ONGELDIG`, `VERZENDER_GEBLOKKEERD`, `TIJDELIJK`, `ONBEKEND`) en `BounceOwner` (`BAKKER`, `MADEFLOW`, `NIEMAND`).
- `flags_customer=True` is ALLEEN waar bij `ADRES_ONGELDIG`. Andere categorieen flaggen de klant nooit.

### Hoe classificeert hij

Detectievolgorde (sender-block ALTIJD eerst, dat IS de fix):

1. **Sender-block-keyword** in de SMTP-respons of de melding (`rbl`, `spamcop`, `spamhaus`, `blocked`, `blacklist`, `listed`, `banned`, ...) -> `VERZENDER_GEBLOKKEERD`, eigenaar MadeFlow, klant niet geflagd. Dit voorkomt het Mirjam-geval: een 550 die in werkelijkheid een RBL-blokkade is mag de klant niet als "ongeldig adres" markeren.
2. **Bekend Postmark-`Type`** in de code (`HardBounce`, `SoftBounce`, `Blocked`, `DMARCPolicy`, ...) -> directe gestructureerde mapping.
3. **`severity == "temporary"`** -> `TIJDELIJK`, eigenaar Bakker (zichtbaar in zijn alert-bel).
4. **Code 550/551/553** of adres-keyword (`not exist`, `user unknown`, ...) -> `ADRES_ONGELDIG`, eigenaar Bakker, klant WORDT geflagd.
5. **Code 552** of full-keyword (`full`, `over quota`) -> `TIJDELIJK`, eigenaar Bakker.
6. **Anders** -> `ONBEKEND`, eigenaar MadeFlow (zodat onverklaarde bounces in de digest opvallen).

Stap 1 gaat bewust voor stap 2, en dat is niet vrijblijvend. Tussen de Postmark-migratie en 27 aug 2026 stond de gestructureerde mapping erboven, waardoor een `SoftBounce` blind op `TIJDELIJK` uitkwam terwijl de SMTP-respons "blocked using bl.spamcop.net" zei (bestelling KRS-2026-1370). Gevolg: verkeerde eigenaar, geen auto-retry, en een melding die beloofde dat het systeem het opnieuw zou proberen terwijl er niets gebeurde. De volgorde is fail-safe richting "het ligt aan ons": een klant ten onrechte op `email_invalid` zetten kost hem alle post, een gemiste adres-flag kost ons alleen een nutteloze verzendpoging.

Keyword-matching gebruikt een leidende woordgrens (`re.search(r"\b" + keyword, msg)`). Effect: `listed` matcht in "IP is listed" maar NIET in "greylisted", terwijl `blacklist` wel matcht via prefix in "blacklisted".

### Hoe testen

```bash
python manage.py test notifications.tests.test_bounce_classification
```

Pure `SimpleTestCase`, geen database. Dekt alle vijf takken plus de twee misbruikscenario's uit het plan.

### Wat niet doen

- Geen Django-model-imports in `bounce_classification.py`. Pure functie houden.
- De sender-block-check niet na de code-mapping zetten. De volgorde IS de fix.
- Geen kale-substring-matching voor keywords (anders matcht `listed` in `greylisted`).
- Geen migratie. Categorie/eigenaar wordt afgeleid, niet opgeslagen op `EmailDeliveryLog`.

### Webhook-integratie (COMMIT_2)

- `notifications/webhook_service.py` -> `_create_bounce_alert_inner` roept `classify_bounce(log.error_code or "", log.error_message or "", log.severity or "", log.mta_response or "")` aan. De alert-titel/-message gebruiken `classification.reason`. De klant wordt op `email_invalid` gezet UITSLUITEND als `classification.flags_customer` is True (in de praktijk: alleen ADRES_ONGELDIG). RBL/blocklist-bounces met code 550 laten het klant-adres dus met rust.
- **Een tijdelijke bounce meldt niet meteen.** `TEMPORARY_FAIL` komt binnen op `alert_state = PENDING`; `PERMANENT_FAIL` meldt direct (een onbestaand adres komt nooit alsnog aan). Komt er binnen `CONFIRM_AFTER` (10 min) een `DELIVERED` van dezelfde mail, dan gaat de rij naar `SUPPRESSED` en wordt er niets gemeld. Blijft die uit, dan meldt de sweep `confirm_pending_bounce_alerts` (`*/15`) alsnog. Koppelen gebeurt op `provider_message_id`, dat per event verschilt maar per mail gelijk is; ontbreekt het (oud Mailgun-pad), dan op adres + mailtype + subject. De check werkt in beide volgordes: de twee events komen willekeurig binnen, en bij bestelling 20942 kwam de bezorging drie van de vier keer eerder dan de weigering.
- **De melding noemt het nummer dat de bakker kent.** `_subject_ref()` zet `log.order_id` / `log.invoice_id` (interne sleutels) om naar het ordernummer of factuurnummer. Tot 27 aug 2026 stond de database-sleutel in de titel terwijl de pushmail het echte ordernummer gebruikte; dezelfde gebeurtenis droeg dus twee nummers, waarvan er een nergens terugkwam.
- **Twee remmen, apart afgesteld.** De melding in de backoffice-bel wordt niet herhaald zolang de vorige ongelezen is (`related_object_id` = hash van `adres:mailtype`). De pushmail naar de bakker heeft een eigen tijdrem: hoogstens een per etmaal per adres+mailtype (`PUSH_MAIL_THROTTLE`). Tot 27 aug 2026 deelden ze een rem en returnde de functie bij een ongelezen melding voordat de mail verstuurd werd; een structureel onbereikbare klant gaf daardoor precies een signaal en daarna niets meer, tot iemand die melding las.
- `get_delivery_status_for_order` (order mail-tab) roept dezelfde classifier aan: 1 bron van waarheid voor de reden-tekst.
- De oude `BOUNCE_REASONS`-dict en `_translate_bounce_reason`-functie zijn verwijderd. De reden-vertaling leeft nu alleen in de classifier.
- Tests: `notifications/tests/test_mailgun_webhook.py` -> `test_rbl_permanent_fail_does_not_flag_customer`, `test_rbl_permanent_fail_creates_alert_with_honest_reason`, `test_unknown_permanent_fail_does_not_flag_customer`. De bestaande `test_hard_bounce_flags_customer_email_invalid` blijft groen (550 + "mailbox does not exist" -> ADRES_ONGELDIG -> flag True).

### Wat niet doen (COMMIT_2)

- `notifications/views.py` (webhook-ingestie) niet wijzigen.
- Spam-pad (`create_spam_complaint_alert`) niet aanraken.
- `_create_bounce_alert_inner` is ~70 regels (>40-richtlijn). Niet drive-by opbreken; latere refactor in helpers `_build_bounce_message(classification)` + `_apply_classification(log, classification)`.

## Laag 2: herstel-knoppen

### Resend (order-mail opnieuw versturen)

Status: backend gebouwd in COMMIT_3 (`feat(orders): endpoint om order-mail opnieuw te versturen`). UI volgt in COMMIT_5.

**Endpoint**: `POST /orders/<order_id>/resend-email/` (name: `orders:api_resend_email`).
**Body**: `{"email_type": "<type>"}`.
**Permissions**: `IsAuthenticated` + `RolePermission` met `required_role = TenantStaff.ROLE_EMPLOYEE`. Tenant-scope via `Order.objects.for_tenant(request.tenant)` (andere-tenant order -> 404).

**Queue-routing (sinds C7-resend)**: een resend van een type met een renderer in `MAIL_TYPE_REGISTRY` loopt via de email-queue (garantie + dead-letter) met een verse `resend:<type>:<id>:<uuid>`-key; de view geeft `via: "queue"` terug en de toast zegt "Mail opnieuw in de wachtrij gezet". Niet-geregistreerde types blijven de directe `send_*` (`via: "direct"`, "Mail opnieuw verstuurd"). Schaalt vanzelf mee zodra een type wordt gemigreerd.

**Herzendbare types** (`RESENDABLE_EMAIL_TYPES` in `notifications/services/resend.py`):

| email_type | send-functie |
|---|---|
| `order_confirmation` | `send_order_confirmation(order)` |
| `payment_failed` | `send_payment_failed(order)` |
| `payment_reminder` | `send_payment_reminder(order)` |
| `ready_for_pickup` | `send_ready_for_pickup(order)` |
| `order_shipped` | `send_order_shipped(order)` |
| `review_rating` | `send_review_rating(order)` |

**Fail-closed business-rules** (in `resend_order_email`, vangnet voor callers die de serializer overslaan):
1. email_type moet in `RESENDABLE_EMAIL_TYPES` staan.
2. Er moet eerder een `EmailDeliveryLog` van dit type voor deze order bestaan (logbron-check; matcht de UI die de knop alleen toont op bestaande mail-rijen).

3. Een cadeauorder krijgt geen routinemail opnieuw (`review_rating`); de klaar-mail mag wel; zie hieronder.

Alle drie falen met een expliciete `ResendNotAllowed`-exception (subclass van `ValueError`). De serializer toetst regel 2 en 3 ook aan de buitendeur (nette 400).

Daarnaast respecteert een resend van `review_rating` de voorkeuren-guard: `resend.py` resolvet dat type uit `notifications/services/preferences.py`, dus een afgemelde klant (`review_request_enabled=False`) krijgt ook bij een resend geen mail. Zie `features/email-voorkeuren.md`.

Een cadeauorder (order met gekoppeld `GiftGrant`) krijgt geen bakherinnering en geen reviewverzoek (de klaar-mail gaat sinds 26 sep 2026 wél, besluit van de productowner), ook niet bij een directe aanroep, een resend of een dead-letter-resend. Eén bron: `gifts/services/mail_policy.py` (`order_gets_mail`, vaste lijst per mailtype, nooit op onderwerp). De directe services `send_baking_reminder`, `send_review_google` en `send_review_rating` geven dan `False` zonder mail; `resend_order_email` en de serializer weigeren met "Een bestelling met een cadeau krijgt deze mail niet."; `resend_block_reason` van de dead-letter idem. De bevestiging, noodzakelijke mails (wijziging, annulering, betaalprobleem) en een gevraagde factuur gaan gewoon, en andere orders van dezelfde klant houden alles. Die klant krijgt in plaats daarvan de doorgeefmail (`gift_forward`). De cadeaumails `gift_signup_confirm` (bevestigmail, sinds v2.98.0), `gift_signup`, `gift_referral` en `gift_forward` lopen via de email-queue en zijn geen herzendbaar type; zie `features/email-queue.md` en `features/broodje-als-cadeautje.md`. Broadcast-routing (nieuwsbrief en cadeaumail met `classification: broadcast`) gaat via `notifications/services/broadcast.py` met List-Unsubscribe; `BroadcastDelivery` koppelt een providerafmelding aan tenant en ontvanger.

**Tests**: `notifications/tests/test_resend_service.py`, `orders/tests_serializers.py` (`ResendOrderEmailSerializerTests`), `orders/tests_resend_endpoint.py`.

### Reactiveer (klant-email-adres weer activeren)

Status: backend gebouwd in COMMIT_4 (`feat(customers): endpoint om geblokkeerd e-mailadres te reactiveren`). UI volgt in COMMIT_5.

**Endpoint**: `POST /customers/api/<customer_id>/reactivate-email/` (name: `customers:api_reactivate_email`).
**Body**: geen (customer-id zit in de URL, alleen actor-id telt).
**Permissions**: `IsAuthenticated` + `RolePermission` met `required_role = TenantStaff.ROLE_EMPLOYEE`. Tenant-scope via `Customer.objects.for_tenant(request.tenant)` (andere-tenant customer -> 404).

**Service**: `reactivate_customer_email(customer)` in `notifications/services/resend.py`. Flow:

1. Customer zonder e-mailadres -> `ReactivateNotAllowed` (er valt niets te reactiveren).
2. Probeer `remove_from_suppression_list(customer.tenant, customer.email)`.
3. Bij False (suppression-fout, timeout, etc.) -> functie returnt False zonder iets te wijzigen: **fail-closed, geen "succes"-claim** (view geeft 502).
4. Bij True -> reset `email_invalid`/`reason`/`at` op de klant, save, `log_activity("customer_email_reactivated")`.

De volgorde "eerst suppression-verwijdering, dan flag-reset" wijkt bewust af van het bestaande pad in `customers/views/crud.py:193-201` (adres-wijziging): daar wordt de flag direct gereset en de suppression-call best-effort gedaan. Voor de bakker-actie willen we zeker weten dat het adres ook bij Mailgun losgekoppeld is, anders zit de klant op de volgende verzending alsnog in de suppression-lijst.

**Wat verstuurt deze actie?** Niets. Geen mail naar de klant, geen welkom-herhaling. Alleen flag-cleanup. Bij een volgende reguliere verzending vanuit een ander pad (bestelbevestiging, etc.) wordt de mail gewoon weer geprobeerd; als het adres echt fout is, bouncet het opnieuw en flagt de webhook (Laag 1) het opnieuw. Zelfcorrigerend.

**Tests**: `notifications/tests/test_resend_service.py::ReactivateCustomerEmailServiceTests` (3 tests) + `customers/tests_email_reactivate_endpoint.py` (4 tests).

### Plekken die NIET aangeraakt worden

- `notifications/services/__init__.py` (503): nieuwe service in eigen module `resend.py`.
- `orders/views/invoice_list_api.py` (572): nieuwe view in `orders/api/order_email_views.py`.
- `customers/views/api.py` (352): nieuwe view in `customers/api/email_actions_views.py` (COMMIT_4).

### UI-knoppen (COMMIT_5)

Status: gebouwd in COMMIT_5 (`feat(backoffice): knoppen voor opnieuw versturen + adres reactiveren`).

**Aansturing**: `static/js/mail-actions.js`. Event-delegation op `[data-action="resend-mail"]` en `[data-action="reactivate-email"]`. CSRF via cookie/`csrfmiddlewaretoken`-input, fetch met `Accept: application/json`. Knop disabled tijdens de call (`aria-busy="true"`), `showToast("success"|"error", ...)` voor feedback.

**Resend-knop** (`templates/orders/detail/_tab_communicatie.html`):
- Toon: alleen op mail-rows met `is_delivered` of `is_failure`. Niet op pending (mail is nog onderweg).
- Knop-class: `bo-btn bo-btn-secondary bo-btn-sm` (uit `static/css/components/_buttons.css`, geen nieuwe CSS).
- Data-attributen: `data-order-id="{{ order.pk }}"`, `data-email-type="{{ log.email_type_key }}"`.
- Voor `email_type_key` is `get_delivery_status_for_order` in `notifications/webhook_service.py` purely-additive uitgebreid met de raw type-key naast de gelabelde versie.
- De mail-row grid is uitgebreid naar 5 kolommen (`24px 1fr auto auto auto`) zodat de knop inline rechts naast de status staat (in plaats van als 5e child op een nieuwe rij te vallen).

**Reactiveer-knop** (`templates/customers/_partials/_hero.html`):
- Toon: alleen als `customer.email_invalid`. Direct na de "Ongeldig"-badge.
- Label: **"Adres weer geldig markeren"** (bakker-taal; "reactiveren" was te technisch).
- Knop-class: `bo-btn bo-btn-accent-outline bo-btn-sm`. De `bo-btn-accent-outline`-variant is in deze feature toegevoegd aan `static/css/components/_buttons.css`: transparante achtergrond met gouden border + tekst, bij hover een subtiele accent-fill via `--color-hover-tint`.
- Bij succes: badge + knop worden door JS direct uit de DOM gehaald, geen page-reload nodig.
- Bij fail-closed (502): toast met fout, badge blijft staan.

**Brandkit-bijwerking**: tijdens de UI-render-check viel op dat `.hero-card` (en andere kaart-stijlen) hun `background: var(--color-surface)` niet kregen omdat dat token nergens werd gedefinieerd. Fix: `--color-surface: #ffffff` toegevoegd aan de brandkit-CSS-injectie (`branding/views.py`, geassiocieerde commit `ac3c5418`). De cachebuster `?v=BrandKit.updated_at` op `brandkit.css` betekent dat na een code-deploy een `BrandKit.updated_at`-bump nodig is om browsers verse CSS te laten ophalen.

**JS-includes**: `static/js/mail-actions.js` wordt geladen via `{% block extra_js %}` in `templates/orders/order_detail.html` en `templates/customers/customer_detail.html`.

### Niet getest in deze commit (handmatig)

- Browser-render desktop + 375px: door eigenaar na deploy naar feature-server.
- Smaak-akkoord op de twee knoppen + toasts.
- End-to-end: knop indrukken op een echte order/klant en zien dat de mail aankomt resp. de badge weggaat.

## Transient-bounce auto-retry

De automatische tegenhanger van de handmatige resend-knop uit Laag 2: dezelfde classifier-selector, maar zonder bakker-klik. Een 550-bounce die in werkelijkheid transient is (een RBL/sender-block, niet een fout adres) wordt niet meer als definitief opgegeven, maar met oplopende vertraging automatisch opnieuw verstuurd, met een harde cap. Plan: `docs/plans/PLAN_AUTORETRY_RBL_BOUNCES.md`. Twee lagen volgens ADR-0002 (buitendeur-selector + service-vangnet).

### Wat telt als transient (de selector)

Alleen `BounceCategory.VERZENDER_GEBLOKKEERD` (de RBL/sender-block-tak uit Laag 1, eigenaar MadeFlow). Dit is de enige categorie die we retrien:

`ready_for_pickup` is er op 27 aug 2026 bij gekomen met hetzelfde zelfde-dag-schema als de reminder (`[30, 120, 360]`). Het stond als enige urgente mail buiten het schema, terwijl juist daar de meeste schade zit: komt de afhaalmelding niet aan, dan staat de bestelling klaar en weet de klant het niet. `should_still_send` stopt voor dit type ook bij status `completed` (`STALE_AFTER_STATUS`): tussen de bounce en de volgende poging zitten uren waarin de klant gewoon langskomt, en dan is "je bestelling ligt klaar" verwarrend.

- **NOOIT `ADRES_ONGELDIG`**: het adres is echt fout, opnieuw versturen bouncet weer en is zinloos.
- **NOOIT `COMPLAINED`** (spam-klacht): opnieuw versturen werkt averechts.
- **NOOIT generiek `TIJDELIJK`/`TEMPORARY_FAIL`**: Mailgun retryt 4xx-soft al ongeveer 8u zelf; wij dekken alleen het 550-RBL-gat dat Mailgun als permanent doorgeeft.

De RBL-blokkade heelt vaak binnen uren vanzelf (shared-IP komt van de blocklist af), dus een retry met de juiste timing landt alsnog.

### Mechanisme (ledger + sweep + queue-renderer)

Geen langlopende Celery-countdown (een ETA van uren sneuvelt bij een worker-restart, en workers herstarten bij elke deploy). In plaats daarvan een durable wachtrij:

1. **Ledger**: de webhook schrijft bij een `VERZENDER_GEBLOKKEERD`-bounce een `BounceRetry`-rij (`get_or_create` op `retry_key`) met een `next_attempt_at` en `status=scheduled`. Generiek op `context_ids` (bijvoorbeeld `{"order_id": 42}` of `{"account_id": 7}`), in de vorm van het bestaande `FailedOutboundEmail`.
2. **Sweep**: een cron-command (`*/15`) pakt due rijen (`status=scheduled`, `next_attempt_at <= now`) op en zet ze via de bestaande queue-renderer opnieuw uit. `next_attempt_at` is meteen de durable wachtrij die een deploy overleeft.
3. **Idempotency per poging**: elke retry krijgt een eigen key `{mail_type}:{subject_id}:retry{n}`. De originele verzending claimt een Redis-SETNX-key (24u TTL); hergebruik van die key zou de retry stil laten wegvallen, dus elke poging telt apart.
4. **Resolve / cap**: een `delivered`-event (of een pre-send-check die al een bezorging ziet) zet de rij op `resolved` en stopt de sweep. Boven de cap gaat de rij op `exhausted`.

Fail-closed: ontbrekend account/order/renderer, geen uniek account, of over de cap = niet retrien, de bestaande bounce-alert blijft staan.

### Schema (per type, oplopend)

| mail_type | pogingen | daarna |
|---|---|---|
| `order_confirmation` | +1u, +4u | `exhausted` |
| `order_reminder` | +30min, +2u, +6u | `exhausted` |

`order_confirmation` is eenmalig en high-urgency. `order_reminder` (de klant-ingestelde bestelherinnering op `reminder_days`) mikt op zelfde-dag-herstel: een RBL die binnen uren self-healt laat de reminder vaak nog op de gekozen dag landen. Bij uitgeput géén bakker-push voor de low-urgency reminder (alarm-moeheid); de wekelijkse cron probeert sowieso opnieuw.

### Scope-grens

Alleen **queue-renderbare** mail-types doen mee, want de retry leunt op een renderer in `MAIL_TYPE_REGISTRY` die de mail vers opnieuw opbouwt uit de `context_ids`. `order_confirmation` zit daar al in; `order_reminder` wordt ervoor naar de queue geport (render-kant; de dagelijkse cron blijft op het directe pad).

Buiten scope, blijven alleen-alert: `checkout_reminder` en `payment_reminder` (eenmalige verlaten-mandje/onbetaald-nudges) en andere niet-queue-mails. Lagere service-waarde dan de klant-ingestelde reminder; apart traject als dat nodig blijkt.

### Waar leeft de code

Gebouwd in het traject `autoretry_rbl_bounces` (COMMIT_2 t/m COMMIT_9):

- **Model**: `BounceRetry` (`notifications/models.py`) - de ledger, `retry_key` uniek, indexes `(tenant, status)` + `(status, next_attempt_at)` (de sweep-selector).
- **Service**: `notifications/services/bounce_retry.py` - `is_retryable` + `schedule_bounce_retry` (per-type schema + cap), `resolve_subject` (order_id / account via tenant+email, fail-closed), `handle_bounce_for_retry` (webhook-orchestratie), `resolve_bounce_retry` (delivered -> resolved), `should_still_send` + `build_retry_key` (sweep-guards).
- **Renderer**: `render_order_reminder` in `email_queue/_renderers.py` + registratie in `MAIL_TYPE_REGISTRY` (vers auto-login-token per render).
- **Webhook-bedrading**: `webhook_service.py` (`_create_bounce_alert_inner`) plant de retry vóór de dedup-check; `views.py` lost op bij een `delivered`-event. De alert-copy toont "auto-retry bezig (poging n van N)" zolang er een `SCHEDULED`-rij is, anders het bel-advies.
- **Sweep**: `management/commands/process_bounce_retries.py` (`*/15`-cron, `scripts/crontab` + `architecture_cron.py`) - due rijen -> enqueue met per-poging-idempotency-key.
- **Observability**: `log_activity("bounce_retry_scheduled"/"_exhausted")` + de sender-block-7d-teller in de digest (zie `observability.md`).

## Laag 3: dagelijkse digest

Status: aggregatie + template + command gebouwd in COMMIT_6 (`feat(notifications): dagelijkse mail-digest over alle tenants`). Crontab volgt in COMMIT_7.

**Aggregatie-service**: `notifications/services/mail_digest.py` -> `build_mail_digest(window_hours=24) -> MailDigestData`. Twee queries op `EmailDeliveryLog`:

1. `EmailDeliveryLog.objects.filter(LIVE_FK, created_at__gte=...).values("tenant_id", "tenant__name", "event_type").annotate(Count())` voor de event-type-tellingen.
2. Eén tweede query op alleen `event_type=PERMANENT_FAIL` om in Python via `classify_bounce` te splitsen in `adres_ongeldig` / `verzender_geblokkeerd` / `onbekend`.

Geen per-tenant loop met losse counts (assertNumQueries-test bewaakt dat). Demo + trial-tenants vallen weg via `LIVE_FK` (`platform_admin/services/_filters.py`).

**Probleem-uitlichting**: tenants met `verzender_geblokkeerd > 0` of `onbekend > 0` komen in `problem_tenants` (eigenaar MadeFlow boven; sorted op `(-verzender_geblokkeerd, -onbekend, name)`).

**Koppeling-statusblok**: `build_mail_digest` voegt via `core.services.integration_health.build_integration_health` een `couplings`-veld toe (drie extra bounded queries: Google-configs, accounting-configs, gefaalde-factuur-aggregatie, geen per-tenant loop). Per LIVE-bakker de status van Google Business + boekhouding: gezond (groen) / stuk (rood, met reden) / niet-gekoppeld (grijs). Zie `docs/features/koppeling-status-digest.md`.

**Sterren-blok**: `notifications/services/rating_digest.py` -> `build_rating_digest(window_start) -> RatingDigest | None`, gekoppeld als `MailDigestData.ratings`. Vat de productbeoordelingen (`ProductRating`, de sterren uit de review-mail aan vaste klanten) van de afgelopen 24 uur samen: aantal, gemiddelde, verdeling per sterrental en de negatieve beoordelingen (1 tot en met 3 sterren sinds okt 2026, via de gedeelde `core.constants.BEOORDELING_KLACHT_TOT_STERREN`: dezelfde grens als op de dankpagina en in de klant-tijdlijn) met product en feedbacktekst (ingekort tot 200 tekens). Alleen voor de bakkerij in `settings.DIGEST_RATINGS_TENANT_SLUG` (default leeg; prod en feature zetten hem via secrets en de cron-whitelist): de feedback is klantinhoud en hoort niet van andere bakkerijen in de platformmail. Lege slug = geen blok; nul beoordelingen = een zichtbare regel "geen beoordelingen", zodat een stille dag niet te verwarren is met een kapot blok. Eén query. Tests: `notifications/tests/test_services_rating_digest.py`.

**E-mail-template**: `templates/emails/platform_mail_digest.html`. Format C: bovenaan totalen-strip (verstuurd / bezorgd / problemen), midden uitgelichte probleem-tenants (rood-tinted blok per tenant), onderaan tabel met alle live-tenants. Single-column inline-styles per `docs/reference/email-design-kit.html`. "Alles groen"-variant met groen-tinted blok als `total_problemen == 0`. Titel is "Digest afgelopen X uur"; de mail-content staat onder een "Mail"-kop en daaronder een gelijk-gewogen "Koppelingen"-sectie (of "Geen koppelingen actief.").

**Management-command**: `notifications/management/commands/send_mail_digest.py`.

```bash
python manage.py send_mail_digest                  # nominaal pad
python manage.py send_mail_digest --window-hours 12
python manage.py send_mail_digest --dry-run        # bouwt + print, geen verzending
```

Verstuurt via `send_email` (tenant=None) naar `settings.PLATFORM_DIGEST_EMAIL` (geen ingebakken default; via env/secrets en de cron-whitelist). Altijd versturen, ook bij alles-groen. Lege PLATFORM_DIGEST_EMAIL: korte-cuit (warning), geen crash.

**Tests**: `notifications/tests/test_mail_digest.py` (17 tests) - aggregatie, demo-uitsluiting, classify_bounce-routing, alles-groen-pad, dry-run, window-hours, koppeling-statusblok (groen/rood/grijs + render), exact 5 queries (`test_bounded_queries_no_n_plus_one`).

**Setting**: `PLATFORM_DIGEST_EMAIL` toegevoegd in `bakery_backoffice/settings/base.py` met env-override.

## Productregels in ordermails: stukprijs en regeltotaal

Alle ordermails met productregels (bevestiging afhalen/bezorgen, op rekening, wijziging, annulering, betaalverzoek/-herinnering, betaling mislukt, checkout-herinnering, automatische herhaalbestelling, en de nieuwe-bestelling-mail aan de bakker) delen `templates/emails/components/_product_rows.html`, gevoed door `notifications/context/_helpers.py::_build_order_lines`. Die zet per regel `unit_price` en `line_total` via `_line_display_prices`, altijd in dezelfde btw-stand, bepaald door `orders.services.vat_mode.lines_include_vat` (dezelfde helper als order en factuur, ADR-0006):

- **Consument (incl-stand):** regeltotaal = `line_total_incl_vat` (telt op tot het ordertotaal). Stukprijs = de incl-snapshot `unit_price_incl_vat` (met de bestaande fallback voor oude regels zonder snapshot). Die snapshot is alleen de basisprijs; bij opties of een teksttoeslag is de stukprijs het regeltotaal gedeeld door het aantal, zodat de toeslag erin zit. Voorbeeld: "2 x € 2,00 ... € 4,00".
- **Zakelijk (excl-stand):** stukprijs = `unit_price`, regeltotaal = `total_price`, beide excl btw, gelijk aan de factuurregel. De regels tellen op tot het subtotaal in het totaalblok.

Invariant: stukprijs x aantal = regeltotaal, op de centafronding van het snapshot na. Tot sep 2026 stond de stukprijs excl naast een regeltotaal incl ("2 x € 1,83 ... € 4,00"). Tests: `notifications/tests_mail_line_prices.py` (ook cadeauregel, vrije regel en het querybudget van 1 query voor een consumentenorder).

Opmaak (sinds v2.97.0, 30 sep 2026): drie cellen per regel. Foto, dan de naam met "2 x € 2,00" als grijs subregeltje eronder, dan het regeltotaal in een cel met een vaste `width="64"` als HTML-attribuut. Tot dan stond de stukprijs in een eigen kolom met `white-space: nowrap`. Proton Mail heft `nowrap` op en laat tekst overal afbreken, waardoor op een iPhone "€3,50" als "€3,5 / 0" verscheen. Een breedte als HTML-attribuut laat de sanitizer wel staan. Dezelfde vaste breedte (`width="76"`) staat op de bedragen van de herhaalkaart (`_recurring_card.html`). Test: `test_stukprijs_onder_de_naam_en_vaste_breedte_voor_het_bedrag`.

## Vaste bestelling aangepast (`recurring_schedule_changed`)

Sinds 3 okt 2026 (PLAN_HERHALING_WIJZIGEN_BAKKER). Na elke opslag van een wijziging aan de vaste bestelling zelf (producten, afhaalpunt, ritme, volgende keer) gaat één mail "Je vaste bestelling is aangepast" (beslissing 2a: twee keer opslaan = twee mails). Wijzigt de klant zelf in Mijn herhalingen, dan altijd; wijzigt de bakkerij in de backoffice, dan kiest die (`mail_klant` op `POST /api/order-schedules/<id>/wijzig/`). Klant zonder e-mailadres: geen mail. De losse datum-mail (`_mail_verhuisde_bestelling`) gaat in deze actie niet mee, anders kreeg de klant er twee.

Inhoud volgens de mockup (akkoord van de productowner 3 okt, `docs/mockups/herhaling-bakker-wijzigen-2026-10-02/mail-vaste-bestelling-aangepast_RENDER.png`): kop "Hoi {voornaam}", de zin "Je hebt je vaste bestelling aangepast." of "We hebben je vaste bestelling voor je aangepast.", het blok "Wat er verandert" (oud doorgestreept, pijl, nieuw), een zin over de klaarstaande bestelling (ook al aangepast, blijft zoals hij was, verzet, of bleef op zijn dag), daaronder de hele nieuwe vaste bestelling (`_recurring_card.html` uit `build_schedule_overview`) en de knop "Beheer je herhaling".

Code: wachtrij-stap `recurring_orders/services/vaste_bestelling_mail.py` (`plan_wijzig_mail`, on_commit, idempotency `recurring-schedule-changed:{schedule}:{ActivityLog-id}`); het verschil gaat als ids, aantallen, datums en afhaalpuntnamen mee in `context_ids`, zonder klantgegevens of persoonlijke tekst. Renderer `render_recurring_schedule_changed` in `notifications/email_queue/_renderers_recurring.py` (fail-closed: onbekende herhaling of tenant, of geen veranderingen = `MailgunPermanent`), context `notifications/context/recurring_schedule_changed.py`, template `templates/emails/recurring_schedule_changed.html`. Tests: `recurring_orders/tests_services_vaste_bestelling_mail.py`.

## Reviewverzoek: wie en wanneer (`send_review_requests`)

Dagelijkse cron. Een order krijgt één reviewverzoek (nieuwe klant: Google-link uit `Tenant.google_place_id`, vaste klant: sterren per product), op status `ready_pickup`, `ready_shipping` of `completed`:

- Afhalen: twee dagen na `pickup_date`.
- Per post (`Order.shipping_method` gezet): twee dagen na `delivery_date`, de verzenddag.
- Eigen bezorging (`fulfilment_type` delivery zonder `shipping_method`): nooit. Dat zijn zakelijke klanten (productowner, 3 nov 2026).

Tot 3 nov 2026 viel post buiten de selectie omdat een postorder geen `pickup_date` heeft. Afgemelde klanten en cadeauorders vallen af zoals beschreven in `features/email-voorkeuren.md` en hierboven. Tests: `notifications/tests_review_command.py` (`PostOrderTests`).
