"""
Production-like settings for `manage.py check --deploy`.

Goal: harden without touching local dev DX.
"""

import os

from django.core.exceptions import ImproperlyConfigured

from bakery_backoffice import __version__

from .base import *  # noqa: F403
from .base import (
    LANGUAGE_ASSET_DIR,
    env,  # noqa: F401
)
from .base import SECRET_KEY as BASE_SECRET_KEY
from .csrf import derive_kassa_csrf_origins
from .language_assets import require_language_assets
from .redis_url import redis_url_met_wachtwoord


def _env_preflight_required_vars() -> None:
    # Keep this stupid-simple: env is the contract.
    required = [
        "SECRET_KEY",
        "ALLOWED_HOSTS",
        "DATABASE_URL",
        "FIELD_ENCRYPTION_KEY",
    ]
    missing = [k for k in required if not os.environ.get(k)]
    if missing:
        raise ImproperlyConfigured("Missing required env var(s): " + ", ".join(missing))

    # Met de app-rol (ADR-0019 Regel 7) wissen de entrypoints het eigenaarswachtwoord uit de
    # app-processen; dan is er hier niets te keuren. Staat het er wel, dan moet het sterk zijn.
    # docker-compose.prod.yml zet het daar bewust leeg.
    db_password = os.environ.get("POSTGRES_PASSWORD", "")
    if not db_password:
        return
    if db_password in ("change-me", "password", "postgres"):
        raise ImproperlyConfigured("POSTGRES_PASSWORD is insecure — set a strong password in .env")


_env_preflight_required_vars()
require_language_assets(LANGUAGE_ASSET_DIR)


_DEFAULT_SECRET_KEY = "django-insecure-change-me-in-production"
if BASE_SECRET_KEY == _DEFAULT_SECRET_KEY:
    raise ImproperlyConfigured(
        "SECRET_KEY is using the placeholder default. Set SECRET_KEY via environment in deploy/prod."
    )


# Turnstile fail-closed zichtbaarheid: in productie mag de bot-bescherming niet
# STIL uitstaan. We weigeren niet te booten (de uitrol deployt eerst met lege keys
# om de widget te verifieren), maar schreeuwen het wel naar de logs zodat "stil uit"
# nooit onopgemerkt blijft. Beide keys samen = aan; precies een = misconfiguratie.
from .base import TURNSTILE_SECRET_KEY as _TS_SECRET  # noqa: E402
from .base import TURNSTILE_SITE_KEY as _TS_SITE  # noqa: E402

if not (_TS_SECRET and _TS_SITE):
    import sys

    if _TS_SECRET or _TS_SITE:
        print(
            "STARTUP WARNING: Turnstile half geconfigureerd (site- of secret-key ontbreekt) "
            "- bot-bescherming staat UIT op de publieke formulieren.",
            file=sys.stderr,
        )
    else:
        print(
            "STARTUP WARNING: Turnstile niet geconfigureerd (geen keys) - publieke "
            "formulieren draaien zonder bot-bescherming.",
            file=sys.stderr,
        )

# --- Core deploy stance ---
DEBUG = False
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        # Injecteert request_id + tenant (uit ContextVars) in elke logregel,
        # zodat een incident per tenant te filteren en een keten terug te volgen
        # is. Zie core/request_id.py.
        "request_context": {
            "()": "core.request_id.RequestIdFilter",
        },
        # Token-URL's (login/afmelden/cadeau) nooit in stdout-logs. Zie core/log_redaction.py.
        "token_redaction": {
            "()": "core.log_redaction.TokenRedactionFilter",
        },
    },
    "formatters": {
        "json": {
            "()": "pythonjsonlogger.jsonlogger.JsonFormatter",
            "format": "%(asctime)s %(name)s %(levelname)s %(request_id)s %(tenant)s %(message)s",
        },
        "simple": {
            "format": "%(levelname)s %(message)s",
        },
        "access": {
            "format": "%(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json",
            "filters": ["request_context", "token_redaction"],
        },
        # Gunicorn-accesslog (--access-logfile -): zelfde regelvorm op stdout, maar
        # met tokenredactie. Django's dictConfig vervangt gunicorns eigen handler.
        "gunicorn_access": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "formatter": "access",
            "filters": ["token_redaction"],
        },
        "mail_admins": {
            "level": "ERROR",
            "class": "django.utils.log.AdminEmailHandler",
        },
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": "INFO",
        },
        "django.request": {
            "handlers": ["console", "mail_admins"],
            "level": "ERROR",
            "propagate": False,
        },
        "orders": {
            "handlers": ["console"],
            "level": "INFO",
        },
        "gunicorn.access": {
            "handlers": ["gunicorn_access"],
            "level": "INFO",
            "propagate": False,
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
}

# --- Release / environment metadata ---
# Used for logging/healthz and to tag Sentry events (optional).
RELEASE_ID = os.environ.get("RELEASE_ID", "") or __version__
SENTRY_ENV = os.environ.get("SENTRY_ENV", "prod")

# --- Sentry (optional) / PII guard ---
# If SENTRY_DSN is set, require sentry-sdk and ensure no default PII is sent.
SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
if SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration

        from core.sentry_filter import before_send
    except ImportError as exc:
        raise ImproperlyConfigured("SENTRY_DSN is set but sentry-sdk is not installed.") from exc

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=[DjangoIntegration()],
        environment=SENTRY_ENV,
        release=RELEASE_ID or None,
        send_default_pii=False,
        # Geen lokale variabelen in stackframes: daar staan namen, e-mails en
        # adressen van klanten (BakteamROOD okt 2026, B4). De fout en de regel blijven.
        include_local_variables=False,
        before_send=before_send,  # type: ignore[arg-type]
    )

# --- Sentry API (platform admin dashboard) ---
SENTRY_API_TOKEN = os.environ.get("SENTRY_API_TOKEN", "")
SENTRY_ORG = os.environ.get("SENTRY_ORG", "")
SENTRY_PROJECT = os.environ.get("SENTRY_PROJECT", "")

# --- PostHog (webshop autocapture, optional) ---
# Publieke project-/ingest-key (komt in client-JS). Leeg = uit (fail-closed).
# EU Cloud; host vast op eu.i.posthog.com (data-residency). De browserkant leest
# dit via core.context_processors.observability; demo-tenants laden niets.
POSTHOG_KEY = os.environ.get("POSTHOG_KEY", "")
POSTHOG_HOST = os.environ.get("POSTHOG_HOST", "https://eu.i.posthog.com")

# --- PostHog read-API (dode-man-check, optional) ---
# Personal API key (phx_, read-scope) + project-id om via het query-endpoint het
# laatste-event-tijdstip op te vragen. Los van de publieke ingest-key hierboven, en
# een echt geheim. Leeg = dode-man-check staat "uit" (neutrale digest-regel, geen
# alarm). De read-API draait op eu.posthog.com, NIET op de ingest-host.
POSTHOG_PERSONAL_API_KEY = os.environ.get("POSTHOG_PERSONAL_API_KEY", "")
POSTHOG_PROJECT_ID = os.environ.get("POSTHOG_PROJECT_ID", "")
POSTHOG_API_HOST = os.environ.get("POSTHOG_API_HOST", "https://eu.posthog.com")

# --- Host / origin sanity ---
# De operator-geconfigureerde hosts (env) + de staging-wildcard *.<MADEFLOW_DOMAIN>.
# Dit blijft de STATISCHE allowlist: de CSRF-trust-middleware en de kassa-CSRF-
# afleiding leunen hierop. Zelf-service custom domeinen staan hier NIET in (die
# komen DB-gedreven uit host_trust.verified_tenant_hosts).
STATIC_ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
if f".{MADEFLOW_DOMAIN}" not in STATIC_ALLOWED_HOSTS:  # noqa: F405
    STATIC_ALLOWED_HOSTS.append(f".{MADEFLOW_DOMAIN}")  # noqa: F405

# In productie moet de operator de eigen host(s) zetten (bron voor STATIC_ALLOWED_HOSTS
# + de kassa-CSRF-afleiding). Zonder env = misconfig.
if not DEBUG and not env.list("ALLOWED_HOSTS", default=[]):
    raise ImproperlyConfigured(
        "ALLOWED_HOSTS must be set in production. "
        "Set ALLOWED_HOSTS environment variable with your domain(s)."
    )

# Eigen deurbeleid (PLAN_ONBOARDING_ZELF_ONLINE, route a): Django's statische
# host-slot kan geen DB-gedreven, per-tenant geverifieerde custom domeinen kennen
# zonder restart. Daarom laten we Django ALLE hosts door en verschuift het
# deurbeleid naar de middleware-laag:
#   - TenantRoutingMiddleware weigert een onbekende host al met 404
#     (core/middleware.py:82) -> fail-closed host-toelating;
#   - VerifiedHostCsrfMiddleware vertrouwt CSRF alleen voor domain_verified-hosts
#     (+ de STATIC_ALLOWED_HOSTS hierboven).
# De vroegere "*"-verbod-guard is hier bewust versoepeld; de bescherming zit nu in
# de middleware, niet in Django's ALLOWED_HOSTS-check.
ALLOWED_HOSTS = ["*"]

# --- Cloudflare Tunnel ---
CF_API_TOKEN = env("CF_API_TOKEN", default="")
CF_ACCOUNT_ID = env("CF_ACCOUNT_ID", default="")
CF_TUNNEL_ID = env("CF_TUNNEL_ID", default="")
# Lokaal adres van déze installatie achter de tunnel: nieuwe tenantroutes wijzen hierheen.
# Standaard 8080; een tweede installatie op dezelfde machine zet een eigen poort.
CF_TUNNEL_SERVICE = env("CF_TUNNEL_SERVICE", default="http://localhost:8080")

# Geen https://*.<MADEFLOW_DOMAIN> in CSRF_TRUSTED_ORIGINS: alle tenants zijn
# zusterdomeinen, dus die wildcard liet de webshop van bakkerij A POSTen naar de
# backoffice van bakkerij B (ISO-6). Same-origin POSTs op *.<MADEFLOW_DOMAIN> slagen
# al via VerifiedHostCsrfMiddleware + STATIC_ALLOWED_HOSTS; geen flow POST naar een
# andere host (OAuth-afronding en demo-overstap zijn GET-redirects).

# Kassa-subdomeinen (POS) draaien op een eigen host met host-only sessie.
# Custom-domein-kassa's (kassa.<domein>) krijgen een exacte trusted origin, afgeleid
# uit STATIC_ALLOWED_HOSTS (de env-hosts; ALLOWED_HOSTS is nu bewust ["*"]). Voorkomt
# een CSRF-403 op de kassa-login terwijl de backoffice op hetzelfde domein wel werkt.
CSRF_TRUSTED_ORIGINS += derive_kassa_csrf_origins(  # noqa: F405
    STATIC_ALLOWED_HOSTS,
    CSRF_TRUSTED_ORIGINS,  # noqa: F405
)

# --- Beheer alleen via het tailnet (docs/features/beheer-via-tailnet.md) ---
# In productie altijd aan; zonder BEHEER_INGANG_TOKEN is /admin/ dan via HTTP dicht (fail-closed).
BEHEER_ALLEEN_VIA_INGANG = env.bool("BEHEER_ALLEEN_VIA_INGANG", default=True)  # noqa: F405
# De beheeringang zet Host op een backoffice-host van deze installatie (tenant-context, dus
# ook de TOTP-gate), maar de browser staat op de tailnet-naam. Die origin is dus cross-origin
# en moet expliciet vertrouwd worden, anders weigert CSRF elke POST in de admin.
BEHEER_INGANG_ORIGIN = env("BEHEER_INGANG_ORIGIN", default="")  # noqa: F405
if BEHEER_INGANG_ORIGIN and BEHEER_INGANG_ORIGIN not in CSRF_TRUSTED_ORIGINS:  # noqa: F405
    CSRF_TRUSTED_ORIGINS.append(BEHEER_INGANG_ORIGIN)  # noqa: F405

# --- Database (required in deploy/prod) ---
DATABASES = with_token_alias(  # noqa: F405
    {
        "default": env.db("DATABASE_URL"),
    }
)

# --- Proxy SSL header ---
# Tell Django it's behind a TLS-terminating proxy (Caddy).
# Always enabled in production; does not cause redirects on its own.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- HTTPS/cookie toggle ---
# Default is True for production. Set SECURE_COOKIES=0 only for internal HTTP without TLS.
SECURE_COOKIES = env.bool("SECURE_COOKIES", default=True)

# --- HTTPS everywhere ---
SECURE_SSL_REDIRECT = SECURE_COOKIES
SESSION_COOKIE_SECURE = SECURE_COOKIES
CSRF_COOKIE_SECURE = SECURE_COOKIES


# --- HSTS (required to silence W004) ---
# HSTS: zet dit bewust “veilig” neer.
# - Een jaar (hardening na de koude audit, 12 dec 2026): alle hosts lopen al maanden via HTTPS achter
#   de Cloudflare-tunnel. Een eigen installatie die nog proeft zet SECURE_HSTS_SECONDS lager.
#   Django stuurt HSTS alleen op HTTPS-verzoeken, dus een installatie op HTTP merkt er niets van.
# - Subdomains + preload zijn bewust UIT totdat je zeker weet dat álle subdomeinen altijd HTTPS zijn.
#   (Preload is pas echt “sticky” als je je domein aanmeldt voor de preload-lijst.)
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=365 * 24 * 3600)
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False


# --- Security headers ---
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"

# --- CSP middleware (alleen in deploy, na SecurityMiddleware) ---
MIDDLEWARE.insert(1, "core.middleware.CSPMiddleware")  # noqa: F405

# --- Sentry browser-SDK ingest-host (connect-src) ---
# De browser-SDK POST't events naar de DSN-host (DE-regio, vorm
# https://oXXXX.ingest.de.sentry.io). Leid die host af uit SENTRY_DSN zodat de
# CSP precies matcht. Fail-closed: geen DSN -> geen extra host. Geen nieuwe
# script-src-host: de bundle wordt lokaal ('self') geserveerd.
_SENTRY_CONNECT_SRC = ""
if SENTRY_DSN:
    from urllib.parse import urlparse

    _sentry_host = urlparse(SENTRY_DSN).hostname or ""
    if _sentry_host:
        _SENTRY_CONNECT_SRC = " https://" + _sentry_host

# --- PostHog hosts (connect-src) ---
# De vendored bundle wordt lokaal ('self') geserveerd, dus geen nieuwe
# script-src-host. De browser heeft TWEE PostHog-hosts in connect-src nodig:
# de ingest-host (events) EN de asset-host (project-config: /array/<key>/config).
# PostHog's eigen snippet leidt de asset-host af door .i.posthog.com -> -assets.i.posthog.com.
# Fail-closed: geen key -> geen extra host.
_POSTHOG_CONNECT_SRC = ""
if POSTHOG_KEY:
    from urllib.parse import urlparse

    _posthog_host = urlparse(POSTHOG_HOST).hostname or ""
    if _posthog_host:
        _POSTHOG_CONNECT_SRC = " https://" + _posthog_host
        _posthog_assets = _posthog_host.replace(".i.posthog.com", "-assets.i.posthog.com")
        if _posthog_assets != _posthog_host:
            _POSTHOG_CONNECT_SRC += " https://" + _posthog_assets

# --- Content Security Policy ---
# Minimale CSP die inline scripts nog toestaat (nodig voor Alpine/HTMX).
# Alpine.js v3 vereist 'unsafe-eval' (new Function). Fase 2: Alpine CSP build + nonces.
# Toegepast via core.middleware.CSPMiddleware (geen externe dependency).
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://challenges.cloudflare.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data: https:; "
    # Uitlegfilms in het ?-paneel komen van madeflow.nl, ook op customers (docs/features/hulppagina.md).
    "media-src 'self' https://madeflow.nl; "
    "connect-src 'self' https://challenges.cloudflare.com"
    + _SENTRY_CONNECT_SRC
    + _POSTHOG_CONNECT_SRC
    + "; "
    # Sentry Session Replay + PostHog spawnen een blob:-Web-Worker; zonder worker-src
    # valt dat terug op default-src 'self' en wordt de blob geweigerd.
    "worker-src 'self' blob:; "
    "frame-src https://challenges.cloudflare.com https://js.mollie.com; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "report-uri /csp-report/"
)
# Django deploy-checks:
# We laten HSTS includeSubDomains/preload bewust UIT in Minimum Viable Hardening.
# Dit zijn “policy” keuzes die je pas aanzet als je subdomeinen/HTTPS-landschap 100% klopt.
SILENCED_SYSTEM_CHECKS = list(
    dict.fromkeys(
        [
            *globals().get("SILENCED_SYSTEM_CHECKS", []),
            "security.W005",  # SECURE_HSTS_INCLUDE_SUBDOMAINS not True
            "security.W021",  # SECURE_HSTS_PRELOAD not True
        ]
    )
)

# --- Cache (Redis in production) ---
# Redis met wachtwoord (hardening punt 9, 12 dec 2026): staat REDIS_PASSWORD in de env en draagt
# REDIS_URL zelf geen inlog, dan zet de app het wachtwoord erin. Leeg = zonder, zoals voorheen.
REDIS_URL = redis_url_met_wachtwoord(
    env("REDIS_URL", default="redis://redis:6379/0"), env("REDIS_PASSWORD", default="")
)
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
    }
}

# --- Celery (broker, fail-fast time-limits, fair prefork) ---
# Skeleton voor email-queue (PLAN_EMAIL_QUEUE). Geen workers actief tot COMMIT_2.
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = None
CELERY_TASK_SERIALIZER = "json"
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_TIME_LIMIT = 60
CELERY_TASK_SOFT_TIME_LIMIT = 45
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Een taak die (acks_late) niet bevestigd is, levert Redis na deze tijd opnieuw af. Moet ruim
# boven de langste planningstaak liggen (limiet 1800 + 60 s, tests/test_planning.py), anders
# start een lopende taak een tweede keer. Expliciet de Redis-default, zodat hij niet stil wijzigt.
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 3600}
# Celery vervangt anders de root-handler door zijn eigen tekstregel: dan toont de workerlog van een
# planningstaak alleen "planning_klaar", zonder taak, duur of request_id (stap 9 op test). Zo geldt
# LOGGING hierboven (JSON) ook in de workers; lees.sh telt "levelname": "ERROR" net zo.
CELERY_WORKER_HIJACK_ROOT_LOGGER = False

# Email-queue rate-limits (PLAN_EMAIL_QUEUE COMMIT_4). Token-bucket per scope.
# Capacity (burst) is automatisch rate * 2. Conservatief: Mailgun Foundation's
# recipient-burst-limit ligt lager dan eerder aangenomen (incident 2026-05-23,
# 420 "recipient limit exceeded" bij batch ready-for-pickup). Resterende hits
# vangt de retry-after-honorering op (zie notifications/email_queue/tasks.py).
EMAIL_RATE_LIMIT_GLOBAL_PER_SEC = env.float("EMAIL_RATE_LIMIT_GLOBAL_PER_SEC", default=1.5)
EMAIL_RATE_LIMIT_PER_TENANT_PER_SEC = env.float("EMAIL_RATE_LIMIT_PER_TENANT_PER_SEC", default=0.5)

# Dead-letter drempel-alarm (mail-queue nooit-kwijt COMMIT_6). Boven dit aantal open
# (onopgeloste) niet-verzonden mails per tenant gaat een DIRECTE operator-melding uit
# (gethrottled 1/uur per tenant); eronder blijft het stil (in-app Alert + digest, 3a).
# Conservatief: een echte storing, geen losse hik. Code valt terug op 10 zonder setting.
MAIL_DEAD_LETTER_ALERT_THRESHOLD = env.int("MAIL_DEAD_LETTER_ALERT_THRESHOLD", default=10)

# --- Static files: cache-busting via hashed filenames ---
# ManifestStaticFilesStorage appends a content hash to each filename
# (e.g. style.css → style.a3f8b2c1.css). New deploy = new hash = no stale cache.
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage",
    },
}
