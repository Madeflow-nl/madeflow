# Meertaligheid uitrollen, controleren en onderhouden

Status: voorbereid (COMMIT_96, lokaal deel). Dit runbook verleent geen merge, deploy,
mail, productie-import of taalvrijgave. Elke stap hieronder met een rode markering vraagt
een eigen, expliciet akkoord van de productowner op het moment zelf. Eindgate V blijft open.

Bouwen en controleren van de taalbestanden staat apart in [meertaligheid-build.md](meertaligheid-build.md).
Het bewijsmanifest voor de vrijgave staat in
releasebewijs.md.
Featurebeschrijving: [meertaligheid.md](../features/meertaligheid.md).

## Wanneer

- Vóór de merge van `feature-meertaligheid` naar `feature`, en later naar `main`.
- Vóór het vrijgeven van NL/EN/DE/FR voor een tenant (`manage.py release_languages`).
- Bij terugval: een taalfout of incident na vrijgave.
- Bij onderhoud: nieuwe of gewijzigde teksten na de vrijgave.

## Vereisten

- Alle commits van het plan zijn lokaal groen. Open blijven C88 tot en met C91, C93 tot
  en met C97, de smaakreview en de tekstinventaris. Die moeten vóór de vrijgave dicht.
- Lokale checks, alle groen en per stap genoteerd in het releasebewijs:
  - `python manage.py test --settings=bakery_backoffice.settings.test` serieel (niet
    `--parallel`; die verbergt fouten achter "cannot pickle traceback");
  - dezelfde gerichte suites tegen lokaal PostgreSQL voor de lock- en racebewijzen;
  - `python -m scripts.i18n_check` PASS;
  - `npx playwright test tests-browser/unit` voor de webshop-JS.
- Bekende rode tests die niet van deze branch zijn, apart gemeld:
  - `tests.test_restore_scripts` (exit 141 onder `--parallel`);
  - `orders.tests_split_downstream` (klokafhankelijk na middernacht);
  - 16 kassa-browserunittests (`kassaLosseBonMixin`, al rood sinds `1f80d9777`).

## Stappen

### Stap 1: Migraties controleren (lokaal)

Deze migraties komen met de branch mee; ze voegen alleen toe. Controleer de lijst opnieuw
met `git diff --name-only --diff-filter=A <basis>..HEAD | grep /migrations/0`:

- `core` 0091, 0092
- `customers` 0021
- `products` 0083, 0084, 0085, 0086
- `pages` 0010
- `shop` 0008
- `branding` 0041
- `notifications` 0012, 0013, 0014, 0015
- `orders` 0094, 0095, 0096, 0097
- `recurring_orders` 0020
- `alerts` 0002

Products 0085 verwijdert eventuele productnaamvertalingen voordat de regel strenger wordt.
Er is op geen omgeving geïmporteerd, dus daar valt niets weg. Na de merge naar `main` zijn
migraties onveranderlijk: corrigeren gaat alleen met een nieuwe migratie.

### Stap 2: Feature-server-E2E (rood: deploy naar de feature-server vraagt akkoord)

Op `deploy@feature-server` via `make deploy-test`, pas na akkoord. Te bewijzen:

1. Checkout met gewijzigde optie: 409 en herbevestiging (C49C001, C49C002). Draai
   `FEATURE_SHOP_URL=https://<testtenant-webshop> npx playwright test
   tests-browser/specs/language-content-version.spec.js --project=chromium` tegen een
   webshop met vrijgegeven talen en een product met optie. De spec stuurt alleen een
   verouderde versie, dus er ontstaat geen order. Lokaal alleen syntax- en lijstcontrole;
   zonder groene run op de feature-server geen merge.
2. Bestelproef door scherm, order, mail en PDF (C89), met synthetische order.
3. Kassa herladen en werktaal van medewerker op tablet.
4. Signup-, wachtwoord- en welkomstmail naar een eigen testadres; alleen met akkoord
   ("verstuur"), nooit naar klanten.
5. Productielijst- en kassatelling-PDF in NL en een tweede taal.

### Stap 3: Gemengde workers en queuepayloads

De mailcontext wordt pas meegestuurd als `MAIL_CONTEXT_EMISSION` aan staat. Volgorde:

1. Deploy de code met de vlag uit. Oude en nieuwe workers verwerken dan beide alleen
   NL-payloads; payloads zonder `communication_context_id` renderen NL zoals vroeger.
2. Controleer dat web, mailworker en cron dezelfde release draaien (C68-worker overal).
3. `MAIL_CONTEXT_EMISSION` staat in de env-whitelist van `entrypoint.cron.sh` (eigen
   commit, gemarkeerd als "test voor deploy"; test `tests.test_cron_env_whitelist`). Zet de
   vlag in de omgeving van web, mailworker en cron tegelijk.
4. Pas daarna de vlag aan, per omgeving en met akkoord (rood). Zolang de vlag uit staat,
   weigeren enqueue, dead-letter-resend en bounce-retry een niet-NL-context. Ze vallen
   dan veilig terug op NL of sluiten de poging af; er komt geen dubbele mail.

### Stap 4: Volgorde bij uitrol

Schema (migraties), dan images met de taalassets, dan content-import, dan validatie, en
pas als laatste de vrijgave:

1. Migraties draaien (rood op een echte omgeving).
2. Images met taalassets (zie het build-runbook) en de imageproef.
3. Content: voorbereide vertalingen importeren met `manage.py import_translations`. Eerst
   een droge run, dan apply met de checksum. Een echte import vraagt apart akkoord per
   tenant (rood).
4. Validatie: `manage.py release_languages --tenant <slug> --actor <superuser>
   --release-version <versie> --evidence <manifest>` droog draaien. Alleen "GEREED (droog)"
   met nul gaten telt.
5. Vrijgave: hetzelfde commando met `--apply --checksum <sha uit stap 4>` (rood). Het pakket
   gaat in één keer naar NL/EN/DE/FR; nooit één taal los.

## Verificatie

- Na vrijgave toont de webshop de taalkeuze en kiest een EN-bezoeker Engelse inhoud,
  met NL-terugval waar `lang="nl"` staat.
- `ActivityLog` bevat `talenpakket_vrijgegeven` met actor, releaseversie en checksum.
- Querydelta's blijven binnen de gepinde waarden (`tests/test_language_isolation.py`).
- Een historische FR-order houdt zijn mailtaal en factuur-PDF; oude PDF's worden nooit
  opnieuw gemaakt.

## Rollback

### Stap 1: Taalkeuze stoppen

`manage.py release_languages --tenant <slug> --actor <superuser> --withdraw --reason "..."`
zet het pakket terug naar NL. Nieuwe keuzes stoppen. Vertalingen, catalogi en vastgelegde
order-, document- en mailtaal blijven staan en renderen; niets wordt verwijderd.

### Stap 2: Mailcontext uit

Zet `MAIL_CONTEXT_EMISSION` uit. Bestaande contextrijen blijven bewijs. Nieuwe mails gaan
weer zonder context, dus in het NL.

### Stap 3: Code terug

Alleen met een nieuwe release. Migraties blijven staan, want ze voegen alleen toe;
draai ze nooit terug op een echte omgeving zonder apart plan.

## Waarschuwingen

- Overschrijving via Mollie: met `locale` kiest Mollie ook het rekeningland. Dit punt
  ligt open bij de productowner, vraag 3.
- De incassotoestemmingszin en de vaste PDF- en maillabels zijn nog NL. Ze komen in
  tekstbatches met alle vier de talen. Juridische tekst gaat alleen met akkoord.
- Productnamen worden nooit vertaald (C42C002); categorie- en optienamen wel.
- Geen productie-`manage.py shell` voor taalwerk; die kan schrijven en mailen.

## Onderhoud van teksten

- Nieuwe gebruikerscopy komt altijd als hele zin met benoemde placeholders, in alle vier
  de talen, via een kleine tekstbatch (`scripts.i18n_check` PASS). Nooit fragmenten lijmen.
- Wijzigt een NL-bron na de vrijgave, dan valt de vertaling vanzelf terug op NL, omdat
  de bronhash verandert. Lever een nieuwe versie aan via `import_translations`.
- Taakreview per taal ligt bij een benoemde beoordelaar (C93). Nieuwe teksten na de
  vrijgave krijgen dezelfde review voordat een nieuwe releaseversie het bewijs overneemt.
- Elke nieuwe release vraagt een nieuw bewijsmanifest. Een manifest van een oudere
  versie blokkeert de vrijgave (`evidence_stale`).

## Bronnen

- [Build-runbook](meertaligheid-build.md), releasebewijs
- Plan, dekking
- `core/services/language_readiness.py`, `core/services/language_release.py`
