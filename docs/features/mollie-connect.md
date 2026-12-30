# Mollie Connect (OAuth) voor uitbetalingen

**Status**: in aanbouw (feature `feature-mollie-connect`). COMMIT_1 = gedeelde
enc-helper + opslag-velden + deze briefing.

## Wat

Zelf-bediening Mollie-koppeling voor **settlements (uitbetalingen)** via OAuth.
De bakker klikt "Verbind met Mollie", logt in bij Mollie en geeft toestemming;
daarna haalt de nachtelijke `sync_mollie_payouts` (fase 5) zijn uitbetalingen
automatisch op en ververst de token zelf. Het is de zelf-bediening-laag bovenop
de read-only payout-controleur die fase 5 al bouwde.

## Waarom

Vandaag moet de bakker zijn Mollie organization access token handmatig aanmaken
en plakken (`mollie_settlements_token`). Dat is foutgevoelig (verkeerde scope,
test- vs live-modus) en niet schaalbaar over meerdere bakkers. OAuth = geen
token aanmaken, geen scopes aanvinken, geen kopieer-plak.

## Waar de code leeft

- `core/services/encrypted_credentials.py` — gedeelde `enc::`/Fernet-helper
  (`set_secret`/`get_secret`) voor gevoelige waarden in een JSON-dict. Gedeeld in
  `core` zodat payments NIET uit orders importeert en de live boekhoud-helper
  (`orders/services/accounting_credentials.py`) ongemoeid blijft.
- `payments/models.py` `TenantPaymentSettings` — opslag-velden:
  - `mollie_oauth_credentials` (`JSONField`): access/refresh/expires_at, gevoelige
    waarden `enc::`-versleuteld via de helper.
  - `mollie_oauth_status` (`CharField`): `""` (niet) / `connected` / `error` —
    zodat de card-states renderen zonder de versleutelde dict te ontsleutelen.
  - `mollie_oauth_last_error` (`TextField`): vertaalde foutreden voor de UI.
  - `mollie_oauth_last_sync_at` (`DateTimeField`): laatste succesvolle ophaal.
    Wordt gezet bij het koppelen én na elke geslaagde payout-run
    (`payments/payout_sync.py`, niet bij `--dry-run`). Tot 26-07-2026 schreef
    alleen de koppel-flow dit veld, waardoor de card maanden een oude datum toonde
    terwijl de nachtrun gewoon draaide (Korenschoof: "13 juni" terwijl de ophaal die nacht
    nog liep).
  - `mollie_settlements_token` (bestaand) blijft als **fallback** (later opruim).
- `payments/mollie_oauth.py` (COMMIT_2) — de OAuth-service (geen view/HTTP):
  - `build_authorize_url(tenant, return_to="settings")`: nonce via
    `store_oauth_state(tenant.pk, "mollie", return_to)`, `setup_oauth`, onze nonce
    als `state` in de authorize-URL. De server-gekozen `return_to`-enum (onboarding-
    redesign) bepaalt of de callback terugkeert naar de Betaling-tab (`"settings"`,
    default) of de Live!-stap van de wizard (`"onboarding"`). Zie
    `docs/features/oauth-callback-crossdomain.md`.
  - `handle_callback(tenant, code)`: code -> token via de OAuth2Session van de
    client; **verifieer-op-koppelen** met `settlements.list(limit=1)`; alleen bij
    succes het token `enc::`-versleuteld opslaan + status `connected` +
    `log_activity`; anders status `error` + `last_error`, niets bewaard.
  - `get_valid_mollie_client(tenant)`: `setup_oauth` met het opgeslagen token +
    een `set_token`-callback die het verse token terugschrijft (native refresh).
  - `is_mollie_connected(tenant)`: geldige OAuth-creds OF niet-leeg plak-token.
  - `disconnect(tenant)`: creds + status wissen (plak-token blijft).
  - `MOLLIE_OAUTH_SCOPES = ["settlements.read", "payments.read", "refunds.read"]`
    (dot-separator, geverifieerd tegen de Mollie-OAuth-docs + de officiele
    `oauth2-mollie-php` provider, 2026-06).
  - Config (`_get_oauth_config`) leest `settings.MOLLIE_OAUTH_CLIENT_ID/SECRET/
    REDIRECT_URI`; fail-closed bij een ontbrekende waarde.
- `payments/views_mollie_oauth.py` + `MollieOAuthCallbackForm` (`payments/forms.py`)
  + url-patterns (COMMIT_3):
  - `mollie_oauth_start` — owner-only (`@login_required` + `@role_required(OWNER)`),
    op het tenant-domein; route `payments:mollie_oauth_start` =
    `/payments/oauth/start/mollie/`. Bouwt de authorize-URL + redirect.
  - `mollie_oauth_callback` — host-vast op de landing-host, route
    `/oauth/callback/mollie/` (`bakery_backoffice/urls_landing.py`); geen login,
    het state-nonce is de gate (`MollieOAuthCallbackForm.clean_state`). Wisselt
    sinds BakteamROOD okt 2026 (B1) niets meer in: parkeert de code en stuurt door
    naar `mollie_oauth_finish` (`/payments/oauth/finish/mollie/?k=...`) op de
    tenant-host. Daar rondt alleen de ingelogde eigenaar die de koppeling startte af
    (`claim_oauth_callback`); anders niets ingewisseld en `status=fout`. Redirect
    via `return_to`: `"settings"` → de Betaling-tab met
    `?koppeling=mollie&status=gelukt|fout`; `"onboarding"` → de wizard (Live!-stap).
    Zie `docs/features/oauth-callback-crossdomain.md` "Binding aan de starter".
  - `onboarding/views/mollie_connect.py::mollie_connect_start` (onboarding-redesign)
    — owner-only, route `onboarding_mollie_connect` = `/onboarding/koppel/mollie/`.
    Bouwt de authorize-URL met `return_to="onboarding"` zodat de koppelknop op de
    Live!-stap na het koppelen in de wizard terugkeert i.p.v. de Instellingen-tab.
    Callback + token-uitwisseling blijven in de bestaande payments-service.
  - Env-vars (`bakery_backoffice/settings/base.py`, allemaal `os.environ.get(.., "")`):
    `MOLLIE_OAUTH_CLIENT_ID` / `MOLLIE_OAUTH_CLIENT_SECRET` /
    `MOLLIE_OAUTH_REDIRECT_URI` (default `https://madeflow.nl/oauth/callback/mollie/`).
    Niet in git; leeg = fail-closed. **Test voor deploy.**
- `payments/payout_sync.py` + `payments/views_payout.py` (COMMIT_4) — lezen via de
  gedeelde `is_mollie_connected`:
  - `sync_payouts_for_tenant`: gate via `is_mollie_connected`; de client komt via
    `_build_settlements_client` met de **fallback-keten OAuth → plak-token → skip**
    (OAuth heeft voorrang en ververst native; geen koppeling = fail-closed
    overslaan; een ongeldig OAuth-token laat de Mollie-fout propageren zodat de
    cron-caller per tenant isoleert).
  - `views_payout.uitbetalingen`: de `coupled`-vlag = `is_mollie_connected(tenant)`.
    Query-budget ongewijzigd (16): de check is 1 query, net als de oude plak-token-read.
  - **Niet gekoppeld zegt welke koppeling ontbreekt (NL-9, 3 dec 2026):** Mollie kent
    twee koppelingen, de sleutel om te betalen en inloggen bij Mollie voor de
    uitbetalingen. De lege staat heet "Uitbetalingen zijn nog niet gekoppeld" en legt uit
    dat de koppeling via inloggen bij Mollie nodig is. De view geeft alleen de vlag
    `mollie_key_set = bool(tenant.mollie_api_key)` mee, nooit de sleutel (geen extra
    query; negatieve test `test_key_never_in_response`). Met een ingevulde sleutel staat
    er de extra zin dat betalen al werkt en dit een tweede koppeling is, plus de knop
    "Verbind met Mollie" (`payments:mollie_oauth_start`). Zonder eigen sleutel geen knop,
    zelfde regel als de koppel-card (besluit 1a); "Naar instellingen" staat er altijd.
    Geen Mollie-call vanaf dit scherm.
- `templates/settings/_card_mollie_connect.html` (COMMIT_5) — koppel-card op de
  Betaling-tab (`_tab_betalingen.html`, ge-include met `{% if show_mollie_card %}`).
  Hergebruikt 1-op-1 de boekhoud-koppel-card (`card`/`badge--*`/`bo-btn`),
  inline Alpine-component `mollieCard`. Vier states: niet-gekoppeld / gekoppeld /
  fout / handmatig-gekoppeld (plak-token-fallback).
  - **Zichtbaarheid (besluit 1a):** alleen bij `bool(tenant.mollie_api_key)` (eigen
    Mollie-organisatie); tenants op MadeFlow's gedeelde key zien de card niet.
  - **Sleutel invullen (29 nov 2026):** daarboven staat altijd de kaart "Mollie koppelen"
    (`templates/settings/_card_mollie_sleutel.html`), ook zonder eigen key. Opslaan via
    `payments/services_mollie_sleutel.py`; zie `docs/features/backoffice-navigatie-en-zoeken.md`.
  - Context uit `BetalingenSettingsView.get_tab_context`: `show_mollie_card`,
    `mollie_connected`, `mollie_oauth_status`, `mollie_last_sync_at`,
    `mollie_last_error`, `mollie_has_plak_token`.
  - Settings-API (owner-only, parameterloze POST, `payments/views_mollie_oauth.py`):
    `mollie_test_connection` (`/payments/settings/api/mollie/test/`, mini-call
    `settlements.list(limit=1)`) + `mollie_disconnect`
    (`/payments/settings/api/mollie/disconnect/`, roept `mollie_oauth.disconnect`).

## Hoe testen

- Alle commit-tests draaien met **Mollie gemockt**; geen echte API-calls in de suite.
- De callback verifieert op koppelen met een mini-call (`settlements.list(limit=1)`)
  voordat de status "Gekoppeld" wordt.
- De echte OAuth-round-trip-E2E draait op **prod** met Korenschoof als test-bakker: de
  redirect-URL is host-vast (`https://madeflow.nl/oauth/callback/mollie/`) en de
  feature-server heeft geen landing-host (zelfde beperking als Moneybird/Exact).

## Wat niet (buiten scope)

- **Geen betaal-OAuth**: de betaal-API-key (`set_api_key`) blijft zoals hij is;
  OAuth is uitsluitend voor settlements.
- **Geen centrale OAuth-laag**: bewust uitgesteld tot SnelStart-autorisatie +
  Exact Online OAuth aan de beurt zijn; dan migreren alle koppelingen samen.
- **Plak-token niet verwijderen**: blijft als fallback tot OAuth bij meerdere
  tenants bewezen is.

## Live-modus-les (fase 5)

Settlements bestaan alleen in **live**-modus bij Mollie; een test-modus-token
geeft een lege/foutieve lijst. Bij OAuth handelt de scope-toekenning dit af (de
bakker autoriseert zijn echte organisatie), dus geen testmode-param nodig met een
echte koppeling. De verifieer-op-koppelen-mini-call vangt een verkeerde modus af
voordat we de koppeling als gelukt tonen.
