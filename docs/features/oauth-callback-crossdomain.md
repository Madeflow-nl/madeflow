# OAuth-callback boekhoudkoppeling cross-domain

## Wat

De OAuth2-callback van de boekhoudkoppeling (Moneybird én Exact Online) werkt cross-domain: na het goedkeuren bij de provider landt de gebruiker op de vaste host `madeflow.nl/oauth/callback/<provider>/`, terwijl de tenant op zijn eigen backoffice-domein draait. De callback haalt de tenant uit het eenmalige, serverside opgeslagen state-nonce (niet uit de host of de sessie), slaat de tokens bij de juiste tenant op, en stuurt de gebruiker terug naar het eigen backoffice-facturatie-scherm. De provider-naam in het nonce wordt gematcht tegen de aangeroepen callback (een Moneybird-nonce werkt niet op de Exact-callback en omgekeerd).

Eén keer geregistreerde `redirect_uri` in de provider-app volstaat voor alle tenants.

## Waarom

De koppeling werkte voor geen enkele productie-tenant. Drie oorzaken, op `file:line` bevestigd (2026-05-26):

1. **404 op de callback** - `core/middleware.py:60-63` zet op `madeflow.nl` `request.urlconf = bakery_backoffice.urls_landing` en `request.tenant = None`. De callback-route zat alleen in `orders/urls.py` (tenant-backoffice-urlconf), niet in `urls_landing`. De terugkomst gaf dus een 404 nog vóór login of tenant-check.
2. **Per-host sessie** - `SESSION_COOKIE_DOMAIN` is niet gezet, dus de op het tenant-domein ingelogde gebruiker is op `madeflow.nl` niet ingelogd. `@login_required` op de callback faalde daardoor sowieso.
3. **Tenant-mismatch** - de callback bepaalde de tenant uit `request.tenant` (host-based) en weigerde met "Tenant mismatch" zodra die niet matchte met de tenant uit de state. Op `madeflow.nl` is `request.tenant = None`, dus dat faalde altijd.

## Waar de code leeft

- `orders/forms.py` - `OAuthCallbackForm` (base `forms.Form`): valideert `code` + `state`, consumeert het nonce en resolvet de tenant + `return_to`. Bewuste afwijking van `TenantForm`, want er is juist geen `request.tenant` op de callback-host - dat is de bug.
- `core/services/oauth_state.py` - de **gedeelde** nonce-helper (cache-nonce, gedeelde Django-cache, TTL 10 min, single-use), gebruikt door boekhouding (Moneybird/Exact), Mollie, Google en LinkedIn:
  - `store_oauth_state(tenant_id, provider, return_to="settings")` - maak + bewaar het nonce mét de bestemming-na-callback.
  - `consume_oauth_state(state) -> (tenant_id, provider)` - 2-tuple (Google/LinkedIn).
  - `consume_oauth_state_full(state) -> (tenant_id, provider, return_to)` - 3-tuple incl. `return_to` (Mollie + boekhouding, sinds de onboarding-redesign).
  - `RETURN_TO_SETTINGS="settings"` / `RETURN_TO_ONBOARDING="onboarding"`: server-gekozen enums (nooit user-supplied) → de callback mapt naar een vaste `reverse()`-URL, dus geen open-redirect.
- `orders/services/accounting_oauth.py::build_accounting_authorize_url(tenant, provider, return_to="settings")` - geëxtraheerde authorize-URL-builder voor Moneybird + Exact (beide settings-start-views gebruiken 'm; gedrag identiek voor de default). De onboarding-koppelstart (`onboarding/views/accounting_connect.py`) roept 'm met `return_to="onboarding"`.
- `orders/views/accounting_oauth.py` - beide `*_oauth_start`-views zetten het nonce; `moneybird_oauth_callback` en `exact_oauth_callback` parkeren de code en sturen door (`_park_and_forward`); `accounting_oauth_finish` op de tenant-host claimt en wisselt in (`_complete_moneybird`/`_complete_exact`; Exact kiest daarna de administratie en laadt de rekeningen via `load_exact_ledgers`).
- `bakery_backoffice/urls_landing.py` - de callback-routes (`oauth/callback/moneybird/` en `oauth/callback/exact/`) zijn hier bereikbaar gemaakt (dezelfde view-functies, geen kopie).
- Terug-redirect-bouwsteen: `core/models/tenant.py` `get_backoffice_url()`.

## Security-onderbouwing

- **Login eraf op de callback is veilig dankzij een eenmalig nonce.** De autorisatie zit aan de start-kant: `moneybird_oauth_start` houdt `@login_required` + `@role_required(OWNER)` en draait op het eigen tenant-domein, waar de OWNER is ingelogd. Daar genereert `_store_oauth_state` een willekeurig nonce (`secrets.token_urlsafe(32)`), legt `{tenant_id, provider}` in de gedeelde Django-cache met een TTL van 10 minuten, en stuurt het nonce als `state` mee. De callback consumeert het nonce eenmalig via `_consume_oauth_state` (cache-lookup + directe `delete`). Het nonce is willekeurig (niet te raden), eenmalig (replay faalt) en kortlevend (verloopt). De OAuth-`code` is bovendien eenmalig. Een aanvaller kan dus geen geldig `state` voor een vreemde tenant bemachtigen en hergebruiken, en geen koppeling kapen. De callback blijft een GET (geen CSRF-vector).
- **Waarom geen HMAC-`state` meer.** De eerdere `state` (`{tenant_id}:{provider}:{hmac}`) was deterministisch en verliep nooit: voor een tenant altijd hetzelfde, en de waarde reist door authorize-URL's, Referer-headers en logs. Met de login eraf was de geheimhouding van dat vaste kaartje de enige bescherming - een eenmalig gelekt `state` bleef permanent herbruikbaar voor koppeling-kaping. Het nonce-mechanisme heeft die zwakte niet (security-review COMMIT_1, zie PLAN Tripwires).
- **Fail-closed.** Ontbrekend, verlopen, al-geconsumeerd of leeg `state` -> Form invalid -> `400`, geen `AccountingConfig`, geen token-opslag. Een nonce dat naar een verwijderde/onbekende tenant-pk wijst -> `400` (geen 500).
- **Geen open redirect.** De terug-redirect-host komt uit `tenant.get_backoffice_url()` (DB-afgeleid), nooit uit user-input. Er is geen user-supplied redirect-target.

## Terug-redirect (edge-case)

Na succes (en bij een mislukte token-exchange) redirect de finish-view naar `tenant.get_backoffice_url() + /settings/boekhouding/` (of naar de onboarding-wizard bij `return_to=onboarding`), met een statuskaartje in de query-string (`?koppeling=moneybird&status=gelukt|mislukt`). Omdat de session-melding cross-domain verloren gaat (per-host sessie), leest `SettingsRouterView._notify_oauth_result` dat kaartje via `OAuthResultForm` (fail-closed, alleen bekende provider/status-waarden) en zet de bijbehorende `messages.success`/`messages.error` alsnog op het tenant-domein; `base.html` rendert die als toast. Geen template-wijziging nodig.

`get_backoffice_url()` valt terug op het staging-backoffice-domein `{slug}-backoffice.madeflow.nl` zolang een custom domein niet geverifieerd is (`domain_verified=False`). De gebruiker landt dan op het staging-backoffice in plaats van een nog-niet-geverifieerd custom domein. Dat is correct: een niet-geverifieerd domein serveert nog niet.

## Hoe testen

`python manage.py test orders.tests_forms orders.tests_moneybird_sync orders.tests_exact_sync --keepdb -v0`

- `OAuthCallbackFormTest` (geldig nonce, onbekend nonce, onbekende tenant-pk, single-use, ontbrekende code).
- `OAuthFlowTests` (Moneybird) en `ExactOAuthFlowTests` (Exact) incl. de regressie-vanger op `HTTP_HOST=madeflow.nl` (`request.tenant = None`): geen 404, geen login-redirect, tokens bij de state-tenant, redirect naar het backoffice-domein. Plus `test_oauth_callback_state_single_use` (replay -> 400, Moneybird) en `test_oauth_callback_wrong_provider_nonce` (provider-mismatch -> 400, beide).

## Niet doen

- `@login_required` + `@role_required(OWNER)` op de start-views (`moneybird_oauth_start`, `exact_oauth_start`) blijven - alleen op de callback gaan ze eraf.
- `SESSION_COOKIE_DOMAIN` niet zetten en geen per-tenant `redirect_uri` introduceren.
- Geen user-supplied redirect-target gebruiken; de terug-host komt altijd uit de DB.
- Geen secret of token loggen.

## Binding aan de starter (BakteamROOD okt 2026, B1)

De state alleen aan de tenant binden was niet genoeg: een aanvaller kon op zijn eigen (of een demo-)bakkerij een koppeling starten en de authorize-link naar een echte bakker sturen. Keurde die goed, dan landden diens tokens bij de aanvaller. Daarom:

- `store_oauth_state(..., user_id=...)` onthoudt wie de koppeling startte; `consume_oauth_state_record` geeft dat terug.
- De callback op `madeflow.nl` wisselt niets in, maar parkeert alleen de provider-code (`park_oauth_callback`, eenmalige sleutel, 10 min) en stuurt door naar de tenant-host.
- Op de tenant-host rondt `claim_oauth_callback(key, tenant, user, provider)` af: alleen dezelfde ingelogde starter op dezelfde tenant. Elke claim verbrandt de sleutel, ook een mislukte.
- `ensure_oauth_allowed(tenant)` weigert een start op een demo-tenant.
- Een state zonder starter kan niet geparkeerd worden (fail-closed). De vier flows gaan per commit over (golf B COMMIT_2-4).
- **Boekhouding (Moneybird/Exact):** de callbacks parkeren en sturen door naar `/orders/oauth/finish/<provider>/?k=...` op `tenant.get_backoffice_url()`. Die view (`accounting_oauth_finish`, login + eigenaar) claimt en doet daarna de bestaande inwisseling en opslag. Mislukte claim = melding plus `?koppeling=<provider>&status=mislukt`, niets opgeslagen. Tests volgen de doorverwijzing met `core.test_oauth.oauth_callback_and_finish`.
- **Mollie:** idem via `payments:mollie_oauth_finish`, zie `docs/features/mollie-connect.md`.
- **Google Business:** idem via `core:google_oauth_finish` (`/oauth/finish/google/`); start weigert demo-tenants.
- **Onboarding:** de drie finish-prefixen staan in `OnboardingMiddleware.EXEMPT_PREFIXES`, anders stuurde de wizard-redirect een bakker uit de Live-stap weg en verliep de geparkeerde code.
- **LinkedIn (platform, tenant 0):** geen doorverwijzing. Alleen een superuser kan de flow starten, dus een phishinglink vraagt al een superuser als aanvaller. De start legt de superuser vast; `LinkedInOAuthCallbackForm` eist dat de starter nog een actieve superuser is (fail-closed).

**Restrisico (bewust):** wie de overdrachtssleutel ziet én de starter is, kan afronden. De sleutel reist alleen in de doorverwijzing naar `tenant.get_backoffice_url()`; een kwaadwillende bakkerij die de DNS van haar eigen geverifieerde domein omlegt, zou hem kunnen onderscheppen. Daarom verbrandt elke claim de sleutel, ook een mislukte.

## Twee installaties op één machine (PLAN_KLANTENLAAG_SCHEIDING, nov 2026)

Prod en de klantenlaag delen het geregistreerde callback-adres `https://madeflow.nl/oauth/callback/...`,
maar elk bewaart de state in de eigen Redis. Daarom:

- **Voorvoegsel.** `store_oauth_state` zet `settings.OAUTH_STATE_PREFIX` voor het nonce: `p.` op
  prod, `c.` op de klantenlaag. Een nonce van `token_urlsafe` bevat nooit een punt, dus het
  voorvoegsel is ondubbelzinnig.
- **Doorsturen.** De vijf callbacks in `bakery_backoffice/urls_landing.py` hebben
  `stuur_door_naar_installatie` (`core/services/oauth_doorsturen.py`). Een state met het voorvoegsel
  van de andere installatie gaat met identieke query naar hetzelfde pad op de vaste host uit
  `settings.OAUTH_DOORSTUUR_HOSTS` (prod -> `customers.madeflow.nl`, klanten -> `prod.madeflow.nl`).
  Er wordt niets ingewisseld op de doorstuurhop; de gewone park-en-claim-flow doet de rest.
- **Hosts.** `prod.madeflow.nl` en `customers.madeflow.nl` staan in `LANDING_HOSTS` van hun
  installatie, zodat de middleware ze naar `urls_landing` stuurt. Zo kan de tunnel
  `madeflow.nl ^/oauth/callback/` naar de klantenlaag routeren zonder rondjes.
- **Veiligheid.** De host komt nooit uit het verzoek; voorvoegsel en hosts worden bij het laden
  van de instellingen gevalideerd. Zonder instelling: huidig gedrag.
- **Invoer:** de `state` gaat via `OAuthDoorstuurForm` (`core/forms.py`).
- **Webhooks die wij zelf registreren** (Moneybird-betaalmelding in
  `orders/services/accounting_oauth.py`, vervoerder-statusupdates in
  `integrations/services/zending_status.py`) gebruiken `settings.WEBHOOK_HOST`: `madeflow.nl` op prod,
  `customers.madeflow.nl` op klanten (te verifiëren op de customers-server zelf; een eerdere meting op de demo-installatie op canary gaf per ongeluk `de-linde-backoffice.madeflow.nl`). Al geregistreerde webhooks houden hun oude adres tot ze
  opnieuw geregistreerd worden. SnelStart-lifecycle: de testtegel `madeflowtest` staat bij prod; de productietegel `madeflowproductie` krijgt de klanten-host (`docs/plans/PLAN_SNELSTART_PRODUCTIE.md`).
- **Tests:** `core/tests_services_oauth_doorsturen.py`.

## Starter zonder account (V6b, 3 dec 2026)

`core/services/oauth_guest.py` is voor een boekhouder die met een code koppelt (PLAN_BOEKHOUDWIZARD V6). De state hoort bij de uitnodiging en bij de browser: een willekeurige waarde in een cookie, waarvan alleen de hash in de cache staat. Elke claimpoging verbrandt de sleutel, en van twee gelijktijdige claims wint er één. De gewone claim (`claim_oauth_callback`) blijft zonder gebruiker dicht; de twee gebruiken een eigen cache-voorvoegsel en kunnen elkaars code niet pakken. Nog geen view gebruikt dit: dat komt met V6c.
