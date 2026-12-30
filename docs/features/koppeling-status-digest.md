# Koppeling-status in de dagelijkse digest

## Wat

Een statusblok in de bestaande operator-digest (de mail die elke ochtend naar
`PLATFORM_DIGEST_EMAIL` gaat) dat per LIVE-bakker laat zien of elke externe
koppeling (Google Business Profile, boekhouding, pinterminal, bitcoin-ruimte)
gekoppeld en gezond is. Groen ("gezond"), rood ("stuk"), grijs
("niet-gekoppeld"), en voor koppelingen die op een opgeslagen meting leunen ook
oranje ("verouderd").

## Waarom

Geruststelling in 1 oogopslag voor de operator: draait alles, of moet ik ergens
naar kijken? Een koppeling die stuk staat wordt vanzelf zichtbaar zonder aparte
alarmmail, cron of nieuw datamodel. Een verlopen koppeling is geen drama (de
bakker-klant merkt er niets van), dus dit is bewust een rustige meeliftende
melding, geen alarm.

## Waar de code leeft

- **Service** `core/services/integration_health.py`: read-only. Bepaalt per
  LIVE-tenant per koppeling de status op basis van ALLEEN lokale DB-velden
  (geen externe API-call). Lichte registry (`COUPLINGS`): een derde koppeling
  toevoegen is later 1 entry. Bounded queries, geen N+1 over tenants.
- **Digest-uitbreiding**: `notifications/services/mail_digest.py` -
  `MailDigestData` heeft een `couplings`-veld (lijst `CouplingStatus`) plus een
  property `couplings_by_tenant` die per bakker groepeert (`TenantCouplings`).
  `build_mail_digest` vult `couplings` via `build_integration_health()` in
  dezelfde bounded-query-aanpak.
- **Template**: `templates/emails/platform_mail_digest.html` rendert het
  "Koppelingen"-blok (na de totalen-strip), per bakker een regel per koppeling
  met label + stoplicht-hex (groen `#6b8e5a` / rood `#c17a6b` / grijs
  `#9a8d7e`) en een tekstlabel ernaast. Lege staat: "Geen koppelingen actief."

## Hoe "stuk" wordt bepaald

- **Google**: `GoogleBusinessConfig.is_active` aan én `last_error != ""`
  (`core/models/google_business.py`). Gezet bij elke sync-poging.
- **Boekhouding**: `AccountingConfig.is_active` aan én (`last_error != ""` óf
  een gefaalde-factuur-aantal > 0). Gefaalde facturen via dezelfde canonieke
  bron als de bakker-Alert: `Invoice.accounting_sync_status in
  FAILED_SYNC_STATUSES` (`orders/models/invoice.py`, gebruikt door
  `alerts/services.py`). Zo kunnen operator-blok en bakker-Alert nooit
  tegenspreken.
- **Pinterminal**: lokale `MollieTerminal`-rijen. Minstens één `last_status="active"`
  = gezond; alleen gekoppelde offline/inactive terminals = stuk; geen gekoppelde
  terminal = niet-gekoppeld. Er is bewust geen Mollie-call vanuit de digest.

- **Bitcoin-ruimte**: de laatst gemeten Lightning-ontvangstruimte
  (`TenantPaymentSettings.btcpay_inbound_sats`, gevuld door
  `reconcile_btcpay_invoices`). Onder `BITCOIN_INBOUND_LOW_SATS` of op nul =
  stuk; nooit gemeten = niet-gemeten (grijs, "Niet gemeten": bitcoin staat aan en
  betalen werkt, alleen de meting ontbreekt; die is opt-in en vraagt een aparte
  node-sleutel). Bewust niet "niet-gekoppeld": de digest van 15 okt 2026 las
  Graanwinkel De Halm daardoor als zonder bitcoin.

`is_active=False` = "niet-gekoppeld" (grijs, geen rood). Een bakker zonder enige
config voor een koppeling verschijnt simpelweg niet voor die koppeling.

## Verouderd: waarom er tóch een oranje laag is

Een koppeling die een *opgeslagen* meting leest in plaats van live te meten, moet
zijn eigen ouderdom kennen. Anders blijft de laatst bekende waarde groen staan
terwijl er allang niets meer gemeten wordt, en is "gezond" niet te onderscheiden
van "al een tijd niets gehoord".

Aanleiding: in de nacht van 30 op 31 aug 2026 lag de bitcoin-node vanaf 17:25
plat en ging de datadrive verloren. De digest van 00:05 toonde een gezonde
bitcoin-rij, op een meting van zeven uur oud. Dezelfde fout als bij de
deadman-banner in juni 2026, die toen is opgelost door "uit" apart te tonen in
plaats van hem als groen mee te tellen.

`_is_stale(checked_at, max_age)` in `core/services/integration_health.py` is de
herbruikbare vorm. `MEASUREMENT_MAX_AGE` staat op 2 uur: de reconcile-cron draait
elk half uur, dus vier gemiste rondes voordat de rij zijn mond houdt. `None`
(nooit gemeten) telt niet als verouderd; dat is `niet-gemeten` met een eigen
melding.

Verouderd is niet-pagend, net als niet-gekoppeld. Het stopt alleen met groen
claimen terwijl de bron blind is.

## Hoe testen

`python manage.py test core.tests_services_integration_health notifications.tests.test_mail_digest`
(vereist `DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test` in deze
worktree).

- **Service** (`core/tests_services_integration_health.py`,
  `IntegrationHealthServiceTests`): happy (beide gezond), Google-stuk,
  boekhouding-stuk (aantal in reden), `failed_permanent`, niet-gefaalde
  facturen, niet-gekoppeld, tenant-isolatie (2x), fail-closed,
  query-budget (`test_query_budget_is_bounded`, 9 queries: Google-configs,
  accounting-configs, gefaalde facturen, gefaalde dagomzet, drift-alerts,
  drift-achterstand, payout-alerts, pinterminal-tenants, pinterminal-terminals).
- **Digest** (`notifications/tests/test_mail_digest.py`,
  `MailDigestCouplingsTests`): groene + rode tenant in `couplings`,
  niet-gekoppeld = grijs, tenant-isolatie via de service, render-check op
  "Koppelingen" en op de lege staat. Query-budget:
  `test_bounded_queries_no_n_plus_one` (vast 15; de koppeling-status levert er 9).
  Elke nieuwe bounded query in `integration_health` verhoogt beide budgetten:
  bewust bijstellen, nooit de assert weghalen.

## Wat NIET doen

- Geen alarm/aparte mail, geen cron, geen nieuw model, geen migratie.
- Geen externe API-call (puur lokale velden).
- Geen stale-laag op `AccountingConfig.last_sync_at` (kolom is dood, nergens
  geschreven). Gebruik `FAILED_SYNC_STATUSES` + `last_error`. Dit is geen bezwaar
  tegen staleness als zodanig: `_is_stale` mag alleen op een tijdstempel dat
  aantoonbaar geschreven wordt, en alleen bij een geslaagde meting.
- Geen stale-check op de pinterminal-rij zolang `MollieTerminal` geen
  meettijdstempel heeft; dat vraagt een migratie.
- Geen stale-check in de kassa (`pricing/services.py`): daar is fail-open
  bewust, met een klant aan de toonbank is een betaling die alsnog lukt beter
  dan een knop die weigert op een aanname.
- Geen query op `AccountingSyncLog` (heeft geen `tenant`-veld).
- Geen wijziging aan de bakker-UI (`_tab_google.html` / `_tab_boekhouding.html`).
