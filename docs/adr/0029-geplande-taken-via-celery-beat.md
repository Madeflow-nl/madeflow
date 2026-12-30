# ADR-0029: Geplande taken via Celery Beat, niet via cron

- **Status**: Geaccepteerd (26 december 2026)
- **Datum**: 2026-12-26
- **Context**: Plan `docs/plans/PLAN_CELERY_BEAT.md`. De productowner 21 dec 2026: "we hebben toch een veel
  betere dan cron ... celery ja die bedoel ik"; bouwakkoord 26 dec ("cron ja bouw").

## Context

Elke crontaak startte een vers Django-proces (~150 MB). Op het hele uur liepen er 13 tot 18
tegelijk in een cron-container van 1,5 GB op een host van 3,8 GB met twee installaties. Op 21 dec
2026 schoot de kernel de factuurrun af (OOM, rc 137) en op test gebeurde dat vier keer. Spreiden
en een maximum tegelijk (`fix-cron-spreiden`) dempen dat, maar elke taak blijft een vers proces.
Celery, Redis en workers draaiden al.

## Beslissing

1. **Eén takenlijst in code** (`core/planning.py`). Crontabs, Beat-schema, geldlijst van de wrapper
   en het architectuur-dashboard volgen hem; tests houden ze gelijk.
2. **Celery Beat met de ingebouwde PersistentScheduler**, schemabestand op een volume, in UTC
   (zoals cron nu plant; koude blik 26 dec 2026). Geen
   `django-celery-beat`: het schema hoort in code, niet in een tabel met een admin-oppervlak.
3. **Eigen containers**: `beat` (één per installatie), `planning-worker` (2 tegelijk) en
   `planning-geld-worker` (1 tegelijk, de productowner 21 dec, 5a), elk met een vast geheugenplafond.
   Niet in de beheer-worker (die houdt de Cloudflare-sleutels) en niet als `worker -B` (dan
   draait Beat dubbel zodra iemand de worker opschaalt).
4. **Slot per taak in Redis**, gedeeld door cron en Beat. Tijdslimiet per taak (zacht en hard).
5. **Geen automatische herhaling na een gedode worker** (`reject_on_worker_lost=False`), wel altijd
   een melding (`task_failure` in het hoofdproces). Een taak die steeds het geheugen vol laat
   lopen herstart zo niet eindeloos, en een geldtaak loopt nooit dubbel.
6. **Schakelaar `PLANNING_BRON=cron|beat`** per installatie; terugrollen is één variabele.
7. **Blijft cron**: `backup_db.sh` (root, Storage Box-sleutel) en `check_backup_freshness` (de dumps
   zijn alleen voor root leesbaar), en de audits tot ze naar de Mac gaan (productowner 26 dec, 2a).
8. **Geen Flower** of ander dashboard (eerder bewust weg, zonder auth). Bewaking via
   `planning_controle` en de kwartiercontrole.

## Gevolgen

- Een taak kost geen vers proces meer; het geheugen per installatie is begrensd (256 + 768 + 512
  MB) met hooguit drie taken tegelijk.
- Logs van de taken staan in `docker logs` van de planning-workers, niet in `/app/logs/cron.log`.
- Redis heeft geen volume: wordt de redis-container opnieuw gemaakt, dan zijn wachtende taken
  weg. Beat plant ze opnieuw; `planning_controle` meldt een gemiste run.
- Zolang beide routes bestaan, zijn er twee crontabs per installatie (`<crontab>` en
  `<crontab>.beat`); dat verdwijnt na de overstap (COMMIT_10).

## Alternatieven

- Alleen spreiden en een maximum tegelijk (cron houden): bleef ~150 MB per taak, geen echte grens.
- `django-celery-beat`: schema in de database, extra migraties en een beheerscherm; niet nodig.
- Beat in de beheer-worker: breekt de scheiding van de beheersleutels (hardening 11 dec).
