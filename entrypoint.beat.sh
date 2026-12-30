#!/bin/sh
set -e

# Celery Beat: plant de geplande taken uit core/planning.py (PLAN_CELERY_BEAT). Eén per
# installatie. Alleen bij PLANNING_BRON=beat; bij cron (de standaard) plant de cron-container
# en wacht deze container stil, zodat de taken nooit via beide routes tegelijk starten.
echo "Beat container started at $(date)"
unset DATABASE_URL_EIGENAAR DATABASE_URL_BACKUP POSTGRES_USER POSTGRES_PASSWORD

if [ "${PLANNING_BRON:-cron}" != "beat" ]; then
    echo "PLANNING_UIT: PLANNING_BRON=${PLANNING_BRON:-cron}, cron plant; beat wacht."
    exec sleep infinity
fi

echo "PLANNING_PROFIEL=${PLANNING_PROFIEL:-hlw}"
# Schemabestand op een volume (/app/beat): na een herstart weet Beat wat al gelopen is en haalt
# een gemiste run één keer in (taken met inhalen=False slaan over als ze te laat zijn).
exec celery -A bakery_backoffice beat \
    --loglevel=info \
    --schedule=/app/beat/celerybeat-schedule
