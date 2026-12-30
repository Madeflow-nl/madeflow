# Boekhouding-instellingen-tab

Status: af (COMMIT 1-5, 2026-05-30). Merge naar main na E2E-verify SnelStart + 375px-check (zie Edge cases / plan).

## Wat

Een apart **Boekhouding**-tab in de backoffice-instellingen (`/settings/boekhouding/`),
groep "Bedrijf", naast Facturatie. Eén plek voor alles rond boekhouding: de
boekhoudkoppeling (provider-keuze, connect/ontkoppel, sync), de CSV-export, en
de grootboek-mapping-editor.

Sinds COMMIT_2 staan hier de boekhoud-kaarten die uit de Facturatie-tab zijn
verhuisd: **Boekhoudpakket** (CSV-export-keuze, `accounting_export_format`),
**Boekhoudexport** (CSV-download-link) en **Boekhoudkoppeling** (de API-connect-flow
met provider-keuze, OAuth/SnelStart-maatwerksleutel, sync-frequentie, test/ontkoppel).
Dit was een behavior-neutral verplaatsing; de connect-flow en CSV-export werken
identiek aan voorheen.

Sinds COMMIT_3 staat onderaan (alleen bij een actieve koppeling) de **Grootboek-
koppeling per rubriek**: per distinct `ProductCategory.ledger_category` een dropdown
met de grootboeken uit de provider-cache. Voor Moneybird is de auto-match als
suggestie voorgevuld. Pakketten met een inrichtkaart (Exact, SnelStart; ADR-0022) zien deze
editor niet en kiezen hun rekeningen in de boekhoudwizard.
Sinds 10c (2 dec 2026) geldt dat ook voor Moneybird: de kaart heet daar "Lijsten en oude
boekingen" en houdt alleen verversen, rekening 1600 en de bitcoin-grootboekrekening over; de
kaarten "Kasboek voor de dagomzet" en "Bitcoin-betalingen" zijn weg. Zie `boekhoudwizard.md`.
Opslaan gaat fail-closed.

## Waarom

De boekhoud-instellingen zaten verspreid in de Facturatie-tab, die daardoor te vol
werd en meerdere losse forms had. Een eigen tab maakt de boekhouding-flow
overzichtelijk en maakt ruimte voor de provider-brede grootboek-mapping-editor.
Achtergrond: `docs/plans/PLAN_BOEKHOUDING_TAB_EN_MAPPING.md`.

## Waar de code leeft

- View: `core/views_settings_boekhouding.py` - `BoekhoudingSettingsView(SettingsTabView)`, `tab_slug="boekhouding"`. `get_tab_context` levert `accounting_config` + `accounting_failed_count`, bij een actieve koppeling ook `ledger_options` + `ledger_rows`, en sinds bitcoin-factuur-betaling ook de bitcoin-tegenrekening-context (gekozen rekening + opties uit `fetch_financial_accounts`-cache); `handle_post` verwerkt `BoekhoudingForm`. `accounting_failed_count` telt zowel `failed` als `failed_permanent` (via `FAILED_SYNC_STATUSES`), consistent met het belletje en de doorklik; zie `docs/features/boekhoud-sync-zichtbaarheid.md`.
- Registratie: `core/views_settings.py` (`TAB_REGISTRY`) + `core/views_settings_base.py` (`SETTINGS_SIDEBAR`, groep "Bedrijf").
- Template: `templates/settings/_tab_boekhouding.html` (Boekhoudpakket/Boekhoudexport/Boekhoudkoppeling-kaarten + `accountingCard`-Alpine + `{% include "settings/_tab_facturatie_snelstart.html" %}` + de mapping-editor-kaart + sinds bitcoin-factuur-betaling de kaart "Bitcoin-betalingen" met tegenrekening-keuzelijst en "Rekeningen ophalen/verversen"-flow). `static/js/settings-accounting.js` bevat naast `ledgerMappingCard` ook het refresh-component van die kaart (geladen door `settings.html` bij `active_tab == 'boekhouding'`); `accountingCard` blijft inline. Include-branch in `templates/settings/settings.html`.
- Form: `BoekhoudingForm` (`core/forms.py`) met `accounting_export_format` (verhuisd uit `FacturatieForm` in COMMIT_2).
- Mapping-helper: `orders/services/accounting_ledger_options.py` — `ledger_options(config)` (provider-brede dropdown-opties uit de cache) + `ledger_mapping_rows(config, tenant)` (één rij per distinct `ledger_category`).
- Mapping-save (fail-closed): `orders/views/accounting_settings_api.py` `accounting_save_ledger_mapping` (URL `orders:accounting_save_ledger_mapping`, JSON POST, `@role_required(OWNER)`).
- Cache-refresh (ververs-knop): `orders/services/accounting_ledger_refresh.py` `refresh_ledger_accounts(config)` (provider-dispatch, empty-guard, raakt de mapping nooit aan); view `accounting_refresh_ledger` in `orders/views/accounting_settings_api.py` (URL `orders:accounting_refresh_ledger`, POST, `@role_required(OWNER)`). Alpine `ledgerMappingCard.refresh()` in `static/js/settings-accounting.js`. Zie `docs/features/ververs-grootboeklijst.md`.
- AJAX-endpoints (overige ongewijzigd): `orders/views/accounting_settings_api.py` (test/disconnect/sync-frequency/auto-book), `orders/views/accounting_oauth.py` (OAuth + SnelStart-connect/select-admin).
- Read-side `accounting_export_format` + `ledger_accounts_mapping` (ongewijzigd): `orders/views/reports_*`, Moneybird `push_daily_revenue`; Exact en SnelStart boeken de dagomzet vanaf de boekingenlijst met de keuzes uit de boekhoudwizard (`exact_daily_revenue.build_list_booking`, `current_setup`), niet met `ledger_accounts_mapping`.

## Mapping

De grootboek-mapping leeft in `AccountingConfig.credentials["ledger_accounts_mapping"]`
als dict `{ledger_category: provider-grootboek-id}`. De vrije-verkoop "Diversen-knoppen"
hergebruiken deze rubrieken: een preset kiest zijn grootboek uit dezelfde
`ledger_category`-codes, zodat een los bedrag op een al gemapte grootboek boekt (zie
`docs/features/vrije-verkoop.md`). Naast de productcategorie-rubrieken
bevat de dict drie vaste systeem-sleutels (geen `ledger_category`): `1300` (Tussenrekening/
debiteuren, Mollie-omzet), `1600` (Te betalen btw) en `kas` (kasboek, contante/cod-omzet).
De bakker kiest deze sinds de zelfbediening-feature zelf in de UI (subsectie "Vaste
systeemrekeningen", alleen Moneybird); voorheen werden ze via de server-shell gezet.
De opslag-view bewaart die sleutels via een **merge**
(`{**system, **cleaned}`) i.p.v. een replace, zodat ze niet wegvallen als de bakker de
boekhouding-tab opnieuw opslaat. De dropdown-bron verschilt per provider (afgehandeld in
`ledger_options`):

| Provider | credentials-cache-key | nummer-veld | naam-veld | id-veld |
|---|---|---|---|---|
| Moneybird | `ledger_accounts` | `account_id` | `name` | `id` |
| Exact | `ledger_accounts` | `code` | `name` | `id` |
| SnelStart | `ledger_accounts_cache` | `nummer` | `omschrijving` | `id` |

SnelStart-veldnamen (`nummer`/`id`) zijn deels bevestigd via de bestaande test-fixture
(`tests_snelstart_setup.py`: `/grootboeken` levert `{"id", "nummer"}`), maar blijven een
mock; bevestig via E2E op de feature-server met echte SnelStart-data vóór merge naar main.

## Auto-match bij koppelen (COMMIT_4)

Bij het koppelen draait `_auto_match_ledger_accounts` (`orders/views/accounting_oauth.py`)
voor alle drie de providers, zodat de tenant een voorgevulde mapping krijgt om in de editor
na te kijken. De grootboek-fetch zelf is sinds COMMIT_1 (de ververs-feature) geëxtraheerd naar
`fetch_ledger_accounts` in de provider-laag (`orders/services/providers/moneybird.py`, `exact.py`,
`orders/services/accounting_snelstart_setup.py`); `accounting_oauth.py` roept die aan i.p.v. inline
te fetchen. De auto-match blijft in `accounting_oauth.py` (connect-only):
- Moneybird (OAuth): match `account_id` -> `id`.
- Exact (OAuth): match `code` -> `id`.
- SnelStart (maatwerksleutel-connect, `accounting_settings_api.accounting_snelstart_connect`):
  match `nummer` -> `id`, aangeroepen na de metadata-cache.

Fail-closed: matcht een rubrieknummer niet, dan komt het niet in de mapping (geen
willekeurige koppeling). De koppeling slaagt ook met een lege mapping; de tenant vult
die dan handmatig in de editor.

`_validate_ledger_mapping` (`orders/services/accounting_sync.py`) dekt sinds COMMIT_4 ook
SnelStart: een lege mapping bij de dagomzet-sync raised upfront (naast de bestaande
per-categorie hard-fail in `push_daily_revenue`), zodat er nooit een halve boeking ontstaat.

## Fail-closed opslag

`accounting_save_ledger_mapping` valideert elke key (moet een `ledger_category` van
deze tenant zijn) en elke niet-lege value (moet in `ledger_options(config)` zitten,
d.w.z. de cache van deze tenant). Eén ongeldige key/value → 400 en niets opgeslagen
(geen halve mapping, geen id-injectie, geen cross-tenant id). Lege value = rubriek
niet ingesteld → overgeslagen. ADR-0002: dynamische dict → expliciete validatie i.p.v.
een rigide Form.

## OAuth niet ingesteld op de server

Ontbreekt `MONEYBIRD_CLIENT_ID`/`MONEYBIRD_REDIRECT_URI` (of de Exact-tegenhangers) op een server,
dan stuurt de koppelknop de bakker niet meer met een lege app-sleutel naar de provider:
`build_accounting_authorize_url` geeft `AccountingOAuthNotConfiguredError` vóór er een state-nonce
ontstaat, en de start-views (Instellingen en onboarding) tonen "De koppeling met Moneybird is op deze
server nog niet ingesteld." Gevonden op de feature-server (5 okt 2026), die geen eigen Moneybird-app
heeft en waar het terugadres op de prod-default `madeflow.nl` stond.

## Edge cases

- Geen actieve koppeling → editor verschijnt niet.
- Gekoppeld, geen categorieën met `ledger_category` → empty-state met link naar producten.
- Lege grootboek-cache → "Geen grootboeken opgehaald"-melding.
- Opgeslagen id niet meer in de cache (na provider-wissel) → save weigert die value.
- Ververs grootboeklijst: lege/mislukte provider-respons (0 rekeningen) → empty-guard laat de bestaande cache staan en geeft een nette fout; de mapping blijft onaangetast.
- Ververs met niet-opgeslagen dropdown-wijzigingen → Alpine toont eerst een browser-confirm voordat de pagina herlaadt.

## Hoe testen

```bash
python manage.py test core.tests_settings_boekhouding orders.tests_accounting_ledger \
  core.tests_settings_facturatie core.tests_forms orders.tests_snelstart_setup \
  orders.tests_accounting_sync core.tests_settings_router \
  orders.tests_accounting_settings orders.tests_moneybird_sync orders.tests_exact_sync --keepdb -v1
```

Tab + shell + verhuizing (`core.tests_settings_boekhouding`, `core.tests_settings_facturatie`,
`core.tests_forms`, `core.tests_settings_router`):
- `test_get_renders_moved_cards_for_owner`, `test_koppeling_card_shown_when_accounting_enabled`,
  `test_koppeling_card_hidden_when_accounting_disabled` — render van de verhuisde kaarten.
- `test_post_saves_accounting_export_format`, `test_post_empty_clears_export_format` — Boekhoudpakket-keuze.
- `test_non_owner_denied_get`, `test_non_owner_denied_post`, `test_anonymous_redirected` — role-gate.
- `test_boekhouding_in_valid_tabs`, `SettingsRouterSmokeTest` — registratie/routing.
- `SettingsFacturatieTests.test_accounting_cards_no_longer_on_facturatie`,
  `test_facturatie_tab_has_no_separate_accounting_form`,
  `test_full_form_save_preserves_invoice_prefix` — regressie verhuizing + invoice_prefix-fix.
- `BoekhoudingFormTests` (`core.tests_forms`) — valid/invalid `accounting_export_format`.

Mapping-editor + fail-closed save (`orders.tests_accounting_ledger`):
- `LedgerOptionsHelperTests` — `ledger_options` per provider (Moneybird/Exact/SnelStart),
  lege cache, item zonder id, `ledger_mapping_rows` distinct per rubriek.
- `SaveLedgerMappingTests` — happy path, lege value overgeslagen, onbekende rubriek geweigerd,
  id niet-in-cache geweigerd, één foute value blokkeert hele save, lege cache weigert,
  stale id na provider-wissel geweigerd.
- `SaveLedgerMappingIsolationTests` — tenant A kan B's grootboek-id niet zetten.
- `LedgerEditorRenderTests` — rij voorgevuld, empty-state zonder categorieën,
  lege-cache-melding, geen editor zonder actieve koppeling.

SnelStart auto-match + upfront-validatie (`core.tests_snelstart_setup`, `orders.tests_accounting_sync`):
- `SnelstartConnectViewTests.test_connect_auto_matches_ledger_accounts`,
  `test_connect_no_matching_categories_empty_mapping` — auto-match bij connect.
- `SyncDailyRevenueLedgerValidationTests.test_fails_with_empty_mapping_snelstart` (+ moneybird/exact)
  — `_validate_ledger_mapping` dekt snelstart.

## Niet doen

- Geen migratie / datamodel-wijziging (mapping leeft in `credentials` JSONField).
- Geen nieuwe CSS-classes; hergebruik `.card`/`form-*`.
- Geen wijziging aan de provider-services `push_daily_revenue` of de OAuth-auto-match (dat is COMMIT_4).

## Verstuurkeuze en de dagomzet (boekingenlijst, stap 10b)

Bij een pakket dat de dagomzet vanaf de boekingenlijst verstuurt (`sends_from_list`; Exact en SnelStart) staat onder "Automatisch synchroniseren" een extra regel: de keuze geldt alleen voor facturen en de dagomzet gaat elke nacht, behalve bij "Uit". De view geeft daarvoor `daily_revenue_from_list` mee (`core/views_settings_boekhouding.py`). Test: `VerstuurkeuzeDagomzetTests` in `core/tests_settings_boekhouding.py`. Zie `docs/features/boekingenlijst.md`.

## Koppelkaart zonder schakelaar (3 dec 2026)

De kaart Boekhoudkoppeling staat er als `Tenant.accounting_enabled` aan is, of zolang er een actieve koppeling is (`BoekhoudingSettingsView._is_connected`). Zo is Ontkoppelen altijd bereikbaar. Zonder de schakelaar boekt MadeFlow nog steeds niets. Test: `core.tests_settings_boekhouding`.
