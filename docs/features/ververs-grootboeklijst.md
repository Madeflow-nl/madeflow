# Ververs grootboeklijst

## Wat het doet
In de Boekhouding-tab (Instellingen) staat bij de grootboek-mapping-editor een knop
"Ververs grootboeklijst" links van "Koppeling opslaan". Een klik haalt de
keuzelijst met grootboekrekeningen opnieuw uit het boekhoudpakket (Moneybird,
Exact of SnelStart) en herlaadt de pagina, zodat een rekening die de bakker net in
zijn pakket aanmaakte direct in de dropdowns staat. Zijn al gemaakte koppelingen
(1300/1600/kas en de categorie-rubrieken) blijven daarbij exact staan.

## Waarom het bestaat
De keuzelijst is een snapshot dat bij het koppelen eenmalig is opgehaald.
Rekeningen die de bakker daarna aanmaakt (bewezen op Korenschoof: een Mollie-tussenrekening
voor systeemsleutel 1300 was nieuwer dan de cache) verschenen niet in de dropdown,
waardoor de enige uitweg een volledige herkoppeling was - en die wist via de
auto-match juist de zelf-ingestelde koppelingen. De ververs-knop lost dat op zonder
herkoppeling en zonder de mapping aan te raken.

## Waar de code leeft
- `orders/services/accounting_ledger_refresh.py` → `refresh_ledger_accounts(config)`:
  provider-dispatch naar de juiste `fetch_ledger_accounts` (COMMIT_1), empty-guard,
  `config.save()`, geeft het aantal terug. Raakt de mapping nooit aan.
- `orders/views/accounting_settings_api.py` → `accounting_refresh_ledger`: thin
  POST-view (`@require_POST` + `@login_required` + `@role_required(OWNER)`),
  delegeert volledig aan de service, JsonResponse `{success, count, error}`.
- `orders/urls.py` → route `settings/api/accounting/refresh-ledger/`
  (name `accounting_refresh_ledger`).
- `templates/settings/_tab_boekhouding.html` → de ververs-knop + `data-refresh-url`
  + `@change="dirty = true"` op de dropdowns.
- `static/js/settings-accounting.js` → Alpine-component `ledgerMappingCard`
  (`save` + nieuwe `refresh`); geladen door `settings.html` bij `active_tab == 'boekhouding'`.
- `orders/tests_accounting_settings.py` → `RefreshLedgerAccountsServiceTests`,
  `RefreshLedgerAccountsIsolationTests`, `AccountingRefreshLedgerEndpointTests`.

## Hoe je het test
```
python manage.py test orders.tests_accounting_settings orders.tests_accounting_ledger --keepdb
```

Test namen:
- `test_happy_updates_cache_and_returns_count` - verse fetch overschrijft de cache, geeft het aantal terug.
- `test_mapping_untouched_byte_for_byte` - de mapping (1300/1600/kas + categorie) blijft exact gelijk na een refresh.
- `test_empty_guard_keeps_cache_and_raises` - lege fetch laat de bestaande cache staan en geeft een fout.
- `test_provider_error_propagates_cache_and_mapping_intact` - provider-fout raakt cache noch mapping.
- `test_non_owner_403` - niet-owner POST krijgt 403, niets gewijzigd.
- `test_refresh_does_not_touch_other_tenant` - verversen op tenant A laat tenant B ongemoeid.

## Wat je hier niet moet doen
- **Niet** `_auto_match_ledger_accounts` of `ledger_accounts_mapping` aanraken in de
  refresh-pad. Auto-match hoort alleen bij connect; bij refresh zou het de
  zelf-ingestelde 1300/1600/kas + categorie-koppelingen wissen. Dit is de hele reden
  dat de feature bestaat.
- **Niet** de empty-guard uit de service halen. De gedeelde `fetch_ledger_accounts`
  (COMMIT_1) overschrijft de cache met `[]` bij een lege respons; de guard die een
  hapering de dropdown niet laat wissen zit hier in de service, niet in de fetch.
- **Niet** opslag-logica toevoegen aan de refresh; verversen is puur cache. De mapping
  opslaan loopt via `accounting_save_ledger_mapping` (een aparte view).
- Let op: de fetch schrijft de cache-key in-place in `config.credentials` vóór hij
  returnt; de empty-guard snapshot daarom de oude cache en herstelt 'm bij een lege
  respons. SnelStart gebruikt cache-key `ledger_accounts_cache`, Moneybird/Exact
  `ledger_accounts`.
