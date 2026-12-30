# Google Business Profile sync (openingstijden + sluitingen)

**Status**: compleet (fase 1 + 2), klaar voor deploy-test + merge. Branch `feature-google-business`.
**Plan**: `docs/plans/PLAN_GOOGLE_BUSINESS_PROFILE_SYNC.md`.

## Wat

De openingstijden en sluitingsdagen die een bakker in MadeFlow beheert worden
automatisch doorgezet naar haar Google-bedrijfsprofiel, zodat klanten op Google
Maps/Zoeken altijd de juiste tijden zien. **Eenrichtingsverkeer**: MadeFlow is de
bron, Google volgt. Geen handwerk meer in twee systemen.

Per afhaallocatie wordt een eigen Google-locatie gekoppeld (niet alleen de
hoofdlocatie). Sync gebeurt direct bij opslaan (inline, fail-open) plus een
dagelijkse vangnet-cron.

## Waarom

Een bakker onderhoudt openingstijden en vakantiesluitingen al in MadeFlow
(`PickupLocation.opening_schedule` + `blocked_dates_for`). Diezelfde gegevens
nogmaals in Google Business bijhouden is dubbel werk en raakt uit sync. Deze
feature maakt MadeFlow de enige bron.

## Waar de code leeft

- `core/models/google_business.py` — `GoogleBusinessConfig` (OAuth-config + caches per tenant).
- `orders/models/location.py` — `PickupLocation.google_location_name` (mapping naar Google-locatie).
- `core/services/oauth_state.py` — gedeelde OAuth-state-nonce (ook door boekhouding gebruikt).
- `core/services/google_business_oauth.py` — token-service (exchange/refresh/get_valid_token) + accounts/locations-fetch.
- `core/views_google_business_oauth.py` — OAuth start- + callback-views.
- `core/forms.py` — `GoogleOAuthCallbackForm` + `GoogleLocationMappingForm`; `OAuthResultForm` (toast).
- `core/views_settings_google.py` + `templates/settings/_tab_google.html` — settings-tab "Google".
- `core/services/google_business_sync.py` — sync openingstijden (`regularHours`) + sluitingen (`specialHours`).
- `core/management/commands/sync_google_business.py` — dagelijkse vangnet-cron (`scripts/crontab` 05:00).
- Settings-keys: `bakery_backoffice/settings/base.py` (`GOOGLE_BUSINESS_CLIENT_ID`/`_SECRET`/`_REDIRECT_URI`).
- URL's: start in `core/urls.py` (tenant-domein), callback in `bakery_backoffice/urls_landing.py` (host madeflow.nl).

Tokens worden niet als platte tekst opgeslagen: secrets in
`GoogleBusinessConfig.credentials` (JSONField) gaan via de bestaande Fernet
value-helpers `set_secret`/`get_secret` (`orders/services/accounting_credentials.py`,
`enc::`-prefix). Hetzelfde patroon als de boekhoudkoppeling; geen los
`EncryptedCharField`.

## Koppeling (OAuth2-flow)

Eenrichting, eenmalige koppeling per tenant:

1. **Start** (`google_oauth_start`, tenant-domein, ingelogde OWNER): redirect naar
   Google's authorize-URL met scope `business.manage`, `access_type=offline` en
   `prompt=consent` (beide vereist om een refresh-token te krijgen). Fail-closed:
   zonder geconfigureerde client-id geen doorgang.
2. **Callback** (`google_oauth_callback`, vaste host `madeflow.nl`): geen
   `request.tenant` daar - de tenant komt uit het eenmalige state-nonce via
   `GoogleOAuthCallbackForm` (gedeelde nonce-helper `core/services/oauth_state.py`).
   De code wordt ingewisseld voor tokens; daarna worden de Google-accounts +
   -locaties opgehaald en in `credentials` gecached voor de mapping-stap. Die
   fetch is fail-open: mislukt hij, dan blijft de koppeling staan.

Endpoints (geverifieerd tegen de Google Business Profile API-docs, feb 2026):
`https://oauth2.googleapis.com/token`,
`https://mybusinessaccountmanagement.googleapis.com/v1/accounts`,
`https://mybusinessbusinessinformation.googleapis.com/v1/{account}/locations`
(readMask verplicht).

## Instellingen-tab (Google)

Backoffice-tab onder Instellingen > Bedrijf > Google (`core/views_settings_google.py`,
`templates/settings/_tab_google.html`, geregistreerd in `TAB_REGISTRY` +
`SETTINGS_SIDEBAR`). OWNER-gate via de `SettingsRouterView`. Drie states:
niet-gekoppeld (koppel-knop), fout (token verlopen -> opnieuw koppelen), gekoppeld
(statuskaart met account + laatste-sync + ontkoppel-knop, plus per afhaallocatie
een dropdown). De mapping loopt via `GoogleLocationMappingForm` (TenantForm): per
`PickupLocation` een `loc_<pk>`-veld dat alleen een waarde uit de gecachte Google-
locatielijst (of leeg) accepteert. Ontkoppelen wist de tokens en alle
`google_location_name`-waarden. De callback-toast (`?koppeling=google&status=...`)
loopt via de bestaande `OAuthResultForm` / `_notify_oauth_result`.

## Sync (reguliere openingstijden)

`core/services/google_business_sync.py` met één entrypoint `sync_tenant(config)`.
`sync_regular_hours` zet per gekoppelde `PickupLocation` de `opening_schedule` om
naar Google `regularHours` (TimeOfDay-object `{hours, minutes}`, dichte dagen
weggelaten) en PATCHt de locatie-resource met `?updateMask=regularHours`.

## Sync (sluitingen / special hours)

`sync_special_hours` zet per gekoppelde locatie de sluitingen uit
`announcements.services.blocked_dates_for(tenant, location, start=today, end=today+120d)`
om naar Google `specialHours` (`specialHourPeriods` met `startDate` + `closed: true`)
en PATCHt met `?updateMask=specialHours`. `blocked_dates_for` is de enige bron: per
locatie aangeroepen levert het zowel de tenant-brede als de locatie-specifieke
sluitingen, zodat een locatie-specifieke sluiting nooit op de verkeerde Google-
locatie landt. Horizon: 120 dagen (`MAX_BLOCKED_LOOKAHEAD`), rollend venster.

Extra open dagen (`PickupLocation.extra_open_days`) binnen datzelfde venster en binnen
de beschikbaarheidsperiode (`extra_days_between`) gaan in dezelfde payload mee als open
period: `startDate` = `endDate` = die datum, met `openTime`/`closeTime`. Dat moet,
want Google vervangt bij elke PATCH de hele `specialHourPeriods`-lijst; een open dag
die alleen met de hand in Google stond, verdween bij de volgende sync. **Sluiting
wint**: een geblokkeerde datum blijft `closed: true` en krijgt geen open period
(zelfde regel als de afhaaldatums). Een locatie met alleen extra open dagen en nooit
een sluiting pusht dus ook.

## Triggers

Beide entrypoints draaien via `sync_tenant` (regular + special) op:
1. **Inline na locatie-opslaan (fail-open)**: `LocatiesSettingsView._update` ->
   `sync_location_inline` (reguliere uren én special hours van die locatie, zodat
   een gewijzigde extra open dag meteen in Google staat).
2. **Inline na mededeling-opslaan (fail-open)**: `mededelingen_create/edit_view` ->
   `sync_special_hours_inline` (sluitingen van alle gekoppelde locaties). Een mislukte
   sync breekt nooit de save.
3. **Dagelijkse cron (vangnet)**: `python manage.py sync_google_business` (05:00 via
   `scripts/crontab`) roept `sync_tenant` (regular + special) voor alle actieve configs.
   INFRA: test op de server voor deploy.

**Diff-bewust**: per locatie wordt een sha256-hash van de gepushte data bewaard
(`credentials["regular_hours_hash"]` / `["special_hours_hash"]`); ongewijzigde data
kost geen PATCH (quota). Fail-closed bij ontbrekend token (geen PATCH, `last_error`).

## Storing bij Google versus een echte fout

Google's API valt af en toe even om (een `503` op de PATCH is de klassieker). Dat is
geen kapotte koppeling en vraagt geen actie, dus behandelen we het apart van een echte
fout:

- **Tijdelijk** (`429`, `500`, `502`, `503`, `504`, timeout, connectiefout): de cron
  probeert het opnieuw met oplopende backoff (`PATCH_RETRY_BACKOFF`, 2/4/8 seconden).
  Lukt het daarna nog niet, dan `GoogleTransientError` -> een `warning` in de log (dus
  geen Sentry-alarm) en de melding "Google was tijdelijk niet bereikbaar, we proberen
  het vanzelf opnieuw." in de instellingen-tab. De hash wordt niet bewaard, dus de
  volgende run pakt hem vanzelf weer op.
- **Echt fout** (`400`, `401`, `403`, ...): geen retry, `logger.exception` (wel een
  Sentry-alarm) en de harde melding "Synchronisatie mislukt voor: <locatie>". Hier is
  wel iets aan de hand: scope kwijt, locatie niet meer van dit account, payload
  geweigerd.

De **inline-triggers draaien zonder retries** (`retry=False`): daar wacht een bakker op
zijn opslaan-request, en de dagelijkse cron haalt een storing toch wel in. Alleen de
achtergrond-context betaalt de wachttijd.

## Google Cloud Console-setup (out-of-code)

1. Project met de **Business Profile API's** ingeschakeld (Account Management +
   Business Information). API-toegang is door Google goedgekeurd (mail 2026-06-07).
2. OAuth consent screen ingesteld, scope `.../auth/business.manage`.
3. OAuth 2.0 Client (type "Web application") met **Authorized redirect URI**
   `https://madeflow.nl/oauth/callback/google/` (matcht `GOOGLE_BUSINESS_REDIRECT_URI`).
4. Env-vars op de server: `GOOGLE_BUSINESS_CLIENT_ID`, `GOOGLE_BUSINESS_CLIENT_SECRET`
   (en optioneel `GOOGLE_BUSINESS_REDIRECT_URI` als het pad afwijkt).

## Read-side (alleen-lezen, ongewijzigd door deze feature)

De feature is zuiver additief: ze leest mee met bestaande bronnen en wijzigt geen
enkele bestaande lezer (geverifieerd in COMMIT_7).

- `opening_schedule` / `formatted_opening_hours` lezers (ongewijzigd): webshop-catalogus
  (`api/serializers/webshop_catalog.py`), e-mail (`notifications/context/_helpers.py`),
  tijdsblokken (`core/views_settings_tijdsblokken.py`), onboarding-wizard, locatie-form.
- `blocked_dates_for` lezers (ongewijzigd): webshop-datums (`api/views/webshop_dates.py`),
  beschikbare datums (`orders/services/available_dates.py`), account-herinneringen
  (`accounts/services`), herhaal-cron (`recurring_orders/.../generate_recurring_orders.py`).
- `google_location_name` / `GoogleBusinessConfig` komen uitsluitend in de nieuwe
  feature-code voor (plus de velddefinitie op `PickupLocation`).

## Hoe testen

Volledige suite:

```
python manage.py test core.tests_google_business core.tests_google_business_oauth \
  core.tests_google_business_sync core.tests_oauth_state core.tests_forms --keepdb -v0
```

Per laag:
- `core/tests_google_business.py` — model + tenant-isolatie + credential round-trip (`enc::`) + de settings-tab-view (render/POST/disconnect).
- `core/tests_oauth_state.py` — gedeelde state-nonce (generate/consume/replay).
- `core/tests_google_business_oauth.py` — OAuth start (redirect, login/OWNER-gate, fail-closed) + callback (tokens versleuteld, fetch fail-open, state-replay 400) + token-refresh.
- `core/tests_forms.py` — `GoogleOAuthCallbackForm` + `GoogleLocationMappingForm` (valid/invalid/tenant-isolatie).
- `core/tests_google_business_sync.py` — schedule->regularHours + blocked/extra open dagen->specialHours conversie (sluiting wint), gemockte PATCH, diff-bewust, 120-daags horizon, locatie-scoping, fail-open triggers, fail-closed token, vangnet-cron.

## Wat niet doen

- **Geen schrijven via de Places API** — die blijft alleen voor reviews lezen
  (`core/services/google_reviews.py`). Schrijven gaat via de Business Information API.
- **Tokens nooit loggen** — niet in logs, niet in exceptions.
- **Sync fail-open** — een mislukte sync mag het opslaan van een openingstijd of
  sluiting nooit blokkeren.
- **Geen tweerichtingssync** (Google -> MadeFlow): expliciet niet.
- **Geen `is_primary`-veld op `PickupLocation`** — hoofdlocatie afleiden of weglaten.

## Tripwires (operationeel)

- **Geen Celery-worker op de feature/staging-server** — de directe sync draait daarom
  **inline**, nooit via `.delay()`. Niet "verbeteren" naar een task-queue zonder eerst
  een worker te draaien op staging.
- **API-rename "My Business" -> "Business Profile"** — endpoint-/veldnamen tegen de
  actuele docs verifiëren bij wijzigingen (token `oauth2.googleapis.com`, accounts
  `mybusinessaccountmanagement`, locaties/uren `mybusinessbusinessinformation`).
- **Refresh-token vereist `access_type=offline` + `prompt=consent`** op de authorize-URL;
  zonder beide krijg je alleen een kortlevend access-token en breekt de sync na ~1 uur.
- **Deploy**: env-vars (`GOOGLE_BUSINESS_CLIENT_ID`/`_SECRET`) + redirect-URI in Google
  Cloud Console + de cron-container moet de nieuwe `scripts/crontab` oppakken. Dry-run
  `python manage.py sync_google_business` op de server voor je erop leunt.
