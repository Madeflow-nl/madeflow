# Backup-bewaking (versheid-check)

## Wat

Fail-closed check op de database-backups: alarmeert via Sentry (level error)
en een platform-mail naar `PLATFORM_DIGEST_EMAIL` als de nieuwste
`dump_*.sql.gz` te oud (default > 2 uur), leeg (0 bytes) of afwezig is. Eén
alarm per incident (marker-file `.backup_alert_active` in de backup-dir), één
herstel-mail zodra het weer goed is.

`PLATFORM_DIGEST_EMAIL` heeft geen ingebakken default. Leeg = geen mail; de check
logt dan `platform_ontvanger_ontbreekt` op error en Sentry en marker blijven werken.
Productie en feature zetten hem via `secrets/*.env.sops`; de cron krijgt hem via de
whitelist in `entrypoint.cron.sh` (test: `tests/test_cron_env_whitelist.py`).

## Waarom

`scripts/backup_db.sh` draait elke 30 minuten via cron maar meldt falen alleen
in `/app/logs/backup.log`; offsite-sync-falen is zelfs alleen een
stderr-WARNING (regel 69). Een gecrasht script kan zichzelf niet melden, dus
deze check oordeelt van buitenaf over het resultaat.

## Waar

- SSH-runtime: tijdelijke Debian-backport van CVE-2026-60002, met offline
  rekey-, hostkey- en age/rsync-controles als Docker-buildgate. Zie
  `docs/runbooks/openssh-client-backport.md` voor herkomst en vervangprocedure.
- Service: `core/services/backup_monitor.py` - `check_backup_freshness()`
  (pure functie, `now` als parameter) + `process_backup_status()` (volgorde:
  Sentry, marker, mail best effort).
- Command: `core/management/commands/check_backup_freshness.py` -
  `--max-age-hours` (default 2), `--backup-dir` (default `/app/backups`).
  Draait alleen scherp met env-vlag `BACKUP_MONITOR_ENABLED=1` (alleen prod;
  voorkomt vals alarm op de feature-server). Exit 0 = gezond of no-op, exit 1
  = alarm of onverwachte fout.
- Mail-template: `templates/emails/backup_alert.html` (alarm én herstel).
- Cron-regel: aparte infra-commit (COMMIT_2).

## Retentie (en waarom het patroon op de prefix matcht)

`scripts/backup_db.sh` houdt `RETENTION_DAYS=7` aan en ruimt op met twee
`find`-regels. Die matchen bewust op de **prefix** (`dump_*`, `media_*`) met
`-maxdepth 1 -type f`, niet op de volledige extensie.

Reden: tot 2026-08-22 stond er `-name "dump_*.sql.gz.age"`, het formaat van na de
age-migratie (`035315eea`, 29 juni 2026). Alles wat daarvóór geschreven was heette
nog `dump_*.sql.gz` en viel dus buiten elke retentie. Gevolg: 392 bestanden van
21 tot 29 juni bleven twee maanden staan, samen 6,3 GB, en het waren juist de
onversleutelde dumps die de age-migratie wilde wegnemen. Via `rsync --delete`
stonden ze ook offsite. Kwam pas boven toen de prod-schijf op 85% liep.

De klasse-fout is niet "verkeerde extensie" maar "opruimpatroon hangt aan het
bestandsformaat". Met de prefix overleeft de regel elke volgende wissel in
compressie of encryptie.

Bewaakt door `tests/test_backup_retention.py`: die leest uit het script welke
namen het schrijft, en eist dat de cleanup-patronen ze dekken. Verandert het
schrijf-formaat zonder dat de retentie meebeweegt, dan valt CI om in plaats van
dat er stilletjes bestanden blijven liggen. De test weigert ook een patroon met
een punt erin, want dat is per definitie weer formaatgebonden.

## Hoe testen

`python manage.py test core.tests_services_backup_monitor tests.test_backup_retention
--keepdb -v0`. Handmatig:
`BACKUP_MONITOR_ENABLED=1 python manage.py check_backup_freshness --backup-dir
/tmp/leeg` hoort exit 1 + alarm te geven.

## Wat niet doen

- Geen restore-logica in dit command (runbook: `docs/runbooks/backup-restore.md`).
- Geen herhaal-mails binnen een incident; de marker-file bewaakt dat.
- Media-tarballs (`media_*.tar.gz`, 1x per dag) niet meetellen: altijd vals
  alarm op een 2-uurs drempel.

## Pipeline-integriteit

De database- en media-pipeline draaien met Bash `pipefail`: een fout in export,
compressie of encryptie stopt de run. Eerst wordt een prive tijdelijk bestand
zonder dump/media-prefix geschreven; pas na succes wordt dat atomair gepubliceerd.
De versheid-check kan daardoor geen halfgeschreven of mislukte nieuwe dump goedkeuren.
Foutinjecties op alle pipeline-stappen staan in `tests/test_backup_pipeline.py`.
De versheid-check blijft een versheidscontrole; herstelbaarheid vereist de restore-drill.
