# Zelf-bediening systeemrekeningen (1300/1600/kas)

## Wat

De dagomzet-boeking heeft naast de omzet-rubrieken (8001/8002, al via de UI
instelbaar) drie vaste systeem-grootboekrekeningen nodig. Deze feature maakt die
drie zelf instelbaar door de bakker:

- `1300` - Tussenrekening / debiteuren (debet voor online/Mollie-omzet)
- `1600` - Te betalen btw (btw-afdracht)
- `kas` - Kasboek (debet voor contante en afhaal-omzet)

**Vakje vs gekozen rekening**: de drie sleutels (`1300`/`1600`/`kas`) zijn vaste
rollen ("vakjes"), geen echte grootboeknummers. De bakker kiest per vakje zelf de
echte grootboekrekening uit zijn eigen dropdown (de provider-cache). Zo blijft de
sleutel stabiel terwijl de gekozen rekening per tenant verschilt.

## Waarom

Tot nu toe zette de productowner deze drie sleutels via de server-shell. Daarmee is de
dagomzet-koppeling niet zelf-onboardbaar. Met deze feature richt elke bakker met
een Moneybird- of Exact-koppeling zichzelf volledig in: van "de productowner richt het in"
naar "elke bakker richt zichzelf in" (SaaS-hefboom).

## Waar de code leeft

- **Gedeelde constante** `SYSTEM_LEDGER_KEYS` (+ afgeleide `SYSTEM_LEDGER_KEY_SET`)
  in `orders/services/accounting_ledger_options.py`. Enige bron voor de drie
  sleutels + hun label/hint; validatie en UI putten hier allebei uit.
- **Helper** `system_ledger_rows(config)` in hetzelfde bestand: bouwt per sleutel
  een rij `{key, label, hint, current_id}` met `current_id` uit
  `config.credentials["ledger_accounts_mapping"]`.
- **Save-view** `accounting_save_ledger_mapping` in
  `orders/views/accounting_settings_api.py`: een key is geldig als hij een
  tenant-rubriek is OF in `SYSTEM_LEDGER_KEY_SET` zit. Waarde-validatie tegen de
  provider-cache (`ledger_options`) en de merge-guard blijven ongewijzigd.
- **Context** `core/views_settings_boekhouding.py` → `get_tab_context`: voegt
  `system_ledger_rows` toe aan de tab-context, maar alleen als de koppeling actief
  is én `provider in ("moneybird", "exact")`. SnelStart/geen koppeling → lege lijst
  (provider-gate in de view, niet in het template).
- **Template + Alpine** `templates/settings/_tab_boekhouding.html`: subsectie "Vaste
  systeemrekeningen" boven de rubriekrijen, alleen als `system_ledger_rows` niet leeg
  is, met een dunne divider ertussen. Elke systeem-select heeft
  `id="ledger_sys_<key>"` + `data-ledger-system="<key>"`. De gate-volgorde is
  herschikt (`not ledger_options` eerst) zodat de systeemrijen ook tonen als er nog
  geen productrubrieken zijn (zelf-onboarding vóór categorieën). De Alpine-component
  `ledgerMappingCard` is sinds de ververs-feature geëxtraheerd uit het template naar
  `static/js/settings-accounting.js` (geladen door `settings.html` bij `active_tab == 'boekhouding'`).
  `save()` verzamelt naast `select[data-ledger-category]` ook `select[data-ledger-system]` in
  dezelfde mapping-dict (één POST, één opslaan-knop, één toast); de component heeft ook `refresh()`
  (ververs-knop, raakt de mapping niet aan) en `dirty`-tracking (confirm bij niet-opgeslagen wijzigingen).

## Read-side (ongemoeid)

De boeklogica leest de sleutels exact: `moneybird.py:320/321/385` en
`exact.py:171/172/236` (`mapping.get("kas"/"1300"/"1600", ...)`). `push_daily_revenue`
blijft ongewijzigd en faalt al fail-closed bij een ontbrekende sleutel.

## Hoe testen

`python manage.py test orders.tests_accounting_ledger`. Relevante klassen:

- `SaveLedgerMappingTests`: systeemsleutel-happy path, onbekende sleutel,
  cache-miss, lege waarde, gemengde POST, merge-guard-regressie.
- `SaveLedgerMappingIsolationTests`: cross-tenant grootboek-id als systeemwaarde
  geweigerd.
- `SystemLedgerRowsHelperTests`: drie rijen uit de gedeelde constante, `current_id`
  gevuld + leeg.
- `LedgerEditorRenderTests`: `test_system_rows_render_prefilled_for_moneybird`,
  `test_system_rows_absent_for_snelstart` (borgt keuze A2), `test_system_rows_absent_when_not_connected`,
  `test_system_select_value_saved_via_view` (systeem-select gaat via de gezamenlijke POST mee).

## Wat niet doen

- **SnelStart krijgt geen systeemrijen.** SnelStart leest deze drie sleutels niet
  (`snelstart.py` heeft geen `1300`/`1600`/`kas`), dus UI ervoor zou dode/verwarrende
  UI zijn.
- **De merge-guard niet weghalen.** Hij bewaart systeemsleutels die niet in een
  POST zitten (partials/oude flows); zonder hem breekt de dagomzet fail-closed.
- **Geen tweede hardcoded sleutel-lijst.** `SYSTEM_LEDGER_KEYS` is de enige bron.
