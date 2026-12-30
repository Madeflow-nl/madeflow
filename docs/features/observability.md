# Observability

> Levende feature-doc. Groeit per commit mee met het observability-plan
> (`docs/plans/PLAN_OBSERVABILITY.md`). Stand: COMMIT_8 (hartslag in de digest +
> intraday-alarm 11:00/17:00).

## Waarom

Voordat er 10+ tenants draaien willen we drie vragen altijd kunnen beantwoorden,
in minuten in plaats van uren of nooit:

1. **Welke error zag de klant precies?** Sentry browser-SDK + Session Replay
   (errors-only) op webshop en backoffice.
2. **Waar is het afgelopen uur op geklikt?** PostHog autocapture op de webshop
   (latere fase) + het bestaande `ActivityLog` in de backoffice.
3. **Waar stopten klanten terwijl ze normaal doorklikken?** PostHog-funnels
   (regressie-detectie dezelfde dag) + de intraday-hartslagcheck (latere fase).

Plus: elke fase bewijst zichzelf (brandoefening + dode-man-check), tenant is
overal de rode draad, en de opbrengst is supporttijd van uren naar minuten.

## Lagen

| Laag | Wat | Waar |
|---|---|---|
| Client-fouten (webshop) | bestaande JS-error-beacon (vangnet) + Sentry browser-SDK + replay | `templates/webshop/base.html` (beacon), `templates/webshop/includes/_sentry_sdk.html` (SDK) |
| Client-fouten (backoffice) | Sentry browser-SDK + replay (geen beacon: SDK is enige bron) | `templates/backoffice/includes/_sentry_sdk.html` |
| Server-fouten | Sentry Django-integratie + ruisfilter | `bakery_backoffice/settings/deploy.py`, `core/sentry_filter.py` |
| Config naar de browser | context processor (fail-closed) + `json_script` | `core/context_processors.py` (`observability`) |
| Brandoefening | backend-command + staff-only frontend-trigger | `core/management/commands/obs_fire_drill.py`, backoffice-partial |
| Gedrag/funnels | PostHog (latere fase) | nog niet gebouwd |
| Rode draad | request-id + tenant in elke logregel, Sentry-tag en response-header | `core/request_id.py` |
| Hartslag (digest) | bestelvolume gisteren vs baseline per live tenant | `notifications/services/heartbeat.py` + digest-sectie |
| Sender-block-bounces (digest) | RBL/550-bounces laatste 7d, totaal over live tenants = Mailgun-escalatie-drempel | `notifications/services/mail_digest.py` (`_count_sender_block_7d`) + digest-sectie |
| Bounce-auto-retry | `log_activity("bounce_retry_scheduled"/"_exhausted")` per geplande/uitgeputte retry | `notifications/services/bounce_retry.py` |
| Dode-man / intraday-alarm | latere fase | nog niet gebouwd |

## Observability-contract

Elk signaal dat we toevoegen krijgt hier een rij: welk signaal, via welk kanaal
het ons bereikt, en de runbook-regel die zegt wat we ermee doen. Regel: alles wat
kan wachten gaat naar de dagelijkse digest; alleen "klanten kunnen nu niet
bestellen" mag direct piepen.

**Diagnose per alarm** (5 regels: wat het betekent / eerste check / waar kijken /
wanneer escaleren / wanneer negeren): `docs/runbooks/observability-alarmen.md`. De
alarm-rijen hieronder verwijzen naar hun runbook-sectie.

| Signaal | Kanaal | Runbook-regel |
|---|---|---|
| Webshop-JS-fout bij een klant | Sentry (direct) | Event bevat release + device + gemaskeerde replay; reproduceer met de pagina-URL en de replay. **→ runbook: Sentry-error-piek**. |
| Backoffice-JS-fout | Sentry (direct) | Idem; backoffice heeft geen beacon, dus de SDK is de enige bron. Replay toont de klik-stappen. **→ runbook: Sentry-error-piek**. |
| Shop-beslispunt (reorder-regel weg, geen afhaalpunt, betaal-retry geweigerd, geen payment-record, geen prijs-categorie) | Logs (geen alarm) | Geen piep; bij een supportvraag grep op de lognaam (bv. `reorder_lines_skipped`, `order_landing_no_pickup_locations`, `payment_retry_refused`) + de tenant/request-id om te zien waarom de klant iets niet kon. |
| Customers-beslispunt (`customer_delete_blocked`, `customer_period_filter_fallback`) | Logs (geen alarm) | Grep op de lognaam + tenant/customer-id: waarom een klant niet verwijderd kon worden, of waarom een datumfilter stil terugviel. |
| Onboarding-beslispunt (`onboarding_blocked_no_locations`) | Logs (geen alarm) | Grep op de lognaam + tenant: waar tenants vastlopen in de wizard (bv. geen afhaalpunt → kan niet verder). |
| Bestelvolume-afwijking per tenant | **Direct**: intraday-alarmmail om 11:00/17:00 (alleen-bij-afwijking, max 1x/tenant/dag) + de "Hartslag"-sectie in de ochtend-digest | Bij een alarm-mail of digest-AFWIJKING: check of de bestelknop/checkout van die tenant werkt; vergelijk met de Sentry/JS-fouten van die tenant. "Klanten kunnen nu niet bestellen" = de enige reden om direct te piepen. **→ runbook: Intraday-hartslag**. |
| Factureerbare orders buiten de auto-facturatie | Bel-alert (`billable_stranded`) via wekelijkse cron `check_billable_stranded` (ma 06:30) | Borgt de meta-les "een stille omzetlek had geen alarm": meldt orders die wél in `billable()` zitten maar nooit gefactureerd worden — klant zonder actief facturatie-account (wees) of > 35 dagen blijven hangen. Bij een alert: check of de klant een actief on-account-account heeft, of `tenant.auto_send_invoices`/`auto_send_invoice` uit staat, of een e-mailadres ontbreekt; factureer zo nodig handmatig via "Genereer facturen". Bron: `orders/services/invoice_reconciliation.py` (gevoed door `billable()`). |
| Webshop-klikgedrag + funnel-conversie (anoniem) | PostHog EU (geen alarm) | Geen piep; open in PostHog de funnel "bestellen" of "account aanmaken" om te zien waar klanten afhaken. Cookieloos/anoniem, dus geen per-klant-herleiding; kruis een knik met Sentry + de Hartslag. |
| Welke pagina's zijn opgevraagd | Caddy access-log (JSON, geen alarm) | Geen piep; `docker compose exec caddy cat /var/log/caddy/access.log` op de server, filter op uri/status. Token-paden tonen `[redacted]`. Logs zijn begrensd (rotatie) en herstart-bestendig (volume). |
| Bewaking zelf stil of kapot | Dagelijkse digest, "Bewaking"-sectie (geen aparte mail) | PostHog 24u stil = browser-pipeline mogelijk kapot (check CSP + de Sentry-fouten). Sentry "faalde" = API/token dood, je ziet echte fouten dan ook niet (check `SENTRY_API_TOKEN`). "uit" = geen key, niet te controleren: de banner toont dan oranje "deels uit" (niet groen) zodat een blinde bewaking niet als gezond oogt; piept niet. **→ runbook: Dode-man**. |

## Sentry browser-SDK + Session Replay (COMMIT_1 + COMMIT_2)

- **Vendored v8**, niet v9+: de webshop-baseline is iOS 14.0, en Sentry v9/v10
  vereist iOS Safari 14.4. v8 ondersteunt Safari 12.1+. Bron: docs.sentry.io
  supported-browsers. Bestand: `static/vendor/sentry-8.55.2.replay.min.js` (de
  `bundle.replay.min.js`, errors + replay). Bron-URL:
  `https://browser.sentry-cdn.com/8.55.2/bundle.replay.min.js`. Eén bundle voor
  webshop én backoffice. De browser-baseline opnieuw wegen bij elke SDK-upgrade.
- **Session Replay errors-only**: `replaysSessionSampleRate: 0`,
  `replaysOnErrorSampleRate: 1.0` (alleen sessies met een error worden
  vastgelegd, scheelt quota), `maskAllText` staat default aan zodat er geen
  ingevoerde tekst/PII in de replay komt. Integratie via
  `Sentry.replayIntegration()` in beide partials.
- **Fail-closed**: geen `SENTRY_DSN` (lokaal/dev) of een demo-tenant
  (`tenant.is_demo`) → de partial rendert niets, geen script-tag, geen events.
- **Config** loopt via de context processor `observability` (`core/context_processors.py`)
  en `json_script`; nooit via `request.GET/POST`. De browser-DSN is by-design
  publiek (write-only ingest key, rate-limited) — dezelfde DSN als de backend.
- **`release` + `environment`**: gelijk aan de backend (`RELEASE_ID`, `SENTRY_ENV`),
  zodat een browser-event en een server-event op dezelfde versie te koppelen zijn.
- **Geheimen-scrub** (sinds spec 40, 26 sep 2026): beide snippets gebruiken
  `static/js/telemetry-scrub.js` (ES5, geen lookbehind), zelfde lijsten en uitkomst als
  `scrub_token_text` op de server (pariteitstest in `core.tests_telemetry_scrub`). Het hele
  event gaat erdoor in `beforeSend`, elke breadcrumb in `beforeBreadcrumb`, replay-events
  (`urls`, request) via `Sentry.addEventProcessor` en replay-custom-events (navigatie- en
  netwerkspans) via `beforeAddRecordingEvent`. Die laatste is nodig: de navigation-timing
  onthoudt de oorspronkelijke URL mét `#cadeau=`, ook nadat `gift-link.js` het fragment wist.
  Op een pagina met een token in pad of DOM (tokenprefixen en alles onder `/cadeau/`) start
  **geen replay**: formulier-actions en links dragen daar het token en replay maskeert geen
  attributen, en de replay-meta (`href`) gaat door geen enkele hook. Scrubber ontbreekt of
  crasht: Sentry start niet resp. het event gaat niet weg (fail-closed; de webshop-beacon
  blijft). De webshop-snippet miste tot spec 40 `/vaste-bestelling/activeren/` en
  `/account/wachtwoord-instellen/`, de backoffice-snippet ook de cadeaupaden; nu één lijst.
- **CSP**: `connect-src` krijgt de Sentry DE-ingest-host erbij, afgeleid uit
  de `SENTRY_DSN` op de server (`bakery_backoffice/settings/deploy.py`). Geen nieuwe
  `script-src`-host: de bundle wordt lokaal (`'self'`) geserveerd. Session Replay spawnt
  een `blob:`-Web-Worker → CSP heeft `worker-src 'self' blob:` nodig (brandoefening 2026-06-13).
- **Naast de beacon op de webshop, niet in plaats van**: de bestaande beacon
  (`templates/webshop/base.html`) blijft als vangnet voor fouten vóór de SDK-init
  (de SDK init op `DOMContentLoaded`, de beacon draait al bij parse). De backoffice
  heeft geen beacon; daar is de SDK de enige bron. Dubbele melding is acceptabel,
  stilte niet.

## Brandoefening (de keten bewijzen)

Doel: aantonen dat een fout echt in Sentry landt, mét release en replay, en dat
de CSP-wijziging niets breekt. Vereist eenmalig: in Sentry project-settings
**"Session Replay enabled"** aanzetten (handeling van de productowner).

1. **Backend**: `python manage.py obs_fire_drill` (op de feature-server, in de
   web-container). Gooit een `RuntimeError` met marker `OBS_FIRE_DRILL`, captured
   via `sentry_sdk.capture_exception()` + `flush()`. Zonder `SENTRY_DSN` is het een
   no-op met melding (faalt niet). Verwacht: één error-event in Sentry met de
   marker en de juiste `release`.
2. **Frontend**: log in als staff in de backoffice en open een pagina met
   `?obs_test=1` (bv. het dashboard). Dat gooit een uncaught `OBS_FIRE_DRILL`
   JS-fout. Verwacht: een error-event mét gemaskeerde replay. **Niet-staff of
   zonder DSN: geen trigger** (drievoudige gate `sentry_config` + `staff_level` +
   `obs_test=1`).
3. **Regressie-check**: doe een echte pageload op de feature-server en controleer
   dat er **nul nieuwe `/csp-report/`-meldingen** binnenkomen (CSP klopt).
4. **Beacon-check**: de bestaande webshop-beacon-tests blijven groen
   (`api.tests.test_webshop_js_errors`); de beacon en de SDK bijten elkaar niet.

## PostHog autocapture op de webshop (COMMIT_9)

Anonieme autocapture: elke klik en pageview op de webshop wordt vastgelegd zonder
per-knop-code, zodat we funnels kunnen bouwen (waar haken klanten af?) zonder de
shop-templates vol te zetten met tracking-calls.

- **Vendored, self-contained**: `static/vendor/posthog-1.386.6.array.full.no-external.min.js`
  (de `array.full.no-external` build, posthog-js 1.386.6). "no-external" = de bundle
  laadt zelf geen remote sub-scripts, dus alleen `connect-src` nodig, **geen nieuwe
  script-src-host** (zelfde lijn als de Sentry-bundle). De hoofdbuild is ES6 → draait op
  de iOS 14-baseline. Bron-URL: `https://unpkg.com/posthog-js@1.386.6/dist/array.full.no-external.js`.
- **Anoniem, geen blijvende cookie**: `persistence: "sessionStorage"` (geen cookie, geen
  localStorage; de distinct-id leeft per browser-tab-sessie en wordt gewist bij tab-sluiten)
  en **geen `identify`** (events koppelen niet aan een persoon). Bewust sessionStorage i.p.v.
  `memory`: met memory was elke paginalading een nieuwe bezoeker (bewezen: 148 pageviews =
  148 users), waardoor multi-page funnels nooit converteren; sessionStorage telt één
  winkel-sessie als één bezoeker zodat de funnels werken. Consent: anonieme first-party
  analytics, session-scoped - geen banner, juridische afweging vastgelegd in de vault.
- **Tenant-super-property**: `posthog.register({tenant: <slug>})` zet de bakkerij-slug
  (de business-dimensie, geen klantgegeven dus geen `identify`/PII) op elke event, zodat
  je in PostHog de funnels **per bakkerij** kunt splitsen ("breakdown by tenant"). De slug
  komt mee via `posthog_config` uit de context processor.
- **Autocapture aan**, `capture_pageview: true` (nodig voor de page-funnels);
  **session-recording uit** (`disable_session_recording: true`, Sentry doet replay) en
  **surveys uit**.
- **Geen PII**: PostHog legt by-default geen input-waarden vast (alleen dat-er-geklikt-is
  + element-metadata). Sinds spec 40 gaat het hele event door `before_send` met
  `static/js/telemetry-scrub.js`: properties, `$set`/`$set_once` (`$initial_*`), `$elements`
  en `$elements_chain` (autocapture-`href`/`action`), `$el_text`. Scrub kapot of ontbreekt:
  event weg resp. PostHog start niet. **`advanced_disable_flags: true`**: we gebruiken geen
  feature flags en de `/flags`-call stuurt `$initial_current_url`/`$initial_referrer` rauw
  mee als person_properties, buiten `before_send` om (gevonden met de browserproef).
- **Cadeaulink vóór alles weg**: `static/js/webshop/gift-link.js` staat synchroon bovenin
  `templates/webshop/base.html`, leest `#cadeau=...` (en sinds v2.98.0 `#bevestig=...` op de
  bedankpagina `/cadeau/aangemeld/`) en haalt het uit de adresbalk vóór de
  beacon, Sentry en PostHog laden. De scrub hierboven is het vangnet. Bewijs:
  `tests-browser/unit/gift-privacy.spec.js` draait de echte vendored bundles en snippets,
  vangt het verkeer naar beide ingest-hosts af, pakt het uit (envelope, replay-deflate,
  gzip) en vindt geen canarytoken of -code in pageview, autocapture, error, breadcrumbs,
  referrer en replay; gewone klikken houden hun tekst (Chromium en WebKit, mutatiegetoetst).
- **Fail-closed**: geen `POSTHOG_KEY` (lokaal/dev) of een demo-tenant → de partial rendert
  niets. Eén PostHog-project (EU Cloud) voor alle live tenants, net als één Sentry-project;
  de key is een publieke ingest-key.
- **Config** via dezelfde context processor `observability` (key `posthog_config`) +
  `json_script`; nooit via `request.GET/POST`. Partial:
  `templates/webshop/includes/_posthog_snippet.html`.
- **CSP**: `connect-src` krijgt TWEE PostHog-hosts erbij (afgeleid uit `POSTHOG_HOST` in
  `deploy.py`, fail-closed op `POSTHOG_KEY`): `eu.i.posthog.com` (events/ingest) EN
  `eu-assets.i.posthog.com` (project-config `/array/<key>/config`). De no-external-bundle
  laadt geen JS-chunks remote, maar haalt nog wél de config van de asset-host - vandaar
  beide hosts (brandoefening 2026-06-13). Geen nieuwe `script-src`-host.
- **Alleen de webshop**: geen PostHog op de backoffice of de kassa (die zijn intern;
  Sentry + de audit-trail dekken daar het gedrag).

### Funnels (gedefinieerd in de PostHog-UI, geen code)

Twee funnels, beide op pageview-/autocapture-events. "Normaal" = de baseline die we na
een paar dagen live verkeer aflezen; een plotselinge knik in een stap = onderzoeken.

1. **Bestellen**: winkelwagen → gegevens/checkout → bevestiging. Een knik in "gegevens →
   bevestiging" wijst op een afreken-/betaalprobleem (kruis met Sentry + de Hartslag).
2. **Account aanmaken**: registratie-pagina → account aangemaakt. Een knik wijst op een
   formulier-/validatieprobleem.

### Brandoefening fase 3 (PostHog bewijzen)

Op de feature-server (handeling van de productowner): klik een testbestelling door, wijs in PostHog EU
het event-spoor + de funnel-stap aan, en controleer **nul nieuwe `/csp-report/`-meldingen**
(de CSP klopt voor de PostHog-host). Steekproef een event-payload: geen e-mail/naam/adres
uit een formulierveld zichtbaar (input-masking werkt).

## Rode draad: request-id + tenant (COMMIT_3)

`core/request_id.py` zet per HTTP-request een uuid op `request.request_id`, in twee
ContextVars, als Sentry-tags (`tenant`, `request_id`) en als response-header
`X-Request-ID`. `RequestIdMiddleware` staat direct na `TenantRoutingMiddleware`
(die zet `request.tenant`). `RequestIdFilter` injecteert beide velden in elke
logregel (deploy: JSON-formatter met `request_id` + `tenant` als kolommen).

- **Geen tenant** (landing, `/healthz/`): tag/veld is `"unknown"`, geen crash.
- **Client-`X-Request-ID` wordt genegeerd**: een eigen uuid wint altijd (geen
  log-injectie via untrusted input).

**Niet verwarren met** de payload-level `request_id` in orders
(`orders/views/order_api.py`, `orders/services/order_edit.py`,
`remarks_edit.py`): dat is een idempotency-sleutel bij order-edits, een ander
concept met dezelfde naam. De rode draad hier is transport-level, per HTTP-request.

## Correlation-id buiten een request (COMMIT_4)

Werk dat NIET uit een HTTP-request komt krijgt via `correlation_scope(prefix)`
(`core/request_id.py`) een eigen id in de logregels, zodat ook een nachtelijke run
een keten is.

- **Cron**: alle cron-jobs lopen via `scripts/run_cron_command.sh` → het
  `run_cron`-management-command, dat het echte command in `correlation_scope("cron")`
  draait. Elke cron-logregel draagt daardoor een `cron-<uuid>`. Opties (zoals
  `--max-age-hours 2`) worden 1-op-1 doorgegeven; exit-codes blijven gelijk.
- **Webhooks + in-request mail blijven onaangeraakt**: de Mollie-webhook
  (`payments/views_invoice_webhook.py`, `payments/services.py::process_webhook`) is
  zelf een HTTP-request en krijgt dus al een `request_id` van de middleware. De
  betaal-mail wordt in diezelfde request verstuurd (OrderStatusService-side-effect),
  en de mail-routes loggen al rond `msg.send()` (`notifications/services/__init__.py`
  `email_sent`). Die keten deelt dus al één id - geen extra code nodig.
- **Geneste scopes**: de binnenste wint, de buitenste wordt bij exit hersteld.

### Keten terugvolgen (recept)

1. **In-request keten** (klik → betaling → webhook → order-status → mail): alles
   binnen één Mollie-webhook-request deelt één `request_id`. Zoek in Sentry op
   `request_id:<uuid>` of in de logs op die uuid en je ziet de hele keten.
2. **Cron-run**: zoek op `cron-<uuid>` voor alle logregels van één nachtelijke run.
3. **Sentry**: filter de issue-lijst op tag `tenant:<slug>` of zoek op
   `request_id:<uuid>`/`cron-<uuid>`.
4. **Docker-logs** (deploy, JSON): `docker logs <container> | grep '<uuid>'` voor de
   hele keten, of `grep '"tenant": "<slug>"'` voor alles van een tenant. De
   `X-Request-ID` response-header geeft je de uuid die de klant zag.

## Audit-trail (log_activity) (COMMIT_6b)

Naast de info-logs (hierboven) schrijven betekenisvolle gebruikersacties een
`ActivityLog` via `log_activity()` (`core/services/activity_log.py`). Dat voedt het
**support-snapshot** (`build_support_snapshot`): wie deed wat, wanneer, bij welke
tenant. Geen PII in `target_label` (klant-naam mag, geen mailadres/notitie-inhoud).

- **Customers (COMMIT_6b)**: `customer_account_created`, `customer_account_activated`/
  `_deactivated`, `customer_category_changed` (met `changes` old/new), `customer_created`.
  (`customer_edited`, `customer_deleted`, `customer_archive_api` hadden dit al.)
- **Onboarding (COMMIT_6c)**: `onboarding_completed`, `location_added`/`_updated`/
  `_deleted`/`_deactivated`, `price_category_created`/`_deleted`, `product_created`,
  `product_activated`/`_deactivated`, `tenant_business_updated`, `tenant_branding_updated`,
  `tenant_ordering_updated`.
- **Demo-brug**: `demo_invite_sent` (bij het versturen van een demo-uitnodiging via
  `send_demo_invite`; voedt de demo-meter, zie `docs/features/demo-brug.md`).
- **Productie-cap**: `capacity_limit_updated` (een limiet gewijzigd) en
  `capacity_override_used` (een nieuwe order bewust bóven de cap aangemaakt vanuit
  de backoffice, `log_capacity_override` in `orders/services/order_create.py`).
  `changes` bevat per product gevraagd/beschikbaar/datum, zodat achteraf te zien is
  hoeveel extra werk er die dag is ingepland en door wie. Zie
  `docs/features/voorraadlimiet-per-periode.md`.
- **Overige apps + fijnmazige edits**: bewust later, als bredere sweep (Notion 37d810d2).

## Mislukte bestelpogingen (plan klant-tijdlijn, 2026-10)

Een geweigerde webshop-bestelling liet tot oktober 2026 niets per klant achter (Boerderij De Wilg,
5 okt: de reden stond alleen in de app-log, die bij elke deploy verdwijnt). Nu legt
`log_bestelpoging()` (`orders/services/bestelpoging_log.py`) elke weigering vast als
`ActivityLog`, zodat de klant-tijdlijn (`docs/features/klantprofiel.md`, sectie Tijdlijn)
en de lijst Mislukte bestelpogingen hem tonen.

- **Acties**: `bestelpoging_geweigerd` met `target_type="customer"` (bekende klant van deze
  tenant) of `target_type="bestelpoging"` zonder target (gast); `bestelpoging_bot` als kale
  teller. Reden-codes: `botcontrole`, `validatie`, `capaciteit`, `dag_niet_mogelijk`,
  `tijdslot_vol`, `overig`. `changes` bevat reden, de foutzin die de klant zag, e-mail,
  naam, telefoon, afhalen/bezorgen, datum, de regels (product-id + aantal) en een geschat
  bedrag (`bedrag`, `bedrag_incl_btw`).
- **Botfilter** (eis van de productowner 6 okt): een bekende klant (ingelogd account of e-mailadres van een
  klant binnen de tenant) wordt altijd vastgelegd. Een gast alleen als de serializer de
  invoer goedkeurde, het verzoek van de eigen webshop-pagina komt (`Origin` of `Referer` =
  shop-host) en de user-agent geen script of crawler is (`core/bot_user_agent.py`). De rest wordt alleen geteld
  (`bestelpoging_bot`, alleen de reden-code). Het plan noemde "bestaande sessie" als signaal,
  maar een gast zonder account heeft op de checkout geen sessie; vandaar de herkomst-check.
- **Fail-open**: loggen mag de checkout nooit breken; een fout wordt een `logger.warning`.
- **Begrensd**: een poging bewaart hooguit 50 regels (`aantal_producten` telt alles) en een
  foutzin van hooguit 300 tekens, zodat een script met een enorm mandje geen rij van
  megabytes achterlaat die een jaar blijft staan.
- **Privacy**: geen IP-adres of user-agent (`log_activity` krijgt geen request), mailadres
  alleen in `changes`, niet in `target_label`. Het e-mailadres van een gast die niet bestelde
  blijft net als de rest van het activiteitenlog 12 maanden bewaard.
- **Checkout-weigerpunten** (`api/views/webshop_order.py`): serializer-fout via
  `log_afgekeurde_invoer` (`validatie`; de serializer bevat ook bedrijfsregels zoals een vol
  tijdsblok, dus een bekende klant wordt herkend op het gevalideerde e-mailadres en krijgt de
  eerste foutzin mee, zonder mandje; een onbekende afzender telt alleen als bot; de adresvraag
  bij verzenden per post, `adres_voorstel`, is een vraag en wordt niet vastgelegd), Turnstile-403
  (`botcontrole`), `CheckoutValidationError` bij replay en plaatsen (`validatie`),
  `SlotFullError` (`tijdslot_vol`), `CapacityError` (`capaciteit`), overige
  `ValueError`/`ValidationError` (`validatie`). Statuscodes en bodies zijn ongewijzigd. Een
  geslaagde bestelling of een idempotency-replay legt niets vast. Een stille Turnstile-
  herkansing levert eerst een `botcontrole`-rij en daarna mogelijk een order; dat is juist.
- **Lijst Mislukte bestelpogingen** (`/orders/mislukte-pogingen/`, menu-item onder Bestellingen):
  `orders/services/mislukte_pogingen.py` toont per poging naam of e-mail, "Bekende klant" of
  "Nieuwe gast", tijd en mandje, de reden in gewone taal (bij validatie of capaciteit de
  foutzin die de klant zag), en links Toon producten / Mail klant / Bel klant / Tijdlijn.
  "Daarna alsnog besteld" (gedimd) als binnen een uur een order met hetzelfde e-mailadres
  volgde, binnen dezelfde tenant, die niet geannuleerd of mislukt is. Het menu-item staat
  er vanaf de rol medewerker, net als de toegang tot de pagina. Periode Vandaag / Deze week (vanaf maandag) / Alles,
  hooguit 100 pogingen, onderaan "{n} pogingen van bots niet getoond.". Hooguit vijf queries
  (test). Bedrag: bij het vastleggen schat `_geschat_bedrag` het mandje ("Samen ca. € 377,75.";
  basisprijs in de klantgroep van de bekende klant, anders de standaardgroep; incl. btw als die
  groep dat toont; opties, korting en verzendkosten niet). Pogingen van vóór 7 okt 2026 hebben
  geen bedrag.
- **E2E feature-server (7 okt 2026)**: drie bestellingen zonder botcontrole-token op
  `testbakker-feature` (gast met browser-herkomst, bekende klant 45, kaal script) gaven elk
  dezelfde 403 als voorheen; vastgelegd als gast-poging, poging op klant 45 en bot-teller,
  zonder IP; lijst en tijdlijn toonden ze met reden, mandje en "Samen ca. € 20,00".
- **Diep zoeken (runbook)**: de tijdlijn dekt de dagelijkse vraag. Voor wat er niet in staat
  (klikpad, statuscodes per IP) blijft de Caddy-access-log het vangnet:
  `docker exec bakery-platform-caddy-1 ls /var/log/caddy/`, daarna zie "Recept: een request
  terugvinden" hieronder.

## Hartslag (dagelijkse digest) (COMMIT_7)

`notifications/services/heartbeat.py` (`build_heartbeat`) vergelijkt per live tenant
het aantal GISTEREN aangemaakte orders met de **baseline** = mediaan van dezelfde
weekdag de 4 voorgaande weken. Eén aggregatie-query over alle live tenants (Tenant +
5 voorwaardelijke Counts, geen per-tenant loop). De digest (`platform_mail_digest.html`,
sectie "Hartslag" bovenaan) toont drie states:

- **AFWIJKING** (rood, bovenaan): gisteren < 30% van de baseline EN baseline ≥ 5
  orders/dag → "AFWIJKING - {tenant}: {x} bestellingen gisteren, normaal ~{y}".
- **normaal**: compacte regel "{n} tenants draaiden normaal" / groen blok als er geen
  enkele afwijking is.
- **nog geen baseline**: tenant jonger dan 4 weken → geen alarm.

**Sluitingen/vakanties**: gisteren een aangekondigde sluiting (`blocked_dates_for`) →
geen alarm; een weekdag waarop altijd dicht → baseline ~0 < drempel → piept nooit; een
losse feestdag in de baseline → de mediaan negeert die uitschieter. Drempels staan als
constanten in `heartbeat.py` (`DEVIATION_FACTOR`, `MIN_BASELINE`).

### Intraday-alarm (COMMIT_8)

`check_tenant_heartbeat` (cron 11:00 + 17:00 via `run_cron_command.sh`) hergebruikt
`build_heartbeat` met `reference_date=vandaag` + `as_of=nu` → een **dagdeel-baseline**
(vandaag-tot-nu vs zelfde tijd op de 4 vorige zelfde-weekdagen), zodat een rustige
ochtend geen vals alarm is. Mailt **alleen bij een afwijking** naar `PLATFORM_DIGEST_EMAIL`
(template `emails/heartbeat_alarm.html`), **max 1x per tenant per dag** via het
`HeartbeatAlarm`-dedup-ledger (race-veilig `get_or_create`; bij mailfout worden de net-
gemaakte markers teruggedraaid zodat de 17:00-run hertryt). Mailfout → non-zero exit
(cron-faal-hook). Demo-tenants vallen weg via `LIVE_Q`.

## Access-logs + log-rotatie (COMMIT_10, INFRA)

"Welke pagina's zijn opgevraagd" wordt beantwoordbaar, en geen enkel log kan de schijf
volzetten. Pure infra (Caddyfile + `docker-compose*.yml`), losgekoppeld van feature-code.

- **Caddy access-logs (JSON)**: de `:80`-site in `Caddyfile` schrijft elke request als
  JSON naar `/var/log/caddy/access.log`, in een eigen volume (`caddy_logs` /
  `staging_caddy_logs`) zodat het log een container-herstart overleeft. Begrensde rotatie:
  `roll_size 10MiB`, `roll_keep 5`, `roll_keep_for 90d`.
- **Token-redactie in URI, Referer en Location**: de Caddy-log-`format filter` draait
  `multi_regexp` op `request>uri`, `request>headers>Referer` en `resp_headers>Location`.
  Regel 1: de token-dragende prefixes van `core/sentry_filter.py` (`/account/auto-login/`,
  `/account/mail/afmelden/`, `/account/herinnering/`, `/account/wachtwoord-instellen/`: pad
  weg, query blijft; `/vaste-bestelling/activeren/`, `/cadeau/bevestigen/`,
  `/cadeau/doorgeven/`: alles na de prefix weg). Regel 2: dezelfde paden URL-gecodeerd in een
  query (`?next=%2Fcadeau%2Fbevestigen%2F...`). Regel 3: querywaarden van `SECRET_PARAMS`
  (`gift_code`, `token`, ...). Op Location ook `#cadeau=`: de oude cadeaulink redirect naar
  `/bestellen/start/#cadeau=<token>&bevestig=<token>` en Caddy logt response-headers.
  `/account/wachtwoord-instellen/` ontbrak tot spec 39 in Caddy. Bewijs:
  `tests.test_gift_gateway_config` (pariteit met de serverlijsten, mutatiegetoetst) en een
  lokale run van de echte Caddyfile in `caddy:2-alpine` (2.11.3) met een nep-upstream
  `web:8000`: 9 verzoeken met canary in pad, gecodeerde query, querywaarde, Referer en
  redirect-Location, nul canary in `access.log` (26 sep 2026).
  BakteamROOD okt 2026 (BTR-2026-0103) vulde de lijst aan met 16 routes die een geheim in
  het pad dragen maar ontbraken: `/account/inloglink|activeren|aanmaken/`, `/demo-login/`,
  `/onderteken/`, `/ophaalpunt/bedankt/`, `/betaling/terug|mislukt|opnieuw/`,
  `/bevestiging/` (volgtoken verloopt nooit), `/betaal/f/`, `/herhaling/bevestigen|bevestigd/`,
  `/api/open-order/`, kassa `/wachtwoord-instellen/` en `/betaald/`. Python
  (`_TOKEN_URL_PREFIXES`) is de bron; `telemetry-scrub.js` en de Caddyfile volgen, bewaakt door
  de pariteitstests. Op deze pagina's start ook Session Replay niet meer (`isTokenPage`).
  Ook niet op backofficepagina's met klantgegevens in attributen (`mailto:`, `tel:`), die Replay
  niet maskeert: `/customers/`, `/klanten/accounts/` en `/orders/mislukte-pogingen/`
  (`isPiiPage`, BakteamROOD okt 2026 B4, besluit van de productowner 4b).
  `/api/orders/<tracking_token>/` (status- en checkout-API, door de statuspagina zelf
  aangeroepen) staat in `_TEXT_ONLY_TOKEN_PREFIXES`: geredigeerd in tekst, logs, Caddy en
  browser (`REDACTED_TOKEN_PREFIXES`), maar niet als geheim pad, zodat Sentry daar de
  frame-vars houdt voor checkoutfouten (koude blik 22 okt). De Caddyfile-wijziging gaat pas
  live bij een deploy.
- **Serverlogs**: `core/log_redaction.py::TokenRedactionFilter` hangt aan de stdout-handlers
  in `bakery_backoffice/settings/deploy.py` en gebruikt dezelfde prefixes (via
  `scrub_token_text` uit `core/sentry_filter.py`). Dekt `django.request`-regels, de
  gunicorn-accesslog en `page_url`/`document_uri` van js-error- en CSP-rapporten. De
  gunicorn-accesslog loopt sinds v2.92.0 via Django-logging (handler `gunicorn_access`),
  zelfde regelvorm. Fail-open: een fout in de filter laat de regel ongewijzigd door. Sinds
  spec 39 (26 sep 2026) scrubt `scrub_token_text` ook URL-gecodeerde tokenpaden
  (`?next=%2Fcadeau%2F...`), querywaarden van `SECRET_PARAMS` (`gift_code`, `token`, ...),
  een cadeaucode in het uitgifteformaat (`<PREFIX>-XXXX-XXXX`, alleen hoofdletters: kleine
  letters zouden productslugs als `spelt-mega-hart` vals raken) en de handtekening in een
  `BadSignature`-tekst; exceptionteksten in een traceback gaan mee.
- **Sentry-server** (`core/sentry_filter.py`): naast url en Referer gaat het hele event door
  dezelfde scrub (exceptiontekst, logentry incl. params, extra, contexts, breadcrumbs,
  `query_string`); sleutels als `gift_code`/`gift_token`/`token` worden `[redacted]`. Raakt
  een event een `gifts.`-frame of een tokenpad, dan vallen **alle frame-vars** weg (ook
  `django.core.signing`, waar het ruwe token lokaal staat); gewone fouten houden hun
  frame-vars. De ruisfilter blijft fail-open; crasht de geheimenscrub, dan gaan request,
  breadcrumbs, extra, logentry, contexts en frame-vars eruit en blijft de fout zelf.
  Bewijs: `core.tests_gift_token_redaction` (canary per mechanisme, mutatiegetoetst).
  Sinds okt 2026 (koude blik BakteamROOD golf A) is elke waarde in `request.query_string`
  `[redacted]` en blijven alleen de parameternamen: een zoekterm in `customer_search`
  (`?q=jan%40x.nl`, een naam) is klantdata die de e-mailscrub niet herkent. Een kale waarde
  zonder `=` en een niet-tekst query_string gaan ook weg. Bewijs: `core.tests_sentry_pii.QueryStringTests`.
  Alleen de server: de browser-Sentry in de backoffice legt een fetch naar
  `/customers/api/search/?q=...` nog met volle URL vast in breadcrumbs (en Replay op
  `/orders/create/`); `telemetry-scrub.js` haalt daar geen gewone querywaarden of
  e-mailadressen uit. Open punt in de vault.
- **Docker json-file-rotatie**: elke service in prod en staging krijgt via de
  `x-logging`-anchor `max-size: 10m` + `max-file: 5` op de json-file-driver (default =
  ongelimiteerd). Begrenst de stdout/stderr-logs per container.

### Recept: een request terugvinden

Op de server: `docker compose exec caddy cat /var/log/caddy/access.log` (of het
`caddy_logs`-volume), filter op `request>uri` / `status` / `request>headers>X-Forwarded-For`.
Container-stdout per service: `docker compose logs <service>` (begrensd door de rotatie).

### Lokaal bewijs (2026-06-13, vóór commit)

Caddy standalone gedraaid met de echte Caddyfile + log-volume + `--log-opt
max-size=10m/max-file=5`. Bewezen: (1) requests landen als JSON in `access.log`; (2) de drie
token-paden loggen `[redacted]` met **nul** ruwe-token-lekken; (3) na `docker restart`
blijven de regels staan en een nieuwe request wordt aangevuld (volume-persistentie);
(4) `docker inspect` toont `{"Type":"json-file","Config":{"max-file":"5","max-size":"10m"}}`.

### Brandoefening fase 4 (deel 1)

Op de feature-server na deploy-test (handeling van de productowner): doe een echte pageload, vind 'm terug
in `access.log`, bevestig dat een magic-link-URL `[redacted]` toont, herstart de caddy-
container en check dat het log blijft. **Test voor deploy**: deze commit nooit met feature-
code bundelen, en niet deployen zonder de productowner.

## Dode-man-check: bewaking die zichzelf bewaakt (COMMIT_11)

Een stilletjes kapotte bewaking is gevaarlijker dan geen. De dagelijkse digest krijgt een
"Bewaking"-sectie die per bron een staat toont; alleen een echte afwijking valt op, er gaat
geen aparte mail uit (alert-discipline).

De banner-kleur volgt de zwakste bron: groen ("gezond") **alleen** als álle bronnen `ok`
zijn; staat er een op `stil`/`faalde` dan rood (alarm); staat er een op `uit` (niet te
controleren, geen key) dan oranje "deels uit - N bron niet controleerbaar" i.p.v. groen. Zo
oogt een blinde bewaking nooit als gezond (fail-open vermijden), terwijl `uit` niet-pagend
blijft. Het grijze zelftest-regeltje eronder toont per bron altijd de rauwe staat + detail.

- **PostHog is de kanarie** (`check_posthog_alive`, `core/services/monitoring/posthog.py`).
  Autocapture vuurt op elke paginaweergave, dus 24u stilte op een live site = de
  browser-pipeline is kapot (bv. een CSP-regressie) - en datzelfde zou ook de Sentry-SDK
  raken. De check leest het laatste-event-tijdstip via het PostHog query-endpoint
  (`SELECT max(timestamp) FROM events`) met een **personal API key** (`phx_`, read-scope),
  los van de publieke ingest-key. States: **ok** (<24u) / **stil** (>=24u of geen events,
  melding) / **faalde** (API-fout, fail-closed) / **uit** (geen key, neutrale regel). Een
  leeg project geeft via `max(timestamp)` de epoch-default (1970) terug i.p.v. niets; dat
  wordt als "geen events" behandeld (niet als een event van 50+ jaar geleden).
- **Sentry is errors-only** (`check_sentry_alive`, `core/services/monitoring/sentry.py`),
  dus "geen events 24u" is NORMAAL (een rustige dag = geen fouten). Daarom alarmeren we daar
  niet op stilte, maar op **bereikbaarheid**: API bereikbaar = **ok**, API-fout/token dood =
  **faalde** (dan zie je echte fouten ook niet). Hergebruikt `get_sentry_issues` (incl. cache).
- **Fail-closed, crasht nooit**: korte timeout, elke fout wordt een `faalde`-regel; de
  digest-opbouw gaat altijd door. Het zijn externe API-calls, dus **geen** invloed op het
  query-budget van de digest (`test_mail_digest.py::assertNumQueries`).
- **Config** (deploy-settings, fail-closed): `POSTHOG_PERSONAL_API_KEY` (geheim),
  `POSTHOG_PROJECT_ID`, `POSTHOG_API_HOST` (default `eu.posthog.com`, de read-host, NIET de
  ingest-host). Leeg = de check staat "uit".

### Brandoefening fase 4 (deel 2)

Op de feature-server (handeling van de productowner): simuleer een dag-oude stilte (of wacht op echte
data) en draai de digest; zie de "Bewaking"-regel. Verifieer dat een API-storing (verkeerde
token) een `faalde`-regel geeft zonder de digest te breken. De `phx_`-key + project-id in
`.env` zetten = de productowner/rood.

## Privacy + retentie + release-markers (COMMIT_12)

- **Privacy-A4**: `docs/reference/PRIVACY_OBSERVABILITY.md` - wat we verzamelen (Sentry/PostHog
  EU, ActivityLog 12 mnd, access-logs zonder tokens), wat bewust niet, bewaartermijnen,
  verwerkers. Verkoopargument + naslag bij een privacyvraag.
- **Webshop-privacyverklaring**: `DEFAULT_PRIVACY` (`shop/defaults.py`) noemt Sentry + PostHog
  onder "Diensten van derden" + een alinea "Statistiek en foutopsporing" (anoniem, cookieloos).
  Let op: tenants met een eigen privacytekst (`tenant.legal_privacy_content`) krijgen dit niet
  automatisch; de A4 is de canonieke MadeFlow-bron.
- **ActivityLog-retentie 12 maanden**: `cleanup_old_activity_logs` (`core/management/commands/`).
  Default **dry-run** (telt + rapporteert); `--apply` verwijdert batchgewijs (geen lange lock).
  Termijn = 365 dagen (besluit van de productowner 2026-06-12). Logt via de structured logger (platform-brede
  cron, geen `log_activity` want dat is tenant-scoped). **AuditLog blijft onbeperkt** (financiele
  trail). Maandelijkse cron-regel (`scripts/crontab`, 1e van de maand 03:30, met `--apply`).
- **Release-markers (recept, geen deploy-script-wijziging)**: zet bij elke deploy een PostHog-
  annotation met de `RELEASE_ID` (env-var, zie `deploy.py`), zodat een knik in een funnel of
  een foutpiek aan een release te koppelen is. Handmatig in de PostHog-UI (Annotations -> add,
  datum = deploy-moment, tekst = `RELEASE_ID`), of als optionele curl-hook in het deploy-pad
  met de personal API key. De deploy-scripts zelf blijven ongewijzigd (infra-grens).
- **Geen klantgegevens in serverevents (BakteamROOD okt 2026, B4)**: `sentry_sdk.init` staat op
  `include_local_variables=False` (`deploy.py`): stackframes dragen geen lokale variabelen meer,
  dus geen namen, e-mails of adressen. De frame-vars-logica in `core/sentry_filter.py` blijft als
  vangnet staan voor als iemand dat ooit terugzet. Daarnaast vervangt `before_send` elk
  e-mailadres in vrije tekst (logregel, exceptiontekst, extra) door `[e-mail]`, centraal in
  `_scrub_deep`, zodat een f-string-log met exceptietekst geen adres meer lekt. Tests:
  `core/tests_sentry_pii.py`.

## Alarm-runbook + support-snapshot met Sentry (COMMIT_13)

- **Runbook** `docs/runbooks/observability-alarmen.md`: per alarmtype (Sentry-error-piek,
  intraday-hartslag, dode-man, CSP-rapporten, backup/cron) vijf vaste regels - wat het
  betekent, eerste check, waar kijken, wanneer escaleren, wanneer negeren. De contract-tabel
  hierboven verwijst per alarm-rij naar zijn runbook-sectie.
- **Support-snapshot verrijkt met Sentry**: `build_support_snapshot` (`core/services/support_service.py`)
  voegt onderaan een blok "Sentry-fouten (laatste 48u, max 5, deze tenant)" toe. De query
  (`get_tenant_sentry_issues`, `core/services/monitoring/sentry.py`) filtert server-side op de
  `tenant`-tag (geen lek tussen tenants), 48u-venster, en is **fail-open**: bij ontbrekend token
  of een API-fout komt de support-mail gewoon, zonder Sentry-blok. De helper `_sentry_section`
  houdt `build_support_snapshot` onder de functie-grens. Geen nieuwe Sentry-scope (issues lezen
  kan met het bestaande `SENTRY_API_TOKEN`).

## Hoe testen

```bash
python manage.py test core.tests_observability core.tests_request_id api.tests.test_webshop_js_errors notifications.tests.test_services_heartbeat platform_admin.tests.test_services_deadman core.tests_cleanup_old_activity_logs core.tests_services_support
```

- `core.tests_observability`: de context processor (DSN/PostHog-key gezet → config; leeg
  → `None`; demo-tenant → `None`), de webshop- en backoffice-partial-render (replay-config
  alleen met config; PostHog-partial cookieloos + token-scrub alleen met key;
  `obs_test`-trigger alleen voor staff), en het `obs_fire_drill`-command (no-op zonder DSN;
  captured met DSN).
- `core.tests_request_id`: de rode draad (uuid-header, contextvars set+reset,
  geen-tenant="unknown", twee-tenant-isolatie, client-header genegeerd, Sentry-tags,
  JSON-logregel met request_id + tenant + newline-escape).
- `api.tests.test_webshop_js_errors`: de bestaande beacon blijft groen (vangnet).
- `platform_admin.tests.test_services_deadman`: de dode-man-checks (Sentry ok/faalde/uit;
  PostHog ok/stil/faalde/uit, gemockte API) en dat de digest-opbouw een API-storing overleeft.
- `core.tests_cleanup_old_activity_logs`: retentie (dry-run verandert niets, `--apply` verwijdert
  alleen ActivityLog >12 mnd, recente entries blijven, AuditLog blijft onaangeraakt).
- `core.tests_services_support`: het Sentry-blok in het support-snapshot (tenant-tag-filter in de
  query, fail-open bij API-fout/geen token, snapshot blijft compleet).

## Schijfruimte in de digest (server + offsite backupserver)

Zelfde principe als de dode-man-check, één laag lager: de schijf zelf. De digest toont
onder "Bewaking" een blok **Schijfruimte** met een vaste regel per opslagplek, ook als
alles in orde is.

**Waarom een vaste regel en geen drempel-alert.** Er dráaide een drempel-alert:
`~/bin/disk-alert.sh 80` in de host-crontab van prod, elke ochtend 08:00, ingericht nadat
de build cache in mei 2026 naar 29,5 GB was gegroeid. Dat script las een plat
`/srv/bakery-platform/.env` dat bij de SOPS-migratie verdween. Vanaf dat moment faalde het
elke ochtend op regel 12, en omdat de cron-regel `>/dev/null 2>&1` gebruikt zag niemand
het. Op 21 augustus 2026 stond de schijf op 85% zonder dat er ooit een waarschuwing was
geweest. Een alarm dat alleen boven de grens mailt, is van buiten niet te onderscheiden
van een alarm dat stuk is. Een regel in een mail die toch al dagelijks gelezen wordt, kan
niet stilvallen zonder dat het opvalt.

**Om dezelfde reden telt een mislukte meting als alarm** (`onmeetbaar`, in de mail "niet
gemeten" met de reden ernaast), niet als "geen nieuws". Fail-open vermijden, net als bij
de `uit`-staat van de dode-man-check.

- **Server** (`check_server_disk`): `shutil.disk_usage("/")` uit de stdlib, geen
  subprocess. In de container wijst `/` naar het overlay-filesystem met de host-schijf
  eronder, dus de cijfers komen overeen met `df -h /` op de host.
- **Backupserver** (`check_storagebox_disk`): `df -k` over SSH naar de Hetzner Storage Box,
  via exact dezelfde gepinde sleutel en `storagebox_known_hosts` als `scripts/backup_db.sh`.
  Gebruiker en host komen uit `HETZNER_STORAGE_USER` en `HETZNER_STORAGE_HOST` (geen
  standaard in de code); ontbreekt er een, dan staat de regel op "niet gemeten".
  Geen nieuwe route en geen nieuw aanvalsoppervlak. Ontbreekt de sleutel, dan volgt géén
  netwerkpoging (zelfde voorwaarde als het backup-script), maar wel `onmeetbaar`: zonder
  sleutel loopt de offsite-sync evenmin.
- **De Backupserver-regel staat alleen op prod**, achter `BACKUP_MONITOR_ENABLED=1`,
  dezelfde vlag die `check_backup_freshness` gebruikt. De feature-server draait dezelfde
  cron en heeft ook een `PLATFORM_DIGEST_EMAIL`, maar mag terecht niet bij de prod-Storage
  Box: die kreeg bij de verificatie een `Permission denied`. Zonder deze grens mailt de
  testserver elke nacht een rode "niet gemeten" voor een backupserver die hij helemaal niet
  hoort te maken, en een alarm dat vaak onterecht afgaat leer je negeren.
- **States**: `ok` / `krap` (vanaf 80%) / `kritiek` (vanaf 90%) / `onmeetbaar`. Alleen `ok`
  is stil.
- **Getallen in 1024-basis** met de korte GB/TB-labels, precies zoals `df -h` het op de
  machine toont. Decimale GB zou van een 75G-schijf "80,5 GB" maken, wat niet matcht met
  wat je op de server zelf op het scherm ziet.
- **Het percentage rekent zoals `df`**: `used / (used + avail)`, naar boven afgerond, niet
  `used / total`. Ext4 reserveert circa 5% voor root, dus die twee lopen structureel uiteen:
  op de feature-server 38% tegen de 41% van `df -h`. Dat verschil is de verkeerde kant op
  (het alarm zou te laat afgaan) en het zou de mail de machine laten tegenspreken zodra
  iemand zelf gaat kijken. Gevonden bij de verificatie op de feature-server op 2026-08-22,
  geborgd door `DfParityTest`.
- Code: `core/services/monitoring/disk_usage.py`, tests in
  `core/tests_monitoring/test_disk_usage.py`. Nul DB-queries, dus het
  query-budget van de digest (`assertNumQueries(16)`) blijft ongewijzigd.

**De feature-server zit er bewust niet in.** Die staat op een privé-adres achter NAT en
prod kan hem niet bereiken. De routes die wél bestaan (feature naar prod, of feature naar
de Storage Box) zouden de testomgeving rechten op productie of op de backup-opslag geven,
en dat is precies verkeerd om. Wil je hem er alsnog bij, dan is Tailscale op prod de
veilige route: prod initieert dan de meting en de feature-server krijgt niets.

## Beveiligingsscan in de digest (Lynis)

Lynis (Ubuntu-pakket) draait elke nacht om 23:30 op de host via `lynis.timer`. Het rapport
(`/var/log/lynis-report.dat`) is alleen voor root, dus de container kan er niet bij.

- **Host** (`scripts/host/lynis_samenvatting.py`, ExecStartPost van `lynis.service`): zet
  hardening-index en waarschuwingen in `/var/lib/madeflow-lynis/lynis.json`, met de
  waarschuwingen van de run ervoor erbij. Atomisch geschreven; zonder index schrijft hij
  niets (dan veroudert het bestand en meldt de digest "niet gemeten").
- **Bewust niet in `audit_results/`**: daar kan de webcontainer schrijven, en een
  root-schrijver in zo'n map is via een symlink te misbruiken (koude blik, 22 nov 2026).
  `/var/lib/madeflow-lynis` is van root (0755) en hangt alleen-lezen in de cron op
  `/app/lynis`. Het script leest het vorige bestand bovendien met `O_NOFOLLOW` en doet
  `fchmod` op de descriptor.
- **Installatie**: eenmalig per server `sudo sh scripts/host/install_lynis_digest.sh`, dan
  `LYNIS_MONITOR_ENABLED=1` in de secrets en deployen. Het script kopieert zichzelf naar
  `/usr/local/sbin`, zet de timer op 23:30 zonder willekeurige vertraging en de service op
  `Type=oneshot` (anders draait ExecStartPost meteen na de start, niet na de audit).
- **Digest** (`core/services/monitoring/lynis.py`): regel "Beveiligingsscan", alleen met
  `LYNIS_MONITOR_ENABLED=1`. Elke waarschuwing staat er elke nacht met ID bij, zodat niets
  stil uit beeld verdwijnt; alleen NIEUWE (ten opzichte van de vorige run) kleuren rood,
  zodat een geaccepteerd vals alarm (PKGS-7388 op prod) niet elke nacht alarmeert.
  "Nieuw" is ten opzichte van de vorige NACHTrun (een handmatige run overdag
  verschuift die basis niet). Ontbrekend, onleesbaar of ouder dan 12 uur (dus al bij één
  gemiste nacht) = `onmeetbaar`, nooit groen. De check gooit
  nooit: elke fout wordt `onmeetbaar`, zodat de digest altijd vertrekt.

## Wat we bewust NIET doen

- **Geen Sentry Loader Script / CDN-script-tag.** Die laadt de nieuwste SDK
  (iOS 14.4-eis) en kost een extra CSP-host. We vendoren v8 lokaal.
- **Geen replay op sessies zonder error.** `replaysSessionSampleRate: 0` houdt de
  quota laag; alleen een error triggert een replay.
- **Geen self-hosted PostHog, geen Datadog/APM, geen zelfbouw click-tracking.**
  Beheerlast, kosten, en het wiel opnieuw uitvinden. PostHog draait op EU Cloud,
  anoniem/cookieloos, alleen op de webshop.
- **Geen PII in events.** `send_default_pii=False` (backend), `maskAllText` aan bij
  replay, token-URL's gescrubd.
