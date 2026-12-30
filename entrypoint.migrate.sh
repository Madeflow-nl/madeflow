#!/bin/sh
set -e

# Migraties en databaserollen (ADR-0019 Regel 7). Draait als eenmalige `migrate`-service vóór web,
# worker en cron (docker-compose.prod.yml), zodat alleen deze container de eigenaarsrol kent. Zonder
# eigen service (staging, oude compose) roept entrypoint.prod.sh dit script zelf aan.
#
# Met DATABASE_URL_EIGENAAR: migreren en de app- en backup-rol inrichten als eigenaar. Zonder:
# alles op DATABASE_URL, zoals vroeger (terugvalweg).
APP_DATABASE_URL="$DATABASE_URL"
if [ -n "${DATABASE_URL_EIGENAAR:-}" ]; then
    export DATABASE_URL="$DATABASE_URL_EIGENAAR"
fi

echo "Running migrations..."
python manage.py migrate --noinput

echo "Creating cache table..."
python manage.py createcachetable

if [ -n "${DATABASE_URL_EIGENAAR:-}" ]; then
    echo "Setting up the database roles..."
    DATABASE_URL_APP="$APP_DATABASE_URL" python manage.py db_rol_inrichten
fi
echo "Migraties en rollen klaar."
