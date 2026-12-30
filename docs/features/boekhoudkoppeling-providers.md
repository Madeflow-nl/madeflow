# Boekhoudkoppeling — providers en recipient-parser

## Wat

Gedeeld provider-keten-systeem voor Moneybird, Exact Online en SnelStart. Een centrale, pure helper `parse_recipient_snapshot()` zet de `Invoice.recipient_snapshot`-format om naar canonieke klant-velden (firstname/lastname/company_name/address1/zipcode/city). Iedere provider mapt die canonieke output zelf naar zijn eigen payload-veldnamen.

Snapshot-format (zie `_build_recipient_snapshot` in `orders/services/invoice_service.py`):

```
{
  "email", "phone", "person", "vat_id",
  "company", "kvk_number", "address_lines": ["straat huisnr", "1234AB Plaats"]
}
```

Canonieke parser-output (`ParsedRecipient` TypedDict):

```
{
  "email", "company_name", "firstname", "lastname", "name",
  "address1", "zipcode", "city", "country"
}
```

## Waarom

Tijdens prod-E2E op tenant `korenschoof` (28 mei 2026, na v2.15.2) faalde de eerste echte `sync_invoice` met Moneybird-422 `firstname/lastname/company_name required`. Oorzaak: alle drie de providers lazen direct uit `recipient_data.get("company_name"/"name"/"address"/"postcode"/"city", "")` — keys die in de echte snapshot niet bestaan (die heeft `company`/`person`/`address_lines`). De tests vingen het niet omdat ze met dezelfde foute keys mockten.

De parser zet dit structureel recht: providers raken `recipient_data` niet meer aan, alleen `parse_recipient_snapshot(...)`. mypy/IDE vangt key-drift via de `RecipientSnapshot` en `ParsedRecipient` TypedDicts. Schaal van de oorspronkelijke bug: élke Moneybird/Exact-tenant die voor het eerst een zakelijke factuur synct.

## Waar de code leeft

- Parser: `orders/services/providers/_recipient.py` — `parse_recipient_snapshot(snapshot) -> ParsedRecipient`. Pure functie; alleen `re` + `typing`. Geen Django-import.
- Snapshot-fixture (tests): `orders/tests_provider_fixtures.py` — `RecipientSnapshot` TypedDict + `make_recipient_snapshot(...)` met productie-format-defaults.
- Provider-implementaties:
  - Moneybird: `orders/services/providers/moneybird.py` `push_contact` mapt `firstname/lastname/company_name/address1/zipcode/city/country`.
  - Exact Online: `orders/services/providers/exact_invoices.py` `find_or_create_account` mapt het canonieke `name`-veld naar Exact's `Name` + adres-velden.
  - SnelStart: `orders/services/providers/snelstart.py` `push_relation` is het equivalent van `push_contact` (create-or-find relatie op email via `parse_recipient_snapshot`, dan POST `/relaties`). Volledige koppeling: zie `docs/features/snelstart-koppeling.md`.

## Provider-mapping

### Moneybird

`push_contact` POST `contacts.json`:

| ParsedRecipient | Moneybird payload-key |
|---|---|
| `company_name` | `company_name` |
| `firstname` | `firstname` |
| `lastname` | `lastname` |
| `address1` | `address1` |
| `zipcode` | `zipcode` |
| `city` | `city` |
| `country` | `country` |
| `email` | `send_invoices_to_email` |

`push_invoice`/`push_credit_note` roepen `push_contact` aan en gebruiken zelf geen klant-velden direct.

Klant zonder e-mail (vriend, losse klant met alleen een naam): `push_contact` zoekt dan op naam
(`_find_contact_by_name`). Alleen precies één contact met exact dezelfde naam (en zelfde bedrijfsnaam,
of beide zonder) telt; bij nul of meerdere maakt hij een nieuw contact aan zonder
`send_invoices_to_email`. Geen e-mail én geen naam laat de sync falen. Exact zoekt zonder e-mail
ook op naam (alleen bij precies één treffer, anders een nieuwe klant). SnelStart blijft fail-closed
zonder e-mail.

### Exact Online

Alle aanroepen naar Exact lopen sinds 21 nov 2026 via `orders/services/providers/exact_client.py` (limieten, foutvormen, paginering); zie `docs/features/exact-koppeling.md`. Dagomzet en facturen zijn daar vervangen (`exact_daily_revenue.py`, `exact_invoices.py`); de tabel hieronder beschrijft nog de klantvelden, de rest staat in `exact-koppeling.md`.

`find_or_create_account` (in `exact_invoices.py`) POST `crm/Accounts`. Exact gebruikt één samengesteld `Name`-veld (geen firstname/lastname-split):

| ParsedRecipient | Exact payload-key |
|---|---|
| `name` | `Name` (= person OR company OR email-localpart) |
| `email` | `Email` |
| `address1` | `AddressLine1` |
| `zipcode` | `Postcode` |
| `city` | `City` |
| `country` | `Country` |

`push_invoice` roept `find_or_create_account` aan en gebruikt zelf geen klant-velden direct.

### Snapshot-write-zijde dedup

Bij zakelijke klanten zonder aparte contactpersoon valt `person` in `_build_recipient_snapshot` terug op `customer.name`. Voor B2B-klanten is `customer.name` vaak gelijk aan `billing_company` ("Herberg De Halte"). Zonder dedup zou de snapshot `person="Herberg De Halte"` + `company="Herberg De Halte"` opslaan; Moneybird zou dan de bedrijfsnaam als `firstname` doorsturen.

**Logica** (`orders/services/invoice_service.py:_build_recipient_snapshot`):

```python
if company and person.strip().lower() == company.strip().lower():
    person = ""
```

Case- en whitespace-insensitief, alleen actief als `company` gevuld is (vangnet: een legitieme person mag nooit verdwijnen zonder company-fallback). Drie regressie-tests in `orders.tests_invoice_service.CreateInvoiceSnapshotTest`:

- `test_create_invoice_recipient_dedup_person_equals_company_same_case` — exacte match, dedup.
- `test_create_invoice_recipient_dedup_person_equals_company_different_case_whitespace` — case+ws-verschil, dedup na normalisatie.
- `test_create_invoice_recipient_no_dedup_when_real_contact_person` — anti-overshoot: aparte person blijft staan.

Dit is een correctie-laagje, geen structurele oplossing. De fundamentele scheiding (`Customer.name` splitsen naar expliciete `first_name`/`last_name`/`company_name`) is buiten scope; gelogd als follow-up "Customer.name splitsen" in MadeFlow Tracker.

Oude `recipient_snapshot`-rijen in productie worden NIET retroactief geupdate (snapshots zijn historisch onveranderlijk). De provider-fix uit het Moneybird/Exact-helper-pad verwerkt zulke historische snapshots sowieso correct.

## Query-escaping (B7, #14)

Vrije klantwaarden (vooral e-mail) gaan mee in de lookup-queries naar de providers. Zonder escaping kan een `'`, `&` of spatie de query breken of een extra filter injecteren. Eén bron van waarheid: `orders/services/providers/_escape.py`.

- `odata_literal(value)`: geeft de waarde als OData-stringliteral met omringende quotes en verdubbelt een single quote (`'` naar `''`), zodat de waarde één literal blijft.
- `query_param(value)`: URL-encodet de waarde (`safe=""`), zodat `&`, spatie of `'` geen extra parameter of padsegment kunnen injecteren.

Per provider de bij de API passende samenstelling:

- **Exact** (`_find_accounts`, op `Email` of `Name`) en **SnelStart** (`_find_relation_by_email`): OData-`$filter`. Bouwen `f"Email eq {odata_literal(email)}"` en URL-encoden de hele filter-expressie met `query_param(...)` voordat die in de URL gaat.
- **Moneybird** (`_find_contact_by_email`): query-param via `f"contacts.json?query={query_param(email)}"`.

Misbruik dat moet falen: e-mail `x' or Name ne '` blijft één literal (geen extra filter); `&` of spatie blijven binnen de param. Tests: `orders.tests_provider_escape`.

## Edge cases (parser)

- **Person met spatie(s)**: `rsplit(" ", 1)` — "Jan de Vries" → firstname="Jan de", lastname="Vries".
- **Person zonder spatie**: firstname=person, lastname="-" (Moneybird-minimaal).
- **Alleen company (geen person)**: firstname="", lastname="-". Moneybird vereist company_name OR firstname+lastname; company_name vult dat.
- **Geen person én geen company**: firstname=email-localpart, lastname="-".
- **Buitenlands adres** (niet-matchende postcode-regex): zipcode="", city=hele tweede address_line (geen crash op provider-call).
- **Lege snapshot** (`{}`): defaults, geen exception.

## Hoe testen

```bash
python manage.py test orders.tests_provider_recipient orders.tests_moneybird_sync.PushContactTests orders.tests_exact_invoices.AccountTests --settings=bakery_backoffice.settings.test
```

- `orders.tests_provider_recipient` — pure-function-tests per fallback-pad (8 stuks + lege-snapshot misbruik-scenario).
- `orders.tests_moneybird_sync.PushContactTests` — Moneybird-integratie met `make_recipient_snapshot()`-fixture (gemockte HTTP).
- `orders.tests_exact_invoices.AccountTests` — Exact-integratie met dezelfde fixture (gemockte HTTP).

## Open-boeken en read-after-write (Moneybird)

Moneybird-sync is twee stappen: `push_invoice` maakt de factuur aan (POST, `external_id` opgeslagen), daarna zet `ensure_invoice_open` hem van concept naar "open" zodat betalingen afletterbaar zijn (alleen als `auto_book_invoices` aanstaat). `ensure_invoice_open` begint met een GET op de zojuist aangemaakte factuur.

Prod-incident tenant `korenschoof` (6 juli 2026): de 06:00-batch synct 7 facturen; elke POST lukt (Moneybird geeft een id, `created_at` bevestigt de aanmaak), maar de GET ~0,3-0,7 s later geeft `404 record not found`. Oorzaak: **read-after-write-vertraging** — Moneybird's leeskant loopt kort achter op de schrijf, dus een GET-by-id vlak na een create ziet het record nog niet. Die ochtend duurde dat langer dan ons nul-wacht-venster; op andere dagen niet, dus 7/7 faalden alleen die run.

Twee vangnetten houden zo'n hik voortaan tijdelijk in plaats van permanent:

- **404-tolerantie op de state-GET**: `_request_with_retry(..., retry_on_404=True)` herkanst een 404 met oplopende backoff (`RAW_404_RETRY_BACKOFF`, 1/2/4 s). Opt-in, want de drift-teruglees (`fetch_invoice_booked_total`) wil een 404 juist meteen als "verdwenen" zien.
- **Hervatbare open-stap**: `sync_invoice` pusht nooit opnieuw als er al een `external_id` is (dup-preventie), maar hervat via `_resume_open_booking_if_needed` alleen `ensure_invoice_open` als de factuur op `failed` staat met een gezette `external_id`. Zonder dit liep de nachtelijke retry dood op de early-return en bleef een factuur permanent "niet geboekt" terwijl het concept in Moneybird stond. Signaal `failed` + `external_id` is eenduidig: `external_id` komt er alleen na een geslaagde aanmaak, daarna kan enkel de open-stap nog falen.

De vastgelopen 7 zijn eenmalig hersteld door per factuur `ensure_invoice_open` te draaien (concept → open) en de DB op `synced` te zetten. Tests: `orders.tests_moneybird_sync.ReadAfterWrite404Tests` + de resume-tests in `orders.tests_accounting_sync.SyncInvoiceTests`.

## Niet doen

- Geen `recipient_data.get(...)` in provider-code voor klantvelden — altijd via `parse_recipient_snapshot`.
- Geen blinde `retry_on_404` op elke Moneybird-call: de drift-teruglees rekent erop dat een 404 "verdwenen" betekent, niet "nog even wachten".
- Geen provider-specifieke veldnamen in de parser. De parser levert canonieke output; de provider mapt zelf.
- Geen Django-imports in `_recipient.py`. Pure helper, makkelijk los te testen, niet gebonden aan ORM/settings.

## CSV-export en formules (16 nov 2026)

De CSV-exports schrijven via `core/csv_veilig.py` (`veilige_writer`). Een tekstcel die met `=`,
`+`, `-` of `@` begint krijgt een apostrof ervoor, zodat een rekenblad een naam of adres van een
klant niet als formule uitvoert. Getallen en negatieve bedragen blijven ongewijzigd.
Test: `core/tests_csv_veilig.py`.
