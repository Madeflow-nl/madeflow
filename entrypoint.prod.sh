#!/bin/sh
set -e

# Databaserol (ADR-0019 Regel 7). Op prod en feature draaien migraties en het inrichten van de rollen
# in de eenmalige `migrate`-service (MIGRATIE_IN_WEB=0); dan kent deze container de eigenaarsrol
# niet eens. Anders (staging, oude compose) doet web het zelf, zoals vroeger.
ROL_MODUS=""
if [ -n "${DATABASE_URL_EIGENAAR:-}" ]; then
    ROL_MODUS=1
fi
if [ "${MIGRATIE_IN_WEB:-1}" != "0" ]; then
    "$(dirname "$0")/entrypoint.migrate.sh"
fi
unset DATABASE_URL_EIGENAAR DATABASE_URL_BACKUP
# Met de app-rol heeft gunicorn het eigenaarswachtwoord niet nodig; weg uit de omgeving. De
# db-container houdt het wel.
if [ -n "$ROL_MODUS" ]; then
    unset POSTGRES_USER POSTGRES_PASSWORD
fi
python manage.py db_rol_controleer

echo "Collecting static files..."
python manage.py collectstatic --noinput

# --no-control-socket: gunicorn >= 25.1 maakt standaard een unix-socket gunicorn.ctl
# in de werkmap (/app) voor het beheertool gunicornc. appuser mag daar niet schrijven,
# wat bij elke start "[ERROR] Control server error: Permission denied" logde. Het tool
# wordt niet gebruikt, dus uit. Zelfde vlag staat op de CMD in de Dockerfile.
echo "Starting gunicorn..."
exec gunicorn bakery_backoffice.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers 1 \
    --threads ${GUNICORN_THREADS:-8} \
    --worker-class gthread \
    --timeout ${GUNICORN_TIMEOUT:-300} \
    --access-logfile - \
    --error-logfile - \
    --no-control-socket
