#!/usr/bin/env bash
# Databasedump van een eigen installatie naar ./backups/ (staat in .gitignore).
# Terugzetten: zie docs/features/zelf-installeren.md, "Backup".
set -euo pipefail
umask 077

cd "$(dirname "$0")/../.."
mkdir -p backups

doel="backups/dump_$(date -u +%Y%m%dT%H%M%SZ).sql"
deel="${doel}.deel"
trap 'rm -f "$deel"' EXIT

docker compose -f docker-compose.yml exec -T db \
    sh -c 'pg_dump --no-owner --no-privileges -U "$POSTGRES_USER" "$POSTGRES_DB"' > "$deel"

if [ ! -s "$deel" ]; then
    echo "Backup is leeg; niets bewaard. Draait de database (make up)?" >&2
    exit 2
fi
mv "$deel" "$doel"
echo "Backup: $doel"
