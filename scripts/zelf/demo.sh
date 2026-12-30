#!/usr/bin/env bash
# Losse wegwerp-demo met de fictieve Voorbeeldbakkerij (docs/features/zelf-installeren.md, "Demo").
# Draait als eigen Docker-project (bakkerij-demo) met eigen volumes en .env.demo, dus nooit in
# de database van je echte bakkerij. Opnieuw draaien verandert niets aan een gevulde demo.
#   scripts/zelf/demo.sh        demo maken of starten
#   scripts/zelf/demo.sh weg    demo stoppen en alle demodata weggooien
set -euo pipefail

cd "$(dirname "$0")/../.."

export ENV_FILE=.env.demo
export HTTP_PORT="${DEMO_PORT:-8090}"
export HTTPS_PORT="${DEMO_HTTPS_PORT:-8453}"
export MAILPIT_PORT="${DEMO_MAILPIT_PORT:-8035}"
compose=(docker compose -p bakkerij-demo --env-file .env.demo -f docker-compose.yml)

if [ "${1:-}" = "weg" ]; then
    [ -f .env.demo ] || { echo "Geen demo gevonden."; exit 0; }
    "${compose[@]}" down -v
    echo "Demo en demodata verwijderd."
    exit 0
fi

bash scripts/zelf/install.sh demo
"${compose[@]}" up -d --build db redis web caddy

wacht_op_web() {
    for _ in $(seq 1 60); do
        if "${compose[@]}" exec -T web python -c \
            "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz/')" \
            >/dev/null 2>&1; then
            return 0
        fi
        sleep 3
    done
    echo "De demo start niet; bekijk de logs met: docker compose -p bakkerij-demo logs web" >&2
    exit 1
}

echo "Wachten tot de demo klaar is..."
wacht_op_web

uitvoer="$("${compose[@]}" exec -T web python manage.py maak_demo_tenant)"
tenant_id="$(printf '%s\n' "$uitvoer" | tail -1)"
"${compose[@]}" exec -T web python manage.py seed_fictieve_demo --tenant-id "$tenant_id"
# De routetabel van web staat vijf minuten in het geheugen; herstart zodat de demo-adressen meteen werken.
"${compose[@]}" restart web >/dev/null
wacht_op_web

echo ""
echo "Webshop:    http://voorbeeldbakkerij.localhost:${HTTP_PORT}/"
echo "Backoffice: http://voorbeeldbakkerij-backoffice.localhost:${HTTP_PORT}/"
printf '%s\n' "$uitvoer" | sed -n '1,2p'
echo "Opruimen:   make demo-weg"
