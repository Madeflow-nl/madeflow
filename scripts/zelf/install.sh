#!/usr/bin/env bash
# Maakt .env voor een eigen installatie (docker-compose.yml), alleen als die nog niet bestaat.
# Elke sleutel is willekeurig en uniek voor deze installatie. Een bestaande .env blijft altijd
# staan: daarin zit de sleutel waarmee opgeslagen wachtwoorden en API-sleutels versleuteld zijn.
# Zie docs/features/zelf-installeren.md.
set -euo pipefail

cd "$(dirname "$0")/../.."

# "demo" maakt .env.demo voor de losse wegwerp-demo (scripts/zelf/demo.sh): DEBUG aan en
# mail naar de console, want seed_fictieve_demo weigert elke andere omgeving.
modus="${1:-eigen}"
doel=".env"
instellingen="bakery_backoffice.settings.deploy"
poort="${HTTP_PORT:-8080}"
if [ "$modus" = "demo" ]; then
    doel=".env.demo"
    instellingen="bakery_backoffice.settings.dev"
    poort="${DEMO_PORT:-8090}"
fi

if [ -f "$doel" ]; then
    echo "$doel bestaat al en blijft ongewijzigd."
    exit 0
fi

command -v docker >/dev/null || { echo "Docker ontbreekt. Installeer Docker eerst." >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 ontbreekt (nodig om sleutels te maken)." >&2; exit 1; }

sleutel() { python3 -c "import secrets; print(secrets.token_urlsafe(48))"; }
fernet() { python3 -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"; }
db_wachtwoord="$(python3 -c "import secrets; print(secrets.token_hex(24))")"
redis_wachtwoord="$(python3 -c "import secrets; print(secrets.token_hex(24))")"

umask 077
cat > "$doel" <<EOF
# Gemaakt door scripts/zelf/install.sh op $(date -u +%Y-%m-%d). Bewaar een kopie op een veilige
# plek: zonder FIELD_ENCRYPTION_KEY zijn opgeslagen sleutels (bv. Mollie) niet meer te lezen.
DJANGO_SETTINGS_MODULE=${instellingen}
SECRET_KEY=$(sleutel)
FIELD_ENCRYPTION_KEY=$(fernet)

POSTGRES_DB=bakkerij
POSTGRES_USER=bakkerij
POSTGRES_PASSWORD=${db_wachtwoord}
DATABASE_URL=postgres://bakkerij:${db_wachtwoord}@db:5432/bakkerij
REDIS_URL=redis://redis:6379/0
# De app zet dit wachtwoord zelf in REDIS_URL.
REDIS_PASSWORD=${redis_wachtwoord}

# Adressen: <slug>.localhost (webshop), <slug>-backoffice.localhost en <slug>-kassa.localhost.
# Op een server met eigen domein: zie docs/features/zelf-installeren.md, "Op een server".
MADEFLOW_DOMAIN=localhost
# 127.0.0.1 staat erbij voor de gezondheidscontrole binnen de container.
ALLOWED_HOSTS=localhost,.localhost,127.0.0.1
SECURE_COOKIES=0
# Links in mails en menu: http met de poort van Caddy. HTTP_PORT en PUBLIC_URL_PORT horen
# gelijk te zijn. Op een server met eigen domein: beide PUBLIC_URL-regels leeg (https).
HTTP_PORT=${poort}
PUBLIC_URL_SCHEME=http
PUBLIC_URL_PORT=${poort}

# Alleen de open bakkerijsoftware, zonder de MadeFlow-beheerapps.
MADEFLOW_PRIVATE_APPS=false

EOF

if [ "$modus" = "demo" ]; then
    cat >> "$doel" <<EOF
# Wegwerp-demo: niet voor echte gegevens. Mail verschijnt in de logs.
DEBUG=1
EOF
else
    cat >> "$doel" <<EOF
# Alle uitgaande mail gaat naar Mailpit: http://localhost:8025
EMAIL_SMTP_HOST=mailpit
EMAIL_SMTP_PORT=1025
EOF
fi

echo "$doel gemaakt met eigen sleutels."
