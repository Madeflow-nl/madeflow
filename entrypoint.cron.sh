#!/bin/sh
set -e

echo "Cron container started at $(date)"

# Export only the environment variables that cron jobs need.
# Cron starts jobs in a bare shell, so Django settings vars must be written
# to a file that the crontab sources. We use an explicit whitelist to avoid
# leaking unrelated secrets.
CRON_ENV=/app/.env.cron
# Met een backup-rol (ADR-0019 Regel 7) dumpt de backup daarmee; het eigenaarswachtwoord komt dan
# niet in .env.cron en niet in de omgeving van cron.
if [ -n "${DATABASE_URL_BACKUP:-}" ]; then
    unset POSTGRES_USER POSTGRES_PASSWORD
fi
: > "$CRON_ENV"

for var in \
    DJANGO_SETTINGS_MODULE \
    SECRET_KEY \
    FIELD_ENCRYPTION_KEY \
    DATABASE_URL \
    ALLOWED_HOSTS \
    REDIS_URL \
    REDIS_PASSWORD \
    DEBUG \
    SENTRY_DSN \
    SENTRY_ENV \
    SENTRY_API_TOKEN \
    SENTRY_ORG \
    SENTRY_PROJECT \
    POSTHOG_PERSONAL_API_KEY \
    POSTHOG_PROJECT_ID \
    POSTHOG_API_HOST \
    RELEASE_ID \
    GIT_SHA \
    GIT_DESCRIBE \
    SITE_URL \
    CSRF_TRUSTED_ORIGINS \
    SECURE_COOKIES \
    DEFAULT_FROM_EMAIL \
    BAKERY_NOTIFICATION_EMAIL \
    MAILGUN_API_KEY \
    MAILGUN_SENDER_DOMAIN \
    MAILGUN_API_URL \
    MAILGUN_WEBHOOK_SIGNING_KEY \
    EMAIL_PROVIDER \
    EMAIL_SMTP_HOST \
    EMAIL_SMTP_PORT \
    MADEFLOW_DOMAIN \
    MADEFLOW_PRIVATE_APPS \
    PUBLIC_URL_SCHEME \
    PUBLIC_URL_PORT \
    POSTMARK_SERVER_TOKEN \
    POSTMARK_API_URL \
    POSTMARK_MESSAGE_STREAM \
    WEBHOOK_HOST \
    MOLLIE_API_KEY \
    MOLLIE_OAUTH_CLIENT_ID \
    MOLLIE_OAUTH_CLIENT_SECRET \
    MOLLIE_OAUTH_REDIRECT_URI \
    MONEYBIRD_CLIENT_ID \
    MONEYBIRD_CLIENT_SECRET \
    MONEYBIRD_REDIRECT_URI \
    EXACT_CLIENT_ID \
    EXACT_CLIENT_SECRET \
    EXACT_REDIRECT_URI \
    GOOGLE_PLACES_API_KEY \
    GOOGLE_BUSINESS_CLIENT_ID \
    GOOGLE_BUSINESS_CLIENT_SECRET \
    GOOGLE_BUSINESS_REDIRECT_URI \
    INDEXNOW_KEY \
    BRANDKIT_ENABLED \
    LANDING_NOTIFY_EMAIL \
    PLATFORM_DIGEST_EMAIL \
    DIGEST_RATINGS_TENANT_SLUG \
    DEMO_TENANT_DOMAINS \
    DEMO_AUTO_LOGIN_USERNAME \
    POSTGRES_PASSWORD \
    DATABASE_URL_BACKUP \
    POSTGRES_USER \
    POSTGRES_DB \
    HETZNER_STORAGE_USER \
    HETZNER_STORAGE_HOST \
    BACKUP_REMOTE_DIR \
    BACKUP_MONITOR_ENABLED \
    CRON_VERTRAGING \
    CRON_MAX_TEGELIJK \
    LYNIS_MONITOR_ENABLED \
    GIFT_REFERRAL_ROUTES_JSON \
    GIFT_SHARE_BLOCK_ROUTES_JSON \
    NEWSLETTER_BROADCAST_ROUTES_JSON \
    MAIL_CONTEXT_EMISSION \
    PATH \
; do
    eval val="\${$var:-}"
    if [ -n "$val" ]; then
        # Enkele quotes, zodat JSON-waarden (spaties, dubbele quotes) heel door
        # `. /app/.env.cron` komen; een enkele quote in de waarde wordt '\''.
        escaped=$(printf '%s' "$val" | sed "s/'/'\\\\''/g")
        printf "%s='%s'\n" "$var" "$escaped" >> "$CRON_ENV"
    fi
done

chmod 600 "$CRON_ENV"

# De eigenaarsrol is alleen voor migraties in web (ADR-0019); cron is PID 1 en zijn omgeving
# is leesbaar voor elke root-job in deze container. Dus weg vóór cron start. De backup-URL staat
# alleen nog in .env.cron (chmod 600).
unset DATABASE_URL_EIGENAAR DATABASE_URL_BACKUP

# Install the crontab. Een eigen installatie zet CRONTAB_FILE=/app/deploy/zelf/crontab
# (docker-compose.yml); zonder waarde de MadeFlow-crontab, zoals altijd.
# Geplande taken via Beat (PLAN_CELERY_BEAT): bij PLANNING_BRON=beat alleen <crontab>.beat, met de
# back-up en wat verder niet via Beat loopt (core/planning.py ALLEEN_CRON). Zo start een taak nooit
# via cron én Beat. Terug naar cron = PLANNING_BRON=cron en de container opnieuw starten.
tabel="${CRONTAB_FILE:-/app/scripts/crontab}"
if [ "${PLANNING_BRON:-cron}" = "beat" ]; then
    tabel="${tabel}.beat"
fi
echo "PLANNING_BRON=${PLANNING_BRON:-cron}, crontab ${tabel}"
crontab "$tabel"

# Start cron in the foreground (becomes PID 1)
echo "Starting cron..."
exec cron -f
