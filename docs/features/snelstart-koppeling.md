# SnelStart-koppeling

Roadmap + bouwhistorie: `docs/plans/PLAN_SNELSTART_PARITY.md`.

## Wat

Boekhoudkoppeling die MadeFlow-facturen, creditfacturen en dagomzet als
verkoopboekingen naar SnelStart pusht. Doel: een factuur landt als afletterbare
openstaande post per relatie (klant) in SnelStart, met het MadeFlow-factuurnummer
in het juiste veld, zodat een bank-MT940-import in SnelStart automatisch aflettert.

SnelStart maakt verkoop*boekingen*, geen facturen (API-beperking). Per-provider
mapping bouwt voort op de gedeelde `parse_recipient_snapshot()`-helper — zie
`docs/features/boekhoudkoppeling-providers.md`.

## Waarom

Tenants die SnelStart gebruiken moeten dezelfde kwaliteit koppeling krijgen als
Moneybird-tenants. De oorspronkelijke SnelStart-provider pushte boekingen zonder
relatie en zonder factuurnummer-veld: niet afletterbaar, alleen een omschrijving.
Parity-werk brengt relatie-dedup, factuurnummer, token-TTL, metadata-caches en een
geleide connect-flow naar SnelStart-niveau.

## Waar de code leeft

- Lifecycle-webhook: `orders/views/snelstart_webhook.py` (`webhooks/snelstart/lifecycle/`, `@csrf_exempt` + `@ratelimit`, accept-all stub voor de partner-aanvraag; live op prod sinds v2.15.4).
- Provider: `orders/services/providers/snelstart.py`
  - `push_relation(config, recipient_data) -> str` — create-or-find relatie op email (GET-eerst dedup, dan POST `/relaties`).
  - `_find_relation_by_email(config, email) -> str | None` — OData `$filter` op email, URL-encoded.
  - Facturen en creditnota's: `snelstart_invoices.py` (zie de sectie Facturen en creditnota's als verkoopboeking); de oude `push_booking`/`push_credit_note` zijn weg (30 nov 2026).
- Caller: `orders/services/accounting_sync.py` `sync_invoice` (ongewijzigd; `recipient` zit al in `Invoice.to_export_dict()`).
- Token: `_fetch_bearer_token` vraagt het token bij de auth-server (`POST https://auth.snelstart.nl/b2b/token`, form `grant_type=clientkey&clientkey=<koppelsleutel>`, volgens de pagina Authenticatie van het ontwikkelaarsportaal) en leest `access_token` en `expires_in` uit het JSON-antwoord. `bearer_token_expires_at` (int epoch-seconden) is `now + expires_in - 300`; zonder `expires_in` 55 min. Het oude adres `POST /v2/token` bestond niet (404, leesproef 24 nov 2026). De subscription key gaat niet mee naar de auth-server. `_get_headers` refetcht proactief zodra `expires_at - now < 60`.
- Retry-helper: `_request_with_retry(method, url, headers, config, *, timeout=30, **kwargs)` doet 1x retry op 401 met verse token (`requests.request`-shape, zelfde als Moneybird's 429-helper). Alle calls behalve de token-fetch zelf lopen hierdoor.
- Metadata-fetch: `orders/services/accounting_snelstart_setup.py` `fetch_metadata(config) -> dict` haalt bij koppelen de administratie + btwtarieven + grootboeken op (3 GETs via `_request_with_retry`). Een koppelsleutel hoort bij precies één administratie en SnelStart kent geen `/administraties` (404); `_fetch_administration` leest `GET /v2/companyInfo` (`administratieIdentifier`, `administratieNaam`) en geeft een lijst van één. Zonder administratie-id: fout. Fail-closed: faalt één GET, dan raise (geen halve cache). De connect-view (`accounting_settings_api.accounting_snelstart_connect`) schrijft het resultaat als plain dict-keys in `credentials`.
- Connect-flow (UI): bovenaan de knop "Koppel met SnelStart" (view `accounting_snelstart_activate`, zie de sectie Koppelen via SnelStart); daaronder als alternatief de maatwerksleutel. `SnelStartConnectForm` + `SnelStartSelectAdminForm` (`orders/forms.py`), views `accounting_snelstart_connect` (koppelt via `connect_with_key`) + `accounting_snelstart_select_admin` (`accounting_settings_api.py`), partial `templates/settings/_tab_facturatie_snelstart.html` (Alpine `snelstartConnect` state-machine; sinds de Boekhouding-tab-verhuizing ge-include vanuit `_tab_boekhouding.html`, bestandsnaam ongewijzigd). Platform-sleutel via `settings.SNELSTART_PRIMARY_KEY`.
- Auto-match bij connect: `accounting_snelstart_connect` draait `_auto_match_ledger_accounts` (`key_field="nummer", value_field="id"`) na de metadata-cache, zodat SnelStart net als Moneybird/Exact een voorgevulde grootboek-mapping krijgt om in de mapping-editor na te kijken. Zie `docs/features/boekhouding-instellingen-tab.md`.
- Dagomzet: `push_daily_revenue` zet per categorie een `grootboekId` uit `credentials["ledger_accounts_mapping"]` (zie sectie Mapping). De BTW-status-code-plumbing voor de connect-view zit op `AccountingSyncError.status_code` (`core/exceptions.py`).

## Mapping (BTW + grootboek)

- BTW: `_map_vat_code(config, rate)` zoekt het MadeFlow-tarief op in `credentials["tax_rates_cache"]` (geen hardcoded map meer). Het tarief wordt genormaliseerd naar een percentage (`"0.21"` -> 21.0, `"21.0"` -> 21.0) en gematcht op `btwPercentage`; de bijbehorende `btwSoort` wordt teruggegeven. Geen cache of geen match -> `AccountingSyncError` (fail-closed, geen fallback - geen live tenants).
- Grootboek (dagomzet): `push_daily_revenue` zoekt per `category_breakdown`-entry het grootboek op in `credentials["ledger_accounts_mapping"]` (key = `ledger_category`, dezelfde mapping die Moneybird gebruikt) en zet `grootboekId` in elke `boekingsregel`. Ontbreekt de mapping voor een categorie -> `AccountingSyncError` met de categorie-naam (hard-fail, geen halve boeking). De BTW-code komt uit `_map_vat_code` op de afgeleide rate (`tax/excl_vat`), niet meer uit een heuristische rate-bucketing. **Let op:** de invoer-UI voor `ledger_accounts_mapping` bestaat (nog) niet voor enig pakket; tot die er is moet de mapping via de shell/DB gevuld worden (geen live SnelStart-tenants, dus nu geen blokkade). Facturen gebruiken deze mapping niet: `snelstart_invoices.py` neemt de omzetrekening per tarief uit de inrichting.
- Relatie-payload `/relaties`: `relatiesoort: ["Klant"]`, `naam`, `email`.
- Verkoopboeking-payload `/verkoopboekingen`: zie de sectie Facturen en creditnota's als verkoopboeking (proef 30 nov 2026).

### Metadata-cache in `credentials` (sinds COMMIT_3)

Bij koppelen schrijft de connect-view vier **plain** dict-keys (geen secrets, dus niet via `set_secret`):

- `administrations_cache` — lijst administraties uit `GET /administraties`.
- `tax_rates_cache` — lijst btwtarieven uit `GET /btwtarieven` (bron voor `_map_vat_code`).
- `ledger_accounts_cache` — lijst grootboeken uit `GET /grootboeken` (bron voor COMMIT_5 ledger-mapping).
- `metadata_fetched_at` — ISO8601-string, voor een toekomstige "vernieuwen"-knop.

> **Leesproef 24 nov 2026** (testadministratie, maatwerksleutel): token, companyInfo, btwtarieven (19, velden `btwSoort`, `btwPercentage`, `datumVanaf`, `datumTotEnMet`) en grootboeken (233) werken met de echte code. Nog te verifiëren: exacte SnelStart-veldnamen
> (`klant.id` vs platte `relatieId`, casing `factuurnummer`, en de btwtarief-keys
> `btwPercentage`/`btwSoort`). Gekozen op basis van SnelStart B2B-API-kennis; nog
> niet tegen een live administratie bevestigd.

## Edge cases

- Geen email in snapshot: `push_relation` raised `AccountingSyncError` (fail-closed, geen naamloze relatie). Geen KVK-fallback.
- Email met `+`, spatie, quote of injectie-poging: OData-quote verdubbeld + hele filter URL-encoded.
- Dedup: tweede push naar dezelfde email hergebruikt de bestaande relatie (geen duplicate POST).
- Tenant-isolatie: `config` is per-tenant; elke API-call gaat met de subscription-key van die tenant.
- Token verlopen: TTL-cache van 55 min + proactieve refetch binnen 60s-marge in `_get_headers`. Daarnaast vangt `_request_with_retry` een server-side 401 (bv. vroege invalidatie of ge-spoofde `expires_at`) met 1 retry; tweede 401 -> `AccountingSyncError`, geen oneindige loop.
- Race-condition bij token-refresh: bewust last-writer-wins, geen lock. Twee parallelle syncs die beide refetchen schrijven elk een geldige token; de laatste write wint.
- Connect mislukt (verkeerde sleutels): `fetch_metadata` raised tijdens de connect-view; die zet `is_active=False` + `last_error` en schrijft géén cache. Geen halve koppeling die als "actief" geldt.
- BTW-tarief niet in cache (configuratiefout): `_map_vat_code` raised expliciet "koppel de administratie opnieuw" i.p.v. een stille verkeerde boeking.

## Connect-flow (sinds COMMIT_4)

Geleide flow met een Alpine state-machine (`currentStep`), scenario B (de tenant
levert alleen z'n maatwerksleutel; de primary_key is platform-breed):

```
Stap 1 (sleutel)  --connect-->  Stap 2 (testen, spinner ~1.2s)
                                      |
                 success met 1 admin  |  success met >1 admin
                      v                          v
                 Stap 4 (success)          Stap 3 (admin-keuze) --select--> Stap 4
                                      |
                                   fout (error_key)
                                      v
                 terug naar Stap 1 met fout-banner (ingevulde sleutel blijft)
```

**Error-keys** (view `accounting_snelstart_connect` mapt provider-status -> key, de
Alpine-component mapt key -> copy):

| Bron | error_key | HTTP | Copy |
|---|---|---|---|
| Form leeg / whitespace | `invalid_input` | 400 | "Vul je SnelStart-maatwerksleutel in." |
| Geen platform-sleutel (B2B nog niet rond) | `not_available` | 503 | "SnelStart-koppeling is nog niet beschikbaar. Neem contact op met MadeFlow." |
| SnelStart 401 | `invalid_key` | 400 | "De sleutel werkt niet. Controleer of je hem correct hebt gekopieerd uit SnelStart." |
| SnelStart 403 | `no_api_access` | 400 | "Je SnelStart-abonnement geeft geen API-toegang. inZicht of inControle nodig." |
| SnelStart 5xx | `unavailable` | 502 | "SnelStart is tijdelijk niet bereikbaar. Probeer over enkele minuten opnieuw." |

De `error_key`-mapping leunt op `AccountingSyncError.status_code` (gezet in
`_fetch_bearer_token`, `_request_with_retry` en `_fetch_list`).

Admin-keuze: bij 1 administratie wordt `selected_admin_id` meteen vastgelegd; bij
>1 doet `accounting_snelstart_select_admin` dat (gevalideerd tegen `administrations_cache`).

## Hoe testen

- `python manage.py test orders.tests_snelstart_sync orders.tests_snelstart_setup orders.tests_forms_snelstart orders.tests_snelstart_webhook --settings=bakery_backoffice.settings.test --keepdb -v1`
- `tests_snelstart_sync`: `PushRelationTests` (dedup + URL-encoding + leeg-email), `RelationTenantIsolationTests` (config-scoping), `PushBookingTests` / `PushCreditNoteTests` (relatie-id + factuurnummer in payload), `TokenRefreshTests` (TTL + 401-retry), `PushDailyRevenueTests` (grootboekId per regel + hard-fail bij ontbrekende mapping + BTW uit cache).
- `tests_snelstart_setup`: `FetchMetadataTests` (3 GETs + fail-closed), `MapVatCodeTests` (cache-lookup + per-tenant + fail-closed), `SnelstartConnectViewTests` (caching na connect, geen cache bij fout).
- `tests_forms_snelstart`: `SnelStartSelectAdminFormTests` (valid/invalid), `SnelStartConnectViewTests` (single/multi-admin, 0-admins, error_key per status, geen platform-key), `SnelStartSelectAdminViewTests` (opslaan + cache-validatie). De `SnelStartConnectForm`-form-tests zelf staan in `orders/tests_forms.py`.
- `tests_snelstart_webhook`: lifecycle-webhook (POST 200 + `received_at`, GET 405, oversized body).
- Browser-render-check: stap 1 + fout-banner zijn lokaal geverifieerd + smaak-akkoord (2026-05-29); happy-path stap 2-4 vereist een echte administratie en volgt bij de E2E.
- E2E op feature-server met test-administratie staat gepland voor de POST_COMMIT-fase (na SnelStart B2B-goedkeuring): zie `docs/plans/PLAN_SNELSTART_PARITY.md` sectie POST_COMMIT.

## Niet doen

- Geen `push_payment` voor SnelStart (norm = bank-MT940-afletter).
- Geen wijziging aan Moneybird/Exact-providers (parity-werk is SnelStart-only).
- Geen migraties (`credentials` is JSONField).
- Metadata-caches (tax_rates, ledgers, administraties) als plain dict-keys in `credentials`, niet via `set_secret` (geen Fernet-overhead op grote JSON).

## Boekingenlijst: de inrichting (PLAN_SNELSTART_LIJST, C2)

`orders/services/providers/snelstart_setup.py` vult de inrichtkaart voor SnelStart in dezelfde vorm als Exact (`setup_state`, `validate_setup`, `setup_missing`, `save_setup`, `fetch_lists`). Nog niet aangemeld bij de registry; dat volgt met het boeken (C3).

- Keuzelijsten: `GET /v2/dagboeken` (`soort`, `nummer`) en `GET /v2/grootboeken` (`grootboekfunctie`, `btwSoort`, `nonactief`), gecachet als `snelstart_journals` en `snelstart_accounts` in `credentials`. Een lege lijst laat de cache staan.
- Dagboek: een actief kasdagboek (`soort == "Kas"`). Contant komt in dat dagboek (`bedragOntvangen`), dus er is geen rekening voor contant te kiezen.
- Btw: per tarief alleen de omzetrekening. De btw-soort ligt vast (9% Laag, 21% Hoog, 0% Geen) en de rekening moet die soort kennen (BOE-0082). De btw-rekening volgt uit het tarief in SnelStart.
- Betaalrekeningen (pin, online, pin via de eigen pinterminal als de bakkerij een CCV- of Pin Vandaag-sleutel heeft, bitcoin als bitcoin aan staat) en fooi: actief, geen dagboekrekening (BOE-0075), btw-soort Geen.
- Wisselen van dagboek na een verzendpoging wordt geweigerd (`journal_locked`, plek = administratie-id + dagboek-id).
- Kiezen gaat sinds 10c (2 dec 2026) in de boekhoudwizard; die vraagt bij SnelStart geen verkoopboek en geen btw-codes. De kaart (`_tab_boekhouding_inrichtkaart.html`) toont alleen de stand.
- Tests: `orders/tests_snelstart_list_setup.py`. Live: lijsten en kaart-gegevens opgehaald uit de testadministratie (1 kasdagboek, 233 rekeningen).

## Boekingenlijst: boeken als kasboeking (PLAN_SNELSTART_LIJST, C3)

`orders/services/providers/snelstart_daily_revenue.py` bouwt per boekingsregel één kasboeking (`POST /v2/kasboekingen`), zoekt hem op en vergelijkt. Boekvorm en waarom: `docs/plans/PLAN_SNELSTART_LIJST.md`.

- Opbouwen (`build_list_booking`, puur): per omzetrekening en btw-soort de grondslag (credit, min-saldo debet), per tarief een btw-regel `AfTeDragenBtwType` met het btw-bedrag uit de regel, niet-contante boekgroepen debet op hun tussenrekening, contant als `bedragOntvangen` of `bedragUitgegeven`. Geen regels van nul, per regel één kant. Sluit het niet, of is een tarief of betaalwijze niet ingericht: fout, er gaat niets heen. Boekstuk `MF<id dagomzet>`.
- Opzoeken (`find_list_booking`): `GET /v2/kasboekingen?$filter=Boekstuk eq 'MF<id>'` (UpperCamelCase), gefilterd op het kasdagboek; daarna `GET /v2/kasboekingen/{id}` voor de vergelijking. **De lijst geeft btw-soort leeg en het btw-type als `TeVorderenBtwType` terug; de losse boeking klopt** (leesproef 24 nov 2026). Twee boekingen met hetzelfde boekstuk: geweigerd met de vraag de dubbele weg te halen. Leeg is echt leeg: zonder leesrecht geeft SnelStart 403.
- Boeken (`post_list_booking`): 201 met id is aangekomen; 400 geweigerd (met de foutcode van SnelStart); 401/403 geen toegang; 429 en geen verbinding zijn niet verstuurd; 5xx, time-out na versturen of een antwoord zonder id is "geen antwoord" (de verzenddeur zoekt dan eerst op).
- `orders/services/providers/snelstart_provider.py` vult de afspraak in (`daily_revenue_from_list`, `list_from_start`, `invoices` uit). Aangemeld in de registry; de oude SnelStart-takken in `accounting_sync.py` zijn weg (bevroren telling 35 -> 33). Facturen en creditfacturen wachten, zoals bij Exact. De boekhoudtab toont voor SnelStart de inrichtkaart in plaats van de rubriek-editor; de tekst "Nog geen rubrieken ingesteld" is daarmee niet meer bereikbaar.
- Live nagelopen in de testadministratie (24 nov 2026): een dag met 9%, 21%, fooi, pin, online en contant (MF99000001) geboekt en gelijk teruggevonden; herkansing vond hem terug zonder opnieuw te boeken; een min-correctie (MF99000002) geboekt en gelijk teruggevonden. De btw staat op 1670/1671 (af te dragen laag/hoog).
- Tests: `orders/tests_snelstart_list_booking.py`.

## Proef C4: een echte maand en twee ijssalon-dagen (24 nov 2026)

Door de echte opbouw-, zoek- en boekcode, met een nagebootste koppeling, naar de testadministratie "test". Scripts buiten Git (scratchpad van de sessie).

- **Oktober 2026 van Korenschoof** (85 rijen, dagomzet-id 966 t/m 1054, dezelfde export als de Exact-proef): 85 aangekomen, twee extra rondes boekten niets en vonden alles gelijk terug. Saldi per grootboek in SnelStart op de cent gelijk aan MadeFlow: omzet 9% 8.292,30, btw 9% **746,29**, omzet 21% 409,09, btw 21% 85,91, online plus cod 8.276,14, contant 1.238,95, bitcoin 18,50; som 0,00. SnelStart volgt de btw van MadeFlow; Exact en Moneybird kwamen op 746,35.
- **Limiet van de ontwikkelsleutel**: na ongeveer 150 aanroepen kort na elkaar gaf SnelStart 429 (zonder Retry-After). De code gaf "niet verstuurd" en er kwam niets dubbel; na een minuut ging het weer. Zie Open punten.
- **Ventoso 16 aug 2026** (Dish-dienstrapport, alleen in de proef met rekeningen voor CCV-pin en cadeaubon): geboekt als MF26081601, gelijk teruggevonden; btw 9% 567,58, gelijk aan Dish. **15 aug** sluit niet (5.407,25 betaald tegen 5.302,25 omzet) en wordt niet geboekt; wacht op het antwoord van Marco over de 105 euro.

## Facturen en creditnota's als verkoopboeking (PLAN_SNELSTART_FACTUREN, 30 nov 2026)

- Code: `orders/services/providers/snelstart_invoices.py` (`build_sales_booking` puur, `find_booking`, `push_invoice`, `push_credit_note`); tests `orders/tests_snelstart_invoices.py`.
- Boekvorm uit de proef van 30 nov 2026 op de testadministratie (tenant 20 SnelStart Test, canary): `POST verkoopboekingen` met `klant.id`, `factuurnummer`, `factuurdatum`, `betalingstermijn` (dagen) en `factuurbedrag` inclusief btw. Per tarief een boekingsregel met de omzetrekening uit de inrichting (`vat[rate].revenue_account`), het bedrag exclusief btw en `btwSoort` `Laag`/`Hoog`/`Geen`; per tarief met btw een regel in `btw` (`VerkopenLaag`/`VerkopenHoog`) met ons eigen bedrag. SnelStart nam alles ongewijzigd over (201).
- Een losse `vervaldatum` negeert SnelStart (vervaldatum werd de factuurdatum); `betalingstermijn: 14` gaf de goede vervaldatum.
- Creditnota: dezelfde boeking met negatieve bedragen (de export levert ze al negatief); proef 201.
- Dubbel: SnelStart weigert een tweede boeking met hetzelfde factuurnummer (`BOE-0021` "Het factuurnummer bestaat al"). MadeFlow zoekt vóór boeken op via `GET verkoopfacturen?$filter=Factuurnummer eq '...'` (gevonden: `verkoopBoeking.id` terug, ander bedrag: fout voor de bakker) en na een BOE-0021 nog een keer.
- Proef met de echte module (30 nov 2026, testadministratie): factuur PROEF-2026-0002 van 24,85 met 9%, 21% en 0% kwam met precies onze regels en btw-bedragen binnen; nogmaals versturen gaf hetzelfde id (niets dubbel); creditfactuur PROEF-2026-C0002 van -9,40 geboekt. Daarna `invoices=True`.
- Btw-soort moet bij de rekening passen: `Geen` op 8020 (Omzet overig) gaf `BOE-0069` "Btwsoort is niet correct", op 8040 (nultarief) ging het goed. De inrichting vangt dit al af (`_vat_errors`: de rekening moet de btw-soort kennen).
- Fail-closed: geen omzetrekening voor een tarief, onbekend tarief, btw op 0% of regels die niet sluiten met het factuurtotaal geven een fout vóór er een relatie of boeking in SnelStart komt.

## Ontvangsten op facturen als memoriaalboeking (PLAN_SNELSTART_ONTVANGSTEN, 30 nov 2026)

- Code: `orders/services/providers/snelstart_payments.py` (`build_receipt` puur, `find_receipt`, `push_receipt`), aangesloten via `SnelStartProvider.push_invoice_payment`; tests `orders/tests_snelstart_payments.py`. `invoice_payments=True` sinds de proef met de echte module (30 nov 2026, SNEF-2026-0002): ontvangst 22,10 zette openstaand op 0, nogmaals boekte niets, storno zette het weer op 22,10.
- Boekvorm (proef 30 nov 2026, testadministratie, memoriaal 2011): `POST memoriaalboekingen` met `boekstuk` `MFO<nummer van de ontvangst>`, `datum` = geldmoment, `dagboek`, `memoriaalBoekingsRegels` (tussenrekening van de betaalwijze, debet bij een ontvangst) en `verkoopboekingBoekingsRegels` (`boekingId` = verkoopboeking van de factuur, `bedrag`). SnelStart zet zelf credit op Debiteuren met het factuurnummer; openstaand ging van 32,10 naar 22,10.
- Teken: `bedrag` positief boekt af, negatief verhoogt de openstaande post. Storno en terugbetaling op een creditnota zijn al negatief in `InvoiceReceipt`, dus dezelfde boeking omgekeerd.
- `grootboekBoekingsRegels` negeert SnelStart bij een memoriaal zonder fout (de tegenpost viel dan op de tussenrekening memoriaal): na een proef altijd de `grootboekmutaties` teruglezen.
- Opzoeken: een lijst van memoriaalboekingen bestaat niet (404); `GET grootboekmutaties?$filter=Boekstuk eq 'MFO...'` wel. Gevonden met dezelfde factuur en hetzelfde bedrag is klaar (referentie = boekstuk), anders een fout.
- Inrichting: stap 3 heeft een tweede keuze "Dagboek voor ontvangsten op facturen" (`receipts_journal`, alleen actieve dagboeken van soort `Memoriaal`, `receipts_journals` in `snelstart_setup.py`). Verplicht: zonder memoriaaldagboek is de inrichting niet compleet.

## Open punten

- ~~Een 429 stopt de run niet~~: sinds 24 nov 2026 stopt een 429 de run (`rate_limited`, zie boekingenlijst.md, Het stopsein).
- Cadeaubon (COMMIT_22) en pin via de eigen pinterminal (COMMIT_21) zijn boekgroepen, zoals bij Exact: een verkochte bon (rubriek `tegoedbon`, 0%) gaat zonder btw credit naar de bonrekening, inwisselen (`cadeaubon`) debet op dezelfde rekening.
- Facturen, teruglezen en de koppelroute via OAuth (vereist voor de certificering, testsleutel geldig tot ongeveer 22 feb 2027).

## Teller voor de certificering (24 nov 2026)

SnelStart beoordeelt een koppeling twee weken lang op het aantal aanroepen en het percentage dat misgaat. MadeFlow telt daarom zelf mee:

- Elke HTTP-aanroep naar SnelStart (ook het token) gaat via `_counted` in `snelstart.py` en wordt per bakkerij per dag geteld in `orders/services/providers/snelstart_calls.py` (database-cache, 40 dagen): totaal, fouten (status 400 en hoger of geen antwoord) en daarvan 429.
- Waren er vandaag fouten, dan staat er een regel in de nachtmail (`usage_line` van de SnelStart-stekker, via `delivery_lines`).
- `python manage.py snelstart_aanroepen --tenant <slug> --dagen 14` toont het verloop per dag met het foutpercentage. Alleen lezen.
- Budget per dag in de nachtrun, bewaakt door `orders/tests_snelstart_calls.py`: een nieuwe dag hooguit 3 aanroepen (zoeken, boeken), een dag die er al staat hooguit 2 (zoeken, losse boeking lezen); het token komt er hooguit één keer per uur bij.
- Tellen laat nooit een aanroep mislukken: een fout in de teller wordt gelogd en geslikt.

### Twee limieten (gemeten 24 nov 2026, testsleutel)

- **Snelheid**: 429 na 102 aanroepen in 24 seconden; na 38 seconden weer 200.
- **Quotum per uur**: 1.000 aanroepen per klokuur (gemeten 18:00 tot 18:13: 1.011 geslaagd, daarna 403 tot het volgende hele uur). Een bakkerij kost 2 aanroepen per dag; een maand inhalen ongeveer 60. Bij het quotum: 403 met `"Out of call volume quota. Quota will be replenished in 00:16:37."` en een `Retry-After` in seconden. Dit is een limiet, geen geweigerde toegang: `_limited` in `snelstart_daily_revenue.py` maakt er `DeliveryNotSent(rate_limited=True)` van, zodat de run stopt en de volgende run verder gaat; de teller telt hem als limiet.

## Koppelen via SnelStart (activatielink en webhook, vereist voor de certificering)

Bron: pagina "oAuth Authenticatie" van het ontwikkelaarsportaal (24 nov 2026). Code: `orders/services/snelstart_coupling.py`.

- **Knop** "Koppel met SnelStart" op de boekhoudtab (`_tab_facturatie_snelstart.html`, POST naar `accounting_snelstart_activate`, alleen eigenaar). `activation_url` legt een eenmalige code vast (`snelstart_pending_ref`: willekeurig nonce + tijd) en stuurt naar `https://web.snelstart.nl/couplings/activate/<SNELSTART_APP_SHORTNAME>?referenceKey=<code>&successUrl=<boekhoudtab>`. De code is `<bakkerij-id>.<geheim>` (geheim: `secrets.token_urlsafe(32)`), korter dan 500 tekens. Geen handtekening: het geheim wordt tegen de bewaarde waarde gelegd (`compare_digest`), en de repo verbiedt een handtekening zonder vervaltijd (`tests/test_auth_entrypoints.py`), terwijl Regenerate en Delete lang na het koppelen komen. Gekoppeld met een ander pakket: geweigerd ("Ontkoppel eerst").
- **Webhook** `madeflow.nl/webhooks/snelstart/lifecycle/` (bestond als accept-all sinds juni). SnelStart POST `{KoppelSleutel, ActionType, ReferenceKey}` en tekent niet; de code is het enige bewijs.
  - `Create`: alleen voor de openstaande nonce en binnen een uur; daarna koppelt `connect_with_key` (dezelfde functie als de maatwerksleutel-invoer): lijsten ophalen, administratie vastleggen, koppeling aan. De nonce wordt `snelstart_coupled_ref`; een tweede `Create` met dezelfde code doet niets.
  - `Regenerate`: alleen voor de nonce van de huidige koppeling; vervangt de sleutel en wist het token.
  - `Delete`: alleen voor de huidige koppeling; koppeling uit, sleutel weg, melding op de tab.
  - Het antwoord is altijd 200 met dezelfde inhoud (SnelStart probeert niet opnieuw; een afzender leert niets). Het log noemt de uitkomst en de bakkerij, nooit de sleutel.
- **Instelling**: `SNELSTART_APP_SHORTNAME` (test: `madeflowtest`, uit de mail van 14 jul 2026). Zonder deze instelling of zonder `SNELSTART_PRIMARY_KEY` meldt de knop dat koppelen nog niet beschikbaar is.
- **Webhook-URL op de tegel**: gezet door SnelStart op 25 nov 2026 (tegel `madeflowtest`).
- Tests: `orders/tests_services_snelstart_coupling.py`.

### Scope-akkoord (26 nov 2026)

SnelStart eist dat de klant vóór het koppelen ziet welke scopes MadeFlow gebruikt en daar akkoord op geeft; de wizard van SnelStart doet dat niet. `SCOPES` in `snelstart_coupling.py` is de lijst van twaalf (per operatie vastgesteld uit de OpenAPI-beschrijving, zie `docs/plans/PLAN_SNELSTART_SCOPE_AKKOORD.md`). `activation_url` weigert zonder `scopes_akkoord=True` en legt geen code vast; de knop stuurt het vinkje mee als `scopes_akkoord=on`. Het activiteitenlog `accounting_snelstart_activate` bewaart `{"scopes_akkoord": true, "scopes": [...]}`. De maatwerksleutel-route heeft geen vinkje: daar geeft de klant akkoord in SnelStart zelf.

Op het scherm: `templates/settings/_snelstart_scopes.html` toont de twaalf scopes in gewone taal (code klein erachter). Op de knop staat het vinkje "Ik geef MadeFlow deze toegang tot mijn SnelStart-administratie." en de knop blijft uit tot het vinkje staat; bij een actieve SnelStart-koppeling blijft de lijst zichtbaar; het vinkje staat daar alleen in het blok "Koppel opnieuw" (3 dec 2026).
De lijst gebruikt `.form-hint-list` (`static/css/components/_forms.css`), zodat de opsommingstekens binnen de kaart blijven. Gecontroleerd lokaal op 390 en 1280 px breed (26 nov 2026): knop uit tot het vinkje, label 48 px hoog op mobiel, geen horizontaal scrollen.

### Herstel na een mislukte Create (26 nov 2026)

SnelStart stuurt een webhook maar één keer en probeert niet opnieuw. Mislukt het koppelen na een geldige `Create` (`connect_failed`, bijvoorbeeld SnelStart kort onbereikbaar), dan ligt de koppelsleutel al bij MadeFlow: `can_retry` ziet dat (SnelStart, niet actief, `snelstart_coupled_ref` en sleutel aanwezig) en de boekhoudtab toont de fout met de knop "Opnieuw proberen" (`accounting_snelstart_retry`, alleen eigenaar). `retry_connect` koppelt dan met die sleutel (`via=herstel` in het activiteitenlog); `Delete` van SnelStart werkt daarna gewoon. Komt de `Create` na het uur (`expired_reference`), dan bewaart MadeFlow de sleutel niet en zet `LATE_CREATE` als melding op de tab: verwijder de koppeling in SnelStart en koppel opnieuw.

### Opnieuw koppelen zonder ontkoppelen (3 dec 2026)

Aanleiding: op canary gaf elke tokenaanvraag op 2 dec 400. Waarschijnlijk (niet bevestigd door SnelStart) verving een tweede activatieronde op dezelfde administratie, vanaf de testserver, de koppelsleutel. Het scherm bood bij een actieve koppeling alleen "Ontkoppelen", en dat zet alles wat nog wacht op "zelf boeken".

- **Scherm**: bij een actieve SnelStart-koppeling staat op Instellingen › Boekhouding "Komt er niets meer aan in SnelStart? Koppel opnieuw" (`templates/settings/_snelstart_opnieuw_koppelen.html`), met het scope-akkoord. De knop gebruikt dezelfde `accounting_snelstart_activate`; de lopende koppeling blijft aan tot de nieuwe `Create` binnenkomt.
- **Zelfde administratie**: `connect_with_key` bewaart de inrichting (`snelstart_setup`), de grootboekkeuzes van het systeem en de grens en keuze van de dagen van tussendoor. Vóór 3 dec wiste elke `Create` ze. Een andere administratie wist ze nog steeds: de rekening-id's kloppen daar niet. Mislukt het ophalen, dan blijven ze staan voor "Opnieuw proberen".
- **Dode sleutel op de kaart**: weigert de auth-server de koppelsleutel (400 of 401), dan zet `_fetch_bearer_token` `KEY_REFUSED` in `last_error`. De kaart toont "Fout" en het blok staat open. Een storing of limiet (429, 5xx) zet niets. Het eerstvolgende token wist alleen deze melding. Vóór 3 dec bleef de kaart op "Gekoppeld" staan.
- **Bij proeven**: start op de testadministratie geen tweede activatieronde vanaf een andere server; de webhook wijst naar canary.
- Tests: `ReconnectTests` in `orders/tests_services_snelstart_coupling.py`, `SnelstartOpnieuwKoppelenTests` in `core/tests_settings_boekhouding.py`, `KeyRefusedTests` in `orders/tests_snelstart_sync.py`.

### Proefkoppeling op productie (26 nov 2026)

Plan: `docs/plans/PLAN_SNELSTART_PROEFKOPPELING.md`. Testbakkerij Winkel Proef (tenant 18), administratie "test".

- Activatielink via `activation_url` op de server (de backoffice van Winkel Proef stuurt sinds de verhuizing naar Korenschoof door). Wizard van SnelStart: inloggen, "alle administraties" of "een enkele", administratie kiezen, "Koppel". De wizard toont geen scopes en vraagt geen akkoord.
- `Create` 04:37:35: uitkomst `connected`, 200 in dezelfde seconde, administratie "test", 19 btw-tarieven, 233 grootboeken, 4 aanroepen, 0 fouten. Daarna stuurt SnelStart naar de successUrl.
- SnelStart Web toont de scopes pas na het koppelen, op de tegel: de testtegel heeft alle scopes (ook Bankieren, Orders, Btw Aangiftes schrijven).
- Er is geen knop "sleutel vernieuwen"; `Regenerate` is niet te testen vanuit SnelStart Web.
- "Koppeling uitschakelen" (met "Weet je het zeker?") stuurt `Delete` (04:38:45): uitkomst `disconnected`, koppeling uit, sleutel leeg.
- Open na de proef: scope-akkoord aan onze kant; minimale scopes kiezen voor de productietegel; keuze "alle administraties" niet getest: komt er per administratie een `Create` met dezelfde code, dan verwerkt MadeFlow er één en geeft de rest `unknown_reference`, terwijl SnelStart gekoppeld denkt; geen herstel na `connect_failed`.

## Tijdens de certificering: bevriezing en ochtendbericht (4 dec 2026; bevriezing opgeheven 15 dec 2026)

SnelStart meet na de aanvraag circa twaalf dagen het aantal aanroepen en het foutpercentage op SnelStart Test (canary, tenant 20). Daarom, tot 21 dec 2026:

- **Bevriezing: opgeheven op 15 dec 2026.** SnelStart certificeerde de koppeling op 15 dec; hook `snelstart-bevriezing`, `scripts/snelstart_bevriezing.sh` en de deploy-controle in `make deploy-prod` zijn weg. Plan voor de overstap naar productie: `docs/plans/PLAN_SNELSTART_PRODUCTIE.md`.
- **Deploy-venster: vervallen** met de bevriezing (was: geen deploy 23:15-00:35 en 16:45-17:15).
- **Ochtendbericht.** `python manage.py snelstart_ochtend` geeft per actieve SnelStart-koppeling de aanroepen en fouten van gisteren, de foutmelding op de koppeling, het aantal boekingsregels dat niet aankwam, mislukte facturen en ontvangsten, en de eindtoets van deze maand (alleen lezen, geen aanroep naar SnelStart). `lees.sh dag` neemt dat mee; de ochtendronde van de beveiligingsmelding zet er per koppeling een regel van, en elke afwijking maakt het bericht "let op".
- **Rem op nieuwe boekregels** (`orders/services/boekketen_rem.py`). Nieuwe soorten boekregels uit de kassa (verschuiving bij contant teruggeven op pin, QR of bitcoin, en bij bijbetalen) ontstaan niet bij een bakkerij met een SnelStart-koppeling, tot en met `SNELSTART_BEVROREN_TOT` (standaard 21 dec 2026). Daarna valt de rem vanzelf weg.
- **Werkregels**: geen koppelronde ("Koppel met SnelStart") of ontkoppelen op de testadministratie, niet op Regenerate in het portal, geen losse aanroepen. Eigen proeven tellen als fouten.

## Certificeringsformulier: wat we invullen (26 nov 2026)

Formulier op www.snelstart.nl/api (productiekoppeling). SnelStart gebruikt de tekst ook voor de partnerpagina. Indienen en betalen (250 euro excl. btw, na goedkeuring) doet de eigenaar. Daarna test SnelStart twee weken het aantal aanroepen en het percentage dat misgaat; zie de teller hierboven.

| Veld | Invulling |
|---|---|
| Naam van de koppeling | MadeFlow |
| Soort | Commerciële productiekoppeling voor meerdere SnelStart-klanten |
| Webhook-url | `https://madeflow.nl/webhooks/snelstart/lifecycle/` (staat op testtegel `madeflowtest` sinds 25 nov 2026) |
| Hosting | Binnen de EU |
| Koppelen | Activatielink met referenceKey; de klant geeft in MadeFlow eerst akkoord op de scopes (vinkje, vastgelegd in het activiteitenlog) |

**Korte omschrijving (partnerpagina).** MadeFlow is backoffice, webshop en kassa voor ambachtelijke bakkerijen en kleine foodzaken. De koppeling zet elke nacht de dagomzet van webshop en kassa als kasboeking in SnelStart, per btw-tarief en per betaalwijze op een tussenrekening, boekt facturen en creditnota's als verkoopboeking op de juiste klant, en zet online en met bitcoin betaalde facturen als ontvangst in het memoriaal, zodat de openstaande post afgeboekt is. De pdf van elke factuur hangt bij de boeking. Voordat er iets geboekt wordt, kiest de ondernemer of de boekhouder in MadeFlow de dagboeken, btw-codes en grootboekrekeningen. MadeFlow zoekt elke boeking eerst op voordat het boekt, zodat niets dubbel komt, en legt elke nacht de lopende en de vorige maand naast SnelStart: een verwijderde of gewijzigde boeking ziet de ondernemer op de controlepagina.

**Scopes (elf, `SCOPES` in `snelstart_coupling.py`).** settings:read, boekhouden:read, boekhouden:write, documenten:read, documenten:write, kas:read, kas:write, relaties:read, relaties:write, memoriaal:write, orders:read. Per aanroep nagelezen in het ontwikkelaarsportaal (1 dec 2026): companyInfo en btwtarieven `settings:read`; grootboeken, dagboeken en grootboekmutaties `boekhouden:read`; verkoopboekingen POST `boekhouden:write`; documenten POST `boekhouden:write` + `documenten:write`; documenten GET (opzoeken vóór de pdf) `documenten:read`; kasboekingen `kas:read`/`kas:write`; relaties `relaties:read`/`relaties:write`; verkoopfacturen `orders:read`; memoriaalboekingen POST `memoriaal:write`. `memoriaal:read` is weg (MadeFlow leest geen memoriaalboekingen; opzoeken gaat via grootboekmutaties), `rapportage` sinds 30 nov. De testtegel heeft nu alle twintig; vraag de productietegel op deze elf te zetten.

**Vragen om mee te sturen.**
1. Kan de productietegel op deze elf scopes worden gezet?
2. Wat gebeurt er met bestaande koppelingen als de scopes van de tegel later veranderen (opnieuw akkoord, opnieuw koppelen of vanzelf)?
3. Is de tweewekentest op de testtegel `madeflowtest` met de testadministratie, of op een echte administratie van een klant?

**Stand vóór indienen (1 dec 2026).** Klaar om in te dienen. Alles staat op productie sinds v2.191.0 en is op canary nagekeken tegen de testadministratie (tenant 20): koppelknop met scope-akkoord, dagomzet, facturen en creditnota's met pdf, ontvangsten, en de eindtoets per maand. Proef 1 dec: SNEF-2026-0003 (21,80, uit een bestelling) via de gewone `sync_invoice` met `factuur-SNEF-2026-0003.pdf` (35 kB) bij de verkoopboeking. Een herkansing vond boeking en pdf terug, zonder dubbel. De eindtoets gaf voor december "Alles klopt". November toont alleen de handmatige proefboekingen (MF99..., MFO900001/2, MFO99...) als niet door MadeFlow verstuurd. Voor de tweewekentest blijft SnelStart Test gekoppeld (keuze eigenaar 30 nov).

## Leesproef factuur-pdf en maandcontrole (30 nov 2026)

Plan: `docs/plans/PLAN_SNELSTART_PDF_EN_TERUGLEZEN.md`. Testadministratie, tenant 20.

- **Document bij een verkoopboeking**: `POST documenten/Verkoopboekingen` met `{content (base64), fileName, parentIdentifier}` geeft 201 met `id`. `parentIdentifier` is het id van de verkoopboeking. De naam `parentObjectIdentifier` geeft een 400 zonder tekst. Opzoeken gaat met `GET documenten/Verkoopboekingen/<id verkoopboeking>`: een lijst met `fileName` en `id`, zonder inhoud. Proefdocument `proef-SNEF-2026-0002.pdf` hangt aan SNEF-2026-0002.
- **Mutaties per dagboek en maand**: `GET grootboekmutaties` met `$filter=Datum ge DateTime'2026-11-01T00:00:00' and Datum lt DateTime'2026-12-01T00:00:00' and Dagboek/Id eq guid'<id>'` werkt (de `guid'...'`-vorm is verplicht). Elke regel heeft `grootboek`, `dagboek`, `debet`, `credit`, `boekstuk` en `factuurNummer`. `$top` en `$skip` werken. November had 76 mutaties: kas 31, verkoop 29, memoriaal 16. Daarmee kan de maandcontrole alleen de eigen dagboeken lezen, met `boekhouden:read`. `rapportage` is niet nodig (keuze eigenaar 30 nov, 1a).
- **Pdf bij de verkoopboeking** (`snelstart_documents.py`): `attach_pdf` zoekt eerst op de naam `factuur-<nummer>.pdf` of `creditfactuur-<nummer>.pdf`, zonder het geheime achtervoegsel van het bestand in MadeFlow, en voegt hem anders toe. Ontbreekt de pdf, dan maakt MadeFlow hem eerst. Kan dat niet (factuur zonder bestelling), dan slaat MadeFlow de pdf over en logt `snelstart_pdf_skipped`. Een weigering of limiet wordt een `AccountingSyncError`. Tests: `orders/tests_snelstart_documents.py`.
- **Aangesloten**: `SnelStartProvider.push_invoice` en `push_credit_note` hangen na de verkoopboeking de pdf eraan (`push_with_pdf`), ook aan een teruggevonden boeking. Mislukt de pdf, dan gaat de factuur op mislukt. De volgende poging vindt de boeking terug en probeert alleen de pdf opnieuw.
- **Eindtoets SnelStart als eigen soort**: `RecordType.SNELSTART_MONTH` (`snelstart_month`) en `AckScope.DRIFT_SNELSTART_MONTH`, naast die van Exact. Alleen keuzelijsten (migraties orders 0123 en core 0115, geen kolom erbij). Hij hoort bij SnelStart (`_OWNED_BY`), is per afwijking te verklaren en staat op de controlepagina als eindtoets. `persist_month_checks` en `open_months` in `exact_month_check.py` nemen de soort als argument.
- **Eindtoets per maand** (`snelstart_month_check.py`): per maand één aanroep per bron (meer alleen bij meer dan 500 regels). Dagomzet: `grootboekmutaties` van het kasdagboek, alleen eigen boekstukken `MF<bron>`, per rekening naast de snapshot van de aangekomen poging. Btw-rekeningen tellen samen als één bedrag. De kasrekening heeft hetzelfde id als het kasdagboek (leesproef: 1000 Kas). Facturen: `verkoopfacturen` met `FactuurDatum` in de maand, per factuurnummer het bedrag. Facturen die de bakker zelf maakte, tellen niet. Ontvangsten: `grootboekmutaties` van het memoriaaldagboek per `MFO<nummer>`. Een eigen boekstuk dat MadeFlow niet verstuurde, is ook een verschil. Uitkomst als `snelstart_month`. Tests: `orders/tests_snelstart_month_check.py`.
- **Aan**: `month_check=True` op de stekker. De nachtketen (`generate_daily_revenue._read_back`) draait de eindtoets nu ook zonder teruglezen per boeking (`read_back` staat uit voor SnelStart, keuze 2a). Akkoordscherm en `SCOPES` zonder `rapportage`; de teksten bij `boekhouden:read` en `orders:read` zeggen nu waarvoor ze dienen.
- **Verbindingstest** (1 dec 2026): `test_connection` riep `GET /echo` aan, dat bestaat niet (404); de knop "Test verbinding" faalde dus altijd en telde als fout. Nu `GET /echo/madeflow` (200).
- **Scopebewaker** (1 dec 2026): `snelstart_scopes.CALLS` zet elke aanroep (methode, resource) naast de scope uit het ontwikkelaarsportaal. `orders/tests_snelstart_scopes.py` leest de code van de SnelStart-modules, faalt bij een aanroep zonder regel in `CALLS` of bij een regel zonder aanroep, en eist dat `SCOPES` precies de vereniging is. Reden: de testtegel heeft alle scopes, dus een proef bewijst niets over rechten.
- **Rondgang op canary (1 dec 2026, v2.191.1).** Alles wat SnelStart raakt, aangeklikt of via de gewone route gedraaid op SnelStart Test.
  - Werkt: Lijsten verversen, Automatisch synchroniseren, Dit klopt (eindtoets), Ontkoppelen en opnieuw koppelen (nieuwe `Create`, webhook `connected`, akkoord met de elf scopes gelogd), de dagomzet via `generate_daily_revenue` (MF1204: omzet 25,00 credit 8010, btw 2,25, pin 16,35, kas 10,90; eindtoets december klopt), en een storno via `reopen_invoice_after_chargeback` plus `sync_accounting_payments` (MFO90000002, openstaand weer 22,10, tweede run niets dubbel).
  - Gerepareerd in 2.191.2: "Test verbinding" stuurde naar `.../undefined` (`$el` in plaats van `$root` in Alpine), voor alle pakketten. Na koppelen waren de keuzelijsten van de inrichting leeg: `fetch_metadata` haalt nu ook de dagboeken op, en `connect_with_key` vult de lijsten meteen.
  - Let op: ontkoppelen in MadeFlow ruimt de koppeling op de SnelStart-tegel niet op. Opnieuw koppelen gaf gewoon een nieuwe `Create`. Eigen proeven tellen in de foutteller mee (1 dec: 3 fout van 37). Tijdens de certificering dus niet proberen op de testadministratie.
  - Niet getest: "Opnieuw proberen" (alleen na een mislukte `Create`), bitcoin en terugbetaling (SnelStart Test heeft geen Mollie of BTCPay), en de maatwerksleutel-route.
- **Geen dubbele debiteur** (1 dec 2026, review boekhoudspiegel): `_find_relation_by_email` gaf bij elk antwoord dat geen 200 was "niet gevonden". Bij een limiet, een quotum of een storing maakte `push_relation` dan een tweede relatie aan. Nu volgt een `AccountingSyncError`, en de factuur probeert het later opnieuw.
- **Klant opzoeken met `Email`, niet `email`** (3 dec 2026): de portaalpagina "Filters & Odata" eist UpperCamelCase en is hoofdlettergevoelig; het voorbeeld daar is `relaties?$filter=Email eq '...'`. Met `email` gaf SnelStart 400 (SNEF-2026-0004). Tot 1 dec 11:03 las MadeFlow die 400 als "niet gevonden" en maakte een nieuwe relatie; daarna liep elke factuur hier vast. In de testadministratie kunnen dus dubbele relaties staan. Een bewaker in `orders/tests_snelstart_sync.py` leest alle filters van de SnelStart-modules.
- **Platformsleutel vernieuwen** (3 dec 2026): elke aanroep gebruikt `SNELSTART_PRIMARY_KEY` uit de instellingen; de kopie bij de koppeling telt alleen zonder die instelling. Daarvoor bleven bestaande koppelingen na een wissel de oude sleutel sturen. SnelStart kondigde op 1 dec aan alle ontwikkelsleutels op 2 dec te vernieuwen; op 3 dec was de primaire sleutel in het portal nog dezelfde als op canary. Volgorde van SnelStart zonder uitval: eerst de sleutel vernieuwen die je niet gebruikt, die in de secrets zetten en uitrollen, en pas daarna de andere.
- **Teller per endpoint en verslag** (1 dec 2026, PLAN_BOEKHOUD_SPIEGEL COMMIT_8): `snelstart_calls.record` telt ook per endpoint (`endpoint_of`: methode plus het eerste padsegment na /v2/, het token als `POST token`). `python manage.py snelstart_verslag --tenant <slug> --van --tot` maakt een verslag in markdown om met de certificering mee te sturen: aanroepen per dag, totaal met foutpercentage en limieten, per endpoint (lezen of schrijven), wat er geboekt is (dagomzet aangekomen, geweigerd, mislukt, dubbel; facturen; ontvangsten) en de eindtoets per maand. Alleen lezen.
- **Foutmatrix** (1 dec 2026, PLAN_BOEKHOUD_SPIEGEL COMMIT_9, `orders/tests_snelstart_foutmatrix.py`, op opgenomen antwoorden). Bij een 401 volgt één keer een vers token en één nieuwe poging; een tweede 401 stopt. Een 429, een 500 en een time-out worden niet herhaald: één aanroep, één fout in de teller. Een ontvangst wordt per rij op slot gezet terwijl hij geboekt wordt (`_book_receipt_once`, `select_for_update(skip_locked=True)`, binnen de eigen bakkerij). Een tweede run die tegelijk loopt slaat hem over, en een ontvangst die intussen geboekt is gaat niet nog eens. Daarvoor konden de betaalsync van het kwartier en een sync uit een webhook dezelfde ontvangst dubbel boeken, en SnelStart weigert een dubbel memoriaal-boekstuk niet.
