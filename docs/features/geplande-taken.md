# Geplande taken

Alle terugkerende taken (herinneringen, factuurrun, boekhoudsync, opruimen, controles) staan in
één takenlijst. Vandaag start cron ze per taak als vers Django-proces; na de overstap plant
Celery Beat ze en draaien ze in een vaste, begrensde worker (PLAN_CELERY_BEAT, dec 2026).

Overstap en terugrollen: `docs/runbooks/geplande-taken-overstap.md`. Waarom: ADR-0029.

## Waar de code leeft
- `core/planning.py` - de takenlijst (`TAKEN`): naam, crontab-schema, command, argumenten,
  profielen (`hlw`, `klanten`, `demo`, `zelf`), `geld`, `limiet`, `inhalen`. Pure data.
- `scripts/crontab`, `deploy/installaties/{klanten,demo}.crontab`, `deploy/zelf/crontab` - de
  cron-route; moeten exact de takenlijst van hun profiel volgen.
- `scripts/run_cron_command.sh` - wrapper van de cron-route; zijn geldlijst volgt `GELD_COMMANDS`.
- `platform_admin/architecture_cron.py` - het architectuur-dashboard; schema's volgen de lijst.

## Regels
- Geldtaken (12): maken, boeken of stemmen geld af. Eigen plek, nooit automatisch herhaald na een
  gedode worker, wel altijd gemeld.
- `ALLEEN_CRON` (`run_code_audit`, `run_superaudit`): blijven op cron tot ze naar de Mac gaan
  (productowner 26 dec 2026).
- `backup_db.sh` blijft shell in de cron-container.
- Besluiten 21 dec 2026: `mirror_accounting --proefdag` geschrapt, `refresh_demo_orders` alleen
  op demo, `generate_recurring_orders` elk uur op :04.

## Testen
- `python manage.py test tests.test_planning` - takenlijst gelijk aan de vier crontabs, de
  wrapper en het dashboard; elk command bestaat; onbekende namen falen.

## Slot per taak (Redis)
`core/services/planning.py::slot` - sleutel `planning:slot:<command_met_args>`, `SET NX EX` met
token, TTL = harde limiet + 60 s, vrijgeven alleen met het eigen token. `run_cron` neemt het
slot naast de flock van de wrapper; de Beat-taak neemt hetzelfde slot. Bezet = `CRON_OVERGESLAGEN`,
exitcode 0. Redis weg of niet ingesteld = taak loopt door met waarschuwing
(`planning_slot_zonder_redis`): in de cron-route beschermt flock dan nog, en in de Beat-route
kan zonder Redis geen taak worden afgeleverd.
- Test: `python manage.py test core.tests_services_planning`.

## De planningstaak (Beat-route)
`core.tasks.planningstaak(naam)` - Beat stuurt alleen een naam uit de takenlijst; een onbekende
naam faalt (`KeyError`), dus nooit een vrij command van buiten. De logica staat in
`core/services/planning.py::voer_planningstaak_uit`:
- slot (zie boven), `close_old_connections()` voor en na;
- een kopie van de contextvars en een eigen Sentry-scope, zodat tenant, correlation-id
  (`cron-<uuid>`) en tags niet doorlekken naar de volgende taak in hetzelfde workerproces;
- `call_command` met uitvoer naar een buffer; de laatste 4000 tekens gaan als
  `planning_uitvoer`-logregel mee (met correlation-id);
- logregels `planning_start`, `planning_klaar` (met duur), `CRON_OVERGESLAGEN`,
  `CRON_TIJDSLIMIET`; bij elke fout `meld_afgebroken` (ERROR-log, Sentry, platformmail, bij de
  factuurrun de achterstandstoets) en daarna opnieuw opgooien.
- `meld_afgebroken` is dezelfde logica als `manage.py meld_cron_afgebroken` (cron-route).

## Als een worker sneuvelt
- `acks_late=True`, `reject_on_worker_lost=False`: een gedood workerkind (geheugen vol, kill) of
  een harde tijdslimiet zet de taak niet terug in de queue. Zo herstart een taak die steeds het
  geheugen vol laat lopen niet eindeloos, en loopt een geldtaak nooit dubbel.
- Wel altijd een melding: `core/tasks.py::meld_gedode_planningstaak` (signaal `task_failure` in
  het hoofdproces) logt `CRON_AFGEBROKEN` en roept `meld_afgebroken` aan. De volgende geplande
  run vangt het werk op; voor de factuurrun ook `controleer_factuurrun` om 06:35.
- `CELERY_BROKER_TRANSPORT_OPTIONS["visibility_timeout"] = 3600`: ruim boven de langste
  planningstaak (1800 + 60 s), anders levert Redis een lopende taak een tweede keer af.
- `CELERY_TIMEZONE = "UTC"`, net als cron: de cron-daemon draait op UTC, `TZ=` in de crontab
  geldt alleen voor de taak. Alle tijden in `core/planning.py` zijn dus UTC (factuurrun 06:05
  UTC, zoals `RUN_UUR_UTC`). Controle en inhalen rekenen met de klok van Beat
  (`_beat_klok`); `TijdzonePerSeizoenTest` bewijst dat voor de geldtaken in winter en zomer.
- Opnieuw afgeleverd bericht (deploy of gecrasht hoofdproces, na de visibility-timeout): de taak
  ziet `redelivered`, logt `CRON_HERHAALD`; een geldtaak draait dan niet opnieuw maar meldt.
  De planning-workers krijgen bij een deploy 2 minuten (`stop_grace_period`) om af te ronden.

## Beat-schema per installatie
`core/planning.py::beat_schema(profiel)` maakt `CELERY_BEAT_SCHEDULE` (settings/base.py) uit de
takenlijst, voor `PLANNING_PROFIEL` (standaard `hlw`). Per regel: `core.tasks.planningstaak`
met alleen de naam, queue `planning-geld` of `planning`, `soft_time_limit` = limiet,
`time_limit` = limiet + 60 s. Na een herstart haalt Beat een gemiste run één keer in
(schemabestand op een volume); taken met `inhalen=False` (bakdagherinnering, reviewverzoeken,
bestelherinnering accounts, factuurherinneringen) slaan over als ze meer dan 30 minuten na hun
tijd starten (`CRON_TE_LAAT`).

## Containers en de schakelaar
`PLANNING_BRON=cron|beat` (standaard `cron`), per installatie in de compose-omgeving (secrets of
`deploy/installaties/*.installatie`; `scripts/deploy_compose_up.sh` laat de sleutel toe).
- `beat` (256 MB, `entrypoint.beat.sh`): plant bij `beat`, schemabestand op volume `beat_data`;
  bij `cron` wacht hij stil (`PLANNING_UIT`). Krijgt `PLANNING_PROFIEL` (standaard `hlw`).
- `planning-worker` (queue `planning`, 2 tegelijk, 768 MB) en `planning-geld-worker` (queue
  `planning-geld`, 1 tegelijk, 512 MB): vaste concurrency, nieuw kind na 250 MB of 50 taken.
  Bij `cron` wachten ze stil, zodat ze in de overgangstijd geen geheugen kosten.
- `cron`: bij `beat` installeert hij `<crontab>.beat`: de back-up, de backupcontrole en (alleen
  Korenschoof) de audits. Bij `cron` de volle crontab zoals altijd.
- Geen van de drie nieuwe diensten krijgt beheersleutels, de backuprol, een poort of de back-ups.
- Logs: de taken loggen naar stdout van de worker (`docker logs <project>-planning-worker-1`),
  niet meer naar `/app/logs/cron.log`.
- Test: `python manage.py test tests.test_planning_containers` (draait de entrypoints echt, met
  nep-`celery` en nep-`sleep`).

## Planningscontrole
- Elke geslaagde planningstaak zet `planning:laatst:<naam>` (tijd, duur) in Redis
  (`noteer_gelopen`), ook via de cron-route (`run_cron`, `noteer_cron_run`), 400 dagen bewaard
  (jaartaken). Een mislukte of te late taak niet: die moet in de controle opvallen.
- `manage.py planning_controle` (elk kwartier op :10/:25/:40/:55, alleen via Beat) zet
  `planning:controle` = `{tijd, profiel, achterstallig}`: taken waarvan een geplande run meer dan
  limiet + 15 minuten voorbij is zonder geslaagde run.
- De kwartiercontrole (`deploy/beveiligingsmelding/lees.sh` -> `controle.py`) leest per installatie
  de bron uit de beat-container, die sleutel en de OOM-tellers van de planning-workers, en meldt
  bij bron `beat`: `planning-stil` (controle weg of ouder dan 35 min: Beat plant niet of de worker
  draait niet), `planning-achter:<taak>` en `planning-oom:<worker>`. De drie planning-containers
  staan in de dienstenlijst zodra de beat-container bestaat.
- Tests: `core.tests_services_planning` en `python3 deploy/beveiligingsmelding/test_controle_planning.py`.
