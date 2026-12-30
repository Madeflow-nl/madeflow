#!/usr/bin/env bash
# Maakt een lege bakkerij met een beheerder (eigenaar) in een eigen installatie.
# Gebruik: scripts/zelf/bakkerij.sh "Bakkerij X" jij@example.com  (of: make bakkerij ...)
# Idempotent: bestaat de bakkerij of de beheerder al, dan verandert er niets.
set -euo pipefail

cd "$(dirname "$0")/../.."

naam="${1:?naam van de bakkerij ontbreekt}"
email="${2:?e-mailadres van de beheerder ontbreekt}"
# Met "=" erachter: een wachtwoord dat met "-" begint, leest argparse anders als een optie.
wachtwoord="$(python3 -c "import secrets; print(secrets.token_urlsafe(12))")"

compose=(docker compose -f docker-compose.yml)

# Na "make install" richt de webcontainer eerst de database in; de eerste keer duurt dat
# enkele minuten. Wie meteen een bakkerij aanmaakt, wacht hier tot dat klaar is.
klaar=""
gemeld=""
for _ in $(seq 1 180); do
    if "${compose[@]}" exec -T web python manage.py migrate --check >/dev/null 2>&1; then
        klaar=1
        break
    fi
    if [ -z "$gemeld" ]; then
        echo "De database wordt nog ingericht; even geduld (de eerste keer enkele minuten)..."
        gemeld=1
    fi
    sleep 5
done
if [ -z "$klaar" ]; then
    echo "De database is na een kwartier nog niet klaar. Kijk met: docker compose logs web" >&2
    exit 1
fi

uitvoer="$("${compose[@]}" exec -T web python manage.py create_tenant \
    --name "$naam" --admin-email "$email" --admin-password="$wachtwoord")"
echo "$uitvoer"
if printf '%s' "$uitvoer" | grep -q "Aangemaakt: Tenant"; then
    # De lege tenant "default" uit migratie core/0002 is nu overbodig (alleen als hij leeg is).
    "${compose[@]}" exec -T web python manage.py zet_lege_standaardtenant_uit
    # De routetabel van web staat vijf minuten in het geheugen; herstart zodat de nieuwe
    # adressen meteen werken.
    "${compose[@]}" restart web >/dev/null
    for _ in $(seq 1 60); do
        "${compose[@]}" exec -T web python -c \
            "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz/')" \
            >/dev/null 2>&1 && break
        sleep 2
    done
fi

slug="$("${compose[@]}" exec -T web python -c \
    "import sys; from django.utils.text import slugify; print(slugify(sys.argv[1]))" "$naam")"
domein="$(sed -n 's/^MADEFLOW_DOMAIN=//p' .env | tail -1)"
domein="${domein:-localhost}"
poort="$(sed -n 's/^HTTP_PORT=//p' .env | tail -1)"
poort="${HTTP_PORT:-${poort:-8080}}"

if [ "$domein" = "localhost" ]; then
    basis="http://%s.localhost:${poort}"
else
    basis="https://%s.${domein}"
fi

echo ""
# shellcheck disable=SC2059 - basis is een printf-sjabloon met %s voor de host.
printf "Webshop:    $basis/\n" "$slug"
# shellcheck disable=SC2059
printf "Backoffice: $basis/\n" "${slug}-backoffice"
# shellcheck disable=SC2059
printf "Kassa:      $basis/\n" "${slug}-kassa"
echo "Inloggen:   $email"
if printf '%s' "$uitvoer" | grep -q "Bestaat al: Admin user"; then
    echo "Wachtwoord: ongewijzigd (deze beheerder bestond al)"
else
    echo "Wachtwoord: $wachtwoord  (wijzig het na het inloggen)"
fi
