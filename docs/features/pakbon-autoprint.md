# Pakbonnen automatisch printen om 05:00

> Status: live sinds v2.89.0 (18 sep 2026); agent op `feature-server` draait tegen prod, eerste ronde 19 sep.
> Plan (gearchiveerd): `docs/plans/archive/PLAN_PAKBON_AUTOPRINT.md`.
> Alleen voor tenant `korenschoof` (Korenschoof). Geen instelling per tenant, geen UI.

## Wat het doet

Elke ochtend om 05:00 haalt een print-agent op de server in de bakkerij (`feature-server`) de
pakbonnen van vandaag op bij MadeFlow en stuurt ze op A5 naar de Canon GX7100. Na 05:00 komen er
geen bestellingen meer bij (cut-off), dus een ronde per dag volstaat. Is er niets te printen, dan
is dat een geslaagde ronde met nul pakbonnen. Is de ronde er om 05:30 niet geweest, dan mailt
MadeFlow de bakker. Is het A5-papier op, dan pusht de agent een melding naar de Home
Assistant-app op de telefoon; de printer drukt af zodra de lade gevuld is.

## Waarom het bestaat

De productowner wil de pakbonnen bij binnenkomst in de printer vinden, zonder klikken. Prod (de hostingprovider) kan
de printer niet bereiken en de printer accepteert over IPP geen PDF (alleen raster), dus de
agent in de bakkerij haalt de PDF op (pull) en print via CUPS. De PDF komt nooit in `media/`
(zonder auth bereikbaar) maar wordt als response gestreamd.

## Waar de code leeft

Per commit aangevuld.

- `orders/models/pakbon_print.py` -> `PakbonPrintAgent`: tenant-gebonden, intrekbare
  machinecredential (alleen SHA-256-hash, `revoked_at`, label uniek per tenant onder actieve
  agents via `UniqueConstraint`). Migratie `orders/0077_pakbonprintagent.py` (COMMIT_1a).
- `orders/models/pakbon_print.py` -> `PakbonPrintRun`: een ophaalronde (tenant, agent, datum,
  aantal, tijdstip). Migratie `orders/0078_pakbonprintrun.py` (COMMIT_3b).
- `orders/services/pakbon_print_run.py` -> `registreer_print_run`, zie "Run-registratie" (COMMIT_3b);
  `tenants_met_actieve_agent`, `heeft_run_voor_dag`, `meld_gemiste_ophaalronde`, zie "Bewaking" (COMMIT_4).
- `orders/models/pakbon_print.py` -> `PakbonPrintAlarm`: dedupe-marker per (tenant, datum) voor de
  gemist-mail. Migratie `orders/0079_pakbonprintalarm.py` (COMMIT_4).
- `orders/management/commands/check_pakbon_print_runs.py` -> bewaking, cron 05:30 in
  `scripts/crontab`; mail `templates/emails/pakbon_print_gemist.html` (COMMIT_4).
- `scripts/print_agent/pakbon_print_agent.py` -> het host-script op `feature-server` (buiten Docker,
  alleen standaardbibliotheek), env-voorbeeld `madeflow-print-agent.env.example`, unit-tests
  `test_pakbon_print_agent.py`, zie "Agent-script" (COMMIT_5a).
- een intern runbook (niet in de open-source-uitgave) -> inrichten op `feature-server`: CUPS, queue,
  lege-lade-test, env, token, E2E, cron, rotatie, rollback (COMMIT_5b; het handwerk-blok).
- `api/serializers/pakbon_print.py` -> `PakbonPrintDagQuerySerializer` (`datum` optioneel, venster
  vandaag plus/min 7 dagen, NL-foutzin) (COMMIT_3b).
- `api/views/pakbon_print.py` -> `PakbonPrintDagView` met `PakbonPrintAgentPermission` en
  `PakbonPrintAgentIPRateThrottle`; route `api/urls.py` (`api:pakbon-print-dag`); registry-regels in
  `tests/auth_entrypoints.json` (`drf_auth_exceptions`), zie "Endpoint" (COMMIT_3b).
- `orders/services/pakbon_print_agent.py` -> issue, lookup en revoke, zie "Credential"
  (COMMIT_1a).
- `orders/management/commands/provision_pakbon_print_agent.py` -> `issue` en `revoke`, dunne laag
  over de service, zie "Credential uitgeven en intrekken" (COMMIT_1b).
- `orders/services/pakbon_batch.py` -> `verzamel_pakbonnen` en `pakbon_orders_voor_dag`, zie
  "Services" (COMMIT_2).
- `api/authentication/pakbon_print_agent.py` -> `PakbonPrintAgentAuthentication` en
  `PakbonPrintAgentPrincipal`, zie "API-authenticatie" (COMMIT_3a).

## Credential

`orders.services.pakbon_print_agent` is de enige laag voor uitgifte, authenticatielookup en
intrekking; spiegel van `production.services.oven_screen_device` met eigen prefix. Uitgifte
genereert 32 random bytes als `pba_` plus 43 URL-safe tekens (256 bits entropie). Alleen de
SHA-256-hash staat in `PakbonPrintAgent`; het ruwe secret bestaat uitsluitend in het eenmalige
issue-resultaat en is verborgen in diens `repr`.

Issue en revoke zijn atomische writes met elk precies een `ActivityLog`-rij
(`pakbon_print_agent_created`, `pakbon_print_agent_revoked`, `target_type="pakbon_print_agent"`)
met alleen tenant, actie, intern id en label. Een mislukte auditlog rolt de mutatie terug. Een
tweede actieve agent met hetzelfde label binnen een tenant wordt geweigerd (`ValueError` in de
service, `UniqueConstraint` op het model als vangnet); na intrekken mag het label opnieuw.

De lookup accepteert alleen het exacte issuer-schema, vereist vooraf een tenant en zoekt
tenant-gescoopt naar een niet-ingetrokken hash. Lege, misvormde, onbekende, ingetrokken en
cross-tenant secrets geven `None`; misvormd of zonder tenant zonder databasequery. Een geldige
lookup gebruikt een query en schrijft niets.

## Services

- `verzamel_pakbonnen(tenant, orders)` bouwt per order de pakbon-context (verhuisd uit de
  batch-view, gedrag ongewijzigd) en geeft `(packing_slips, skipped)` terug. Leest de regels via
  `order.lines.all()` uit de prefetch `lines__product`, dus geen query per order; de
  sort-instellingen van de tenant worden een keer gelezen. Overgeslagen: geen fulfilment-datum,
  geen klant, split-parent. Querybudget staat vast in `orders/tests_services_pakbon_batch.py`.
- `pakbon_orders_voor_dag(tenant, datum)` selecteert afhaalorders met `pickup_date` en
  bezorgorders met `delivery_date` op die dag; toonbank, wacht op betaling, geannuleerd,
  terugbetaald, mislukt en split-parents vallen af (dezelfde statussen die de orderlijst
  standaard verbergt; koude blik 18 sep 2026). Volgorde: datum, klantnaam, id. `tenant=None` geeft een
  lege queryset. De batch-view (`orders/views/pdf_views.py`) gebruikt alleen `verzamel_pakbonnen`;
  het endpoint (COMMIT_3b) gebruikt beide.
- Een interne bestelling voor een eigen verkooppunt gaat gewoon mee in de ronde, maar als
  laadlijst: `_als_laadlijst` in `orders/packing_slip_context.py` zet titel "Laadlijst", haalt de
  prijzen en het adresblok weg en zet de puntnaam onder de titel. Zie
  `docs/features/eigen-verkooppunten.md`.
- `apply_sort_settings` (was `_apply_sort_settings` in de view) sorteert de regels fail-closed
  naar sku/asc bij een corrupte BrandKit-instelling.

## API-authenticatie

De agent stuurt `Authorization: PakbonPrintAgent <secret>` (exact twee delen, ASCII). De
authenticator leest de tenant uit de host-routing (`request.tenant`), zoekt het secret via
`get_active_pakbon_print_agent` binnen die tenant en levert een `PakbonPrintAgentPrincipal`
(alleen `agent_id` en `tenant_id`; geen user, geen sessie, geen CSRF). Geen header, ander scheme,
misvormd secret, onbekend, ingetrokken, secret van een andere tenant of een request zonder
tenant: allemaal dezelfde generieke 401 (`Authentication failed.`), zonder query waar dat kan.
Waarom geen sessie: de consumer is een script op een machine; een machinecredential is
intrekbaar zonder een user aan te raken en valt buiten de 2FA-gate van de backoffice.

## Endpoint

`GET /api/v1/pakbon-print/dag/?datum=YYYY-MM-DD` op de host van de tenant (backoffice of shop),
header `Authorization: PakbonPrintAgent <secret>`. `datum` is optioneel (default vandaag, lokale
tijd; venster plus/min 7 dagen).

| Antwoord | Betekenis |
|---|---|
| 200 `application/pdf` | De pakbonnen van die dag, `Content-Disposition: attachment; filename="pakbonnen-<datum>.pdf"`, header `X-Pakbon-Aantal: <n>`; papierformaat uit `get_packbon_paper_size(tenant)`. |
| 204 | Geen orders voor die dag; er is wel een run met aantal 0 geregistreerd. |
| 400 `invalid_datum` | Datum onleesbaar of buiten het venster; geen run. |
| 401 `authentication_failed` | Geen, verkeerd, ingetrokken of cross-tenant secret; geen run. |
| 403 `forbidden` | Een sessie of een principal van een andere tenant. |
| 405 `method_not_allowed` | Alles behalve GET. |
| 429 `throttled` | Meer dan 10 requests per minuut per client-IP (elke methode telt) (`CF-Connecting-IP`, anders `REMOTE_ADDR`; nooit `X-Forwarded-For`), ook met een fout token: de teller loopt vóór de tokencheck (anders dan het oven-screen, dat 403 geeft en pas na authenticatie telt). |
| 503 `pakbonnen_unavailable` | PDF kon niet gebouwd worden; log zonder klantdata; geen run. |

Elke 200 en 204 registreert een `PakbonPrintRun` (zie "Run-registratie"). De PDF wordt in het
geheugen gebouwd en gestreamd; niets komt in `media/`. `Cache-Control: private, no-store`.

## Run-registratie

`registreer_print_run(tenant, agent, datum, aantal)` legt elke geslaagde ophaalronde vast als
`PakbonPrintRun`, ook een lege dag (aantal 0: de agent was er, er was niets te printen). Meerdere
runs per dag mogen (retry van de agent), elke call is een eigen rij. Elke run schrijft een
`ActivityLog`-regel `pakbon_print_opgehaald` met `actor=None` en alleen datum en aantal in
`changes`. Fail-closed: geen tenant, agent van een andere tenant of negatief aantal geeft
`ValueError` zonder write. Een agent met runs kan niet verwijderd worden (`PROTECT`); intrekken
gaat via `revoked_at`.

## Agent-script

`python3 scripts/print_agent/pakbon_print_agent.py [--env PAD] print [--datum YYYY-MM-DD]` draait
om 05:00 uit de host-crontab van `feature-server` (Python 3.12, geen pip). Env-bestand
`/etc/madeflow-print-agent.env` (root, 600; wereld-leesbaar geeft alleen een waarschuwing):
`MADEFLOW_URL`, `MADEFLOW_TOKEN`, `PRINTER` verplicht; `HA_URL`, `HA_TOKEN`, `HA_NOTIFY`,
`PAPIER_OP_TREFWOORDEN` (default `media-empty,media-needed`; de Canon GX7100 meldt bij een lege
A5-lade `media-empty-error media-needed-error` en bij een lege A4-lade niets, gemeten 18 sep 2026,
dus de default volstaat en de check is per lade),
`LOG`, `BEWAAK_SECONDEN` (600) optioneel. Ontbreekt iets of heeft een URL geen http(s)-schema: exit 2.

Flow per run: `lpstat -l -p` lezen (lade al leeg = push zodra bekend is hoeveel er wachten);
GET op het dag-endpoint met `Authorization: PakbonPrintAgent <token>` en User-Agent
`MadeFlow-PakbonPrintAgent/1.0` (Cloudflare blokkeert `Python-urllib` met error 1010), time-out 60 s, drie
pogingen met twee minuten ertussen (401, 5xx, geen verbinding); 204 = "niets te printen", exit 0;
200 = PDF naar een tijdelijk bestand (0600), `lp -d <queue> -o media=<formaat>` met het formaat
uit de header `X-Packbon-Paper` (A5 of A4, de pakbon-instelling van de tenant), bestand
direct daarna weg (ook bij een fout); dan tot `BEWAAK_SECONDEN` elke 30 s kijken: job uit de
wachtrij en IPP `job-state = completed` (via `ipptool`, want `lpstat` toont geen job-state op
CUPS 2.4) = `klaar` (exit 0, ook als de printer daarna papier-op meldt omdat de laatste pakbon
het laatste vel pakte); `aborted` of `canceled` (CUPS heeft de job afgebroken, bijvoorbeeld een
filterfout) = push en `afgebroken`, exit 1; geen bruikbare `ipptool`, dan geldt de job als klaar
met een waarschuwing in de log; trefwoord papier-op terwijl de job nog wacht = een push "A5-lade is leeg,
{n} pakbonnen wachten" en de job blijft in CUPS staan tot de lade gevuld is; storing (jam, klep
open, gestopt) = een push; na de time-out nog in de wachtrij zonder herkend trefwoord = een push
"Pakbonnen staan al {m} minuten in de wachtrij, kijk even naar de printer". Nooit meer dan een
push per oorzaak per run (lade leeg vooraf plus een printfout daarna zijn twee oorzaken, dus twee
pushes). Ophalen mislukt na drie pogingen: push "Pakbonnen van {datum} niet opgehaald:
{reden}", exit 1. Elke run een logregel:
`datum=... aantal=... job=... status=... uitkomst=...` (klaar, papier_op, storing, wachtrij,
afgebroken, niets_te_printen, niet_opgehaald, printfout, onverwachte_fout); nooit klantdata in
log of push. Elke onverwachte fout eindigt in een push en exit 1, nooit in een kale traceback.

Push: `POST {HA_URL}/api/services/{HA_NOTIFY}` met `Authorization: Bearer {HA_TOKEN}`, body
`{"title", "message"}`, time-out 20 s. Zonder `HA_TOKEN` of bij een fout: loggen en doorgaan, de
push is nooit een reden om niet te printen. Prod kan Home Assistant niet bereiken; daarom pusht de
agent en mailt de server (zie "Bewaking").

Tests: `python -m unittest scripts.print_agent.test_pakbon_print_agent` (geen Django, alles
gepatcht). `scripts/` valt buiten mypy in `mypy.ini`; het script is met `mypy --strict` schoon
(handmatig gedraaid, 18 sep 2026).

## Bewaking

De server kijkt naar data, niet naar processen: om 05:30 draait `check_pakbon_print_runs`, en
om 06:30 nog een keer als hertry (faalt de mail om 05:30, dan is de marker teruggedraaid en mailt
de tweede run alsnog; normaal is die een no-op). Voor
elke tenant met minstens een actieve `PakbonPrintAgent` zonder `PakbonPrintRun` op die dag (en
opgehaald op of na die dag zelf; een handmatige run met `--datum morgen` telt dus niet) stuurt
`meld_gemiste_ophaalronde` een mail naar `tenant.notification_email` (fallback
`BAKERY_NOTIFICATION_EMAIL`): "De pakbonnen van {datum} zijn vanochtend niet opgehaald door de
printer. Controleer of de print-computer aanstaat en print ze zo nodig handmatig via
Bestellingen." met een knop naar de bestellingen van die dag. Dat dekt ook "de print-computer
was uit" en "het token is ingetrokken".

Dedupe via `PakbonPrintAlarm.get_or_create(tenant, datum)`: een mail per tenant per dag. Geen
ontvanger: niets versturen, marker weg, waarschuwing in de log. Mail mislukt (provider zegt nee,
of een template-, brand- of providerfout gooit een exception): marker weg, de overige tenants
komen gewoon aan de beurt en het commando eindigt non-zero (de cron-faal-hook vangt het; de volgende run probeert opnieuw). Elke
verstuurde melding geeft een `ActivityLog`-regel `pakbon_print_gemist_gemeld` (`actor=None`).
Tenants zonder agent: no-op, geen mail. `--dry-run` toont alleen; `--datum YYYY-MM-DD` controleert
een andere dag (E2E op feature); een datum in de toekomst kan alleen met `--dry-run`, anders zou de
test de dedupe-marker van die ochtend verbruiken.

## Credential uitgeven en intrekken

Zet eerst de schakelaar `pakbon_print_enabled` aan voor de bakkerij (standaard uit, zie
[optionele-onderdelen.md](optionele-onderdelen.md)). Uit = `issue` weigert, een bestaand
credential werkt niet en de bakkerij valt uit de bewaking.

In de webcontainer van de juiste omgeving (feature: `bakery-feature-web-1`, prod:
`bakery-platform-web-1`; rood, altijd eerst de host bevestigen):

```
python manage.py provision_pakbon_print_agent issue --tenant korenschoof --label printer-bakkerij
python manage.py provision_pakbon_print_agent revoke --tenant korenschoof --agent-id <id> --confirm
```

`issue` schrijft twee regels: eerst de metadata (tenant, agent-id, label), daarna precies een keer
`Eenmalig secret: pba_...`. Dat secret gaat direct in het env-bestand van de agent en staat nergens
anders. Een label dat al actief is binnen de tenant (hoofdletterongevoelig) wordt geweigerd; een
agent van een andere tenant, een onbekend id of een al ingetrokken agent geeft dezelfde
foutmelding zonder write. Token-rotatie is `revoke` + `issue` + env bijwerken in een sessie.

## Hoe je het test

```
python manage.py test orders.tests_models_pakbon_print_agent orders.tests_services_pakbon_print_agent orders.tests_provision_pakbon_print_agent_command orders.tests_services_pakbon_batch orders.tests_packing_slip_pdf_flow api.tests.test_pakbon_print_agent_authentication orders.tests_services_pakbon_print_run api.tests.test_serializers_pakbon_print api.tests.test_pakbon_print_view tests.test_auth_entrypoints orders.tests_services_pakbon_print_bewaking
```

- `test_actief_label_is_uniek_per_tenant` - de `UniqueConstraint` op (tenant, label) voor actieve agents.
- `test_for_tenant_isoleert_agents` - tenant-isolatie van de manager.
- `test_issue_geeft_goed_gevormd_secret_en_trimt_label` - secret voldoet aan `^pba_[A-Za-z0-9_-]{43}$`.
- `test_database_bewaart_alleen_sha256_hash` - geen ruw secret in de database.
- `test_secret_van_tenant_a_op_tenant_b_geeft_none` - tenant-isolatie van de lookup.
- `test_ingetrokken_secret_geeft_none` - intrekken sluit de deur direct.
- `test_ontbrekende_tenant_en_misvormde_secrets_doen_geen_query` - fail-closed zonder query.
- `test_dubbel_actief_label_binnen_tenant_wordt_geweigerd` en `test_zelfde_label_na_intrekken_mag_weer`.
- `test_revoke_over_tenantgrens_faalt_gesloten` - revoke is tenant-gescoopt.
- `test_issue_toont_secret_precies_eenmaal_en_bewaart_alleen_hash` - commando: twee regels, secret een keer.
- `test_geen_actie_verplichte_optie_of_secret_argument_faalt_zonder_write` - commando accepteert geen secret als argument.
- `test_querybudget_groeit_niet_per_order` - batch-opbouw zonder N+1 op orderregels.
- `test_andere_dag_geannuleerd_toonbank_en_split_parent_vallen_af` - dag-selectie sluit uit wat geen pakbon krijgt.
- `test_cross_tenant_secret_faalt_met_een_query` - authenticatie: secret van tenant A op host B is 401.
- `test_happy_path_levert_pdf_met_aantal_en_registreert_een_run` - endpoint: PDF, header, run, ActivityLog.
- `test_elfde_get_binnen_een_minuut_geeft_429` - endpoint: IP-throttle.
- `test_agent_zonder_run_vandaag_krijgt_een_mail_met_datum_en_knop` - bewaking: ontvanger, onderwerp, datum, knop.
- `test_mailfout_draait_marker_terug_en_faalt_non_zero` - bewaking: heartbeat-patroon bij een mailfout.
- `test_papier_op_tijdens_printen_geeft_precies_een_push` - agent: een push per oorzaak per run.
- `test_printfout_ruimt_op_pusht_en_geeft_1` - agent: de PDF blijft nooit op schijf.

## E2E op de feature-server (18 sep 2026)

Host `feature-server`, CUPS 2.4.7, queue `canon-pakbon` (driverless), tenant `testbakker-feature`,
agent-id 1, dag 2026-09-17 met 3 orders:

```
2026-09-18 17:35:17,679 INFO datum=2026-09-17 aantal=3 job=canon-pakbon-4 status=schoon uitkomst=klaar
run: 2026-09-17 3 2026-09-18T15:34:17+00:00 agent 1
activitylog: pakbon_print_opgehaald {'datum': '2026-09-17', 'aantal': 3} actor None
```

Vooraf gemeten: testprint uit tray 1 (A5); lege A5-lade geeft `media-empty-error media-needed-error`
en de job wacht tot de lade gevuld is (job 2 daarna `completed`); lege A4-lade geeft geen melding.
Eerste run faalde met Cloudflare error 1010 op de `Python-urllib` User-Agent, opgelost met een eigen
User-Agent. `lpstat -W successful` bestaat niet op CUPS 2.4, job-state via `ipptool`.

Daarna: HA-push getest (`push ok: True`, service `notify/mobile_app_iphone`), root-cron
05:00 en logrotate op de host gezet, gemist-mail voor 2026-09-16 echt verstuurd naar het
`notification_email` van de feature-tenant (tweede run: `al_gemeld`). Release v2.89.0 dezelfde avond;
stap 10 gedaan: prod-token voor `korenschoof` (agent-id 1 op prod) rechtstreeks in het env-bestand,
`MADEFLOW_URL=https://backoffice.korenschoof.example`, auth-check via POST (405 met geldig token, 401
zonder), feature-token ingetrokken. Eerste echte ronde: 19 sep 2026 05:00 voor `korenschoof`.

## Wat je hier niet moet doen

- **Niet** `token_hash` lezen of vergelijken buiten `orders/services/pakbon_print_agent.py`.
- **Niet** het ruwe secret loggen, in `changes` zetten of als commando-argument doorgeven.
- **Niet** een gedeelde "device"-abstractie met `OvenScreenDevice` bouwen; de spiegel is bewust
  (buiten scope in het plan).
- **Niet** de PDF naar `media/` schrijven; die is zonder auth bereikbaar.

## Productielijst om 00:00 (sinds 14 nov 2026)

Dezelfde agent print ook de productielijst: donderdag 00:00 voor donderdag en vrijdag, zaterdag
00:00 voor zaterdag en zondag, op A4 uit lade 2. De bakker bakt voor een of twee dagen en wil het
vel bij binnenkomst in de printer vinden.

- Endpoint: `GET /api/v1/productielijst-print/?start=YYYY-MM-DD&dagen=N` (`api:productielijst-print`),
  zelfde header en credential als de pakbonnen. `start` is optioneel (default vandaag, venster
  plus/min 7 dagen), `dagen` 1 t/m 3 (default 2). 200 met de PDF, 204 als er niets te bakken is,
  400 `invalid_query`, 503 `productielijst_unavailable`; 401/403/405/429 als bij de pakbonnen.
- `api/views/productielijst_print.py` -> `ProductielijstPrintView`, erft authenticatie, permission
  en throttle van `PakbonPrintDagView`; `api/serializers/productielijst_print.py` valideert de query.
- De PDF is `production/pdfs/productielijst_pdf.py` (per dag Besteld, Los, Totaal), dezelfde als
  de knop in het productiescherm. Bovenaan staat "stand van <dag> <tijd>".
- Agent: actie `productielijst [--start] [--dagen]` in `scripts/print_agent/pakbon_print_agent.py`;
  lp-opties uit `PRODUCTIELIJST_LP_OPTIES` (default `media=iso_a4_210x297mm`).

Bewuste keuzes (productowner, 14 nov 2026): het vel is een momentopname van 00:00, er volgt geen tweede
vel als er later iets bijkomt; er is geen run-registratie, geen gemist-mail en geen push bij
papier op of storing. Alleen een logregel in `/var/log/madeflow-print-agent.log`. Het
bereidingsoverzicht print niet mee.
