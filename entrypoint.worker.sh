#!/bin/sh
set -e

echo "Worker container started at $(date)"

# De eigenaarsrol is alleen voor migraties in de web-container (ADR-0019 Regel 7). Met de app-rol
# heeft de worker ook het eigenaarswachtwoord niet nodig.
if [ -n "${DATABASE_URL_EIGENAAR:-}" ]; then
    unset POSTGRES_USER POSTGRES_PASSWORD
fi
unset DATABASE_URL_EIGENAAR DATABASE_URL_BACKUP
echo "CELERY_WORKER_QUEUES=${CELERY_WORKER_QUEUES:-celery}"
echo "CELERY_WORKER_AUTOSCALE=${CELERY_WORKER_AUTOSCALE:-4,2}"

# Planning-workers (PLAN_CELERY_BEAT) draaien alleen als Beat plant. Bij PLANNING_BRON=cron wachten
# ze stil, zodat ze in de overgangstijd geen geheugen innemen naast de cron-container.
case "${CELERY_WORKER_QUEUES:-celery}" in
    planning*)
        if [ "${PLANNING_BRON:-cron}" != "beat" ]; then
            echo "PLANNING_UIT: PLANNING_BRON=${PLANNING_BRON:-cron}, deze worker wacht."
            exec sleep infinity
        fi
        ;;
esac

# Vaste concurrency (planning-workers) in plaats van autoscale, en een nieuw kind na een geheugen-
# of takengrens, zodat een command dat lekt het kind niet laat groeien.
# Celery leest elke CLI-optie ook uit env met prefix CELERY_ (click): een CELERY_WORKER_AUTOSCALE
# uit de gedeelde env zou dan naast --concurrency gelden en wint (stap 9 op test: planning-worker
# schaalde 1-2 kinderen). Bij vaste concurrency dus weg ermee.
schaal="--autoscale=${CELERY_WORKER_AUTOSCALE:-4,2}"
if [ -n "${CELERY_WORKER_CONCURRENCY:-}" ]; then
    schaal="--concurrency=${CELERY_WORKER_CONCURRENCY}"
    unset CELERY_WORKER_AUTOSCALE
fi
extra=""
[ -n "${CELERY_WORKER_MAX_MEMORY_PER_CHILD:-}" ] && \
    extra="$extra --max-memory-per-child=${CELERY_WORKER_MAX_MEMORY_PER_CHILD}"
[ -n "${CELERY_WORKER_MAX_TASKS_PER_CHILD:-}" ] && \
    extra="$extra --max-tasks-per-child=${CELERY_WORKER_MAX_TASKS_PER_CHILD}"

# -Q stuurt welke queue(s) deze worker consumeert. Default = `celery`
# (backups/Moneybird/Google-sync). De mail-worker zet CELERY_WORKER_QUEUES=mail
# zodat de ochtendpiek een eigen worker krijgt (mail-queue nooit-kwijt COMMIT_3).
exec celery -A bakery_backoffice worker \
    --loglevel=info \
    --pool=prefork \
    --queues=${CELERY_WORKER_QUEUES:-celery} \
    $schaal $extra
