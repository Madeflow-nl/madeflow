# Accounting credentials encryptie

## Wat

De secret-waarden binnen `AccountingConfig.credentials` (een `JSONField`) worden Fernet-versleuteld opgeslagen, niet langer als platte tekst. De encryptie gebeurt op value-niveau via een helper, zodat het bestaande veld-type ongemoeid blijft (geen schema-migratie).

## Waarom

Audit-finding #2 (re-audit mei 2026): boekhoud-tokens en API-keys stonden plain in de database, terwijl de `help_text` ten onrechte "Encrypted at rest" claimde. Dit schendt de CLAUDE.md-conventie "API keys en secrets in model fields altijd encrypted". Een DB-dump, backup of read-only SQL-injectie zou alle tenants' boekhoud-credentials blootleggen (langlevende refresh-tokens = volledige lees/schrijf-toegang tot de boekhouding).

Wordt nu gedaan vóór de eerste echte koppeling live is, zodat er nooit een platte secret de database raakt en geen data-migratie of token-rotatie nodig is.

## Waar de code leeft

- Helper: `orders/services/accounting_credentials.py` - `set_secret(creds, key, value)` en `get_secret(creds, key)`. Hergebruikt `core.model_fields._get_fernet()` en de `enc::`-prefix-conventie van `EncryptedCharField`.
- Toegepast in: `orders/services/accounting_oauth.py` (`get_valid_token`/`refresh_token`/`store_tokens`), `orders/services/providers/snelstart.py` (`_get_headers`/`_fetch_bearer_token`), `orders/views/accounting_settings_api.py` (`accounting_snelstart_connect`).
- Migratie `orders/migrations/0052_alter_accountingconfig_credentials.py` (state-only, alleen help_text; geen SQL).

## Secret-keys (versleuteld)

`access_token`, `refresh_token`, `bearer_token`, `primary_key`, `client_key`.

Niet-secret (blijft plat in `credentials`): `ledger_accounts_mapping`, `division`, `administration_id`, `tax_rates`, `expires_at`. `moneybird.py` en `exact.py` lezen alleen deze niet-secrets.

## Read-gedrag (legacy-tolerant, fail-closed)

`get_secret`:
- Geen/lege waarde -> `""`.
- Geen `enc::`-prefix -> platte (legacy) waarde teruggegeven zoals hij is.
- Wel prefix, decrypt lukt -> de platte secret.
- Wel prefix, decrypt faalt (verkeerde/geroteerde `FIELD_ENCRYPTION_KEY`) -> error gelogd (alleen de key-naam, niet de waarde), `""` teruggegeven. Fail-closed: de caller behandelt het als "niet geconfigureerd" in plaats van een garbage-API-call te doen.

## Hoe testen

`python manage.py test orders.tests_accounting_credentials --keepdb -v0`

`AccountingCredentialsHelperTests` (roundtrip, ciphertext-substring, legacy, wrong-key fail-closed, regressie-guard tegen raw secret-access) en `AccountingCredentialsIntegrationTests` (store_tokens/get_valid_token, snelstart-headers, tenant-isolatie).

## Niet doen

- Nooit een secret raw in `credentials` schrijven of lezen buiten de helper (een regressie-test bewaakt dit).
- De platte secret-waarde niet loggen.
- Het `credentials`-veld-type niet wijzigen (blijft `JSONField`).
