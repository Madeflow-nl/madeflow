"""
Django settings for bakery_backoffice project.

Uses environment variables for sensitive and environment-specific settings.
"""

import django_stubs_ext

django_stubs_ext.monkeypatch()

import datetime
import os
import re
from pathlib import Path
from typing import Any

import environ
from django.core.exceptions import ImproperlyConfigured

from core.language_assets import GENERATED_LANGUAGE_ASSET_DIR

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parents[2]

# Initialize environ
env = environ.Env(
    DEBUG=(bool, False),  # Default to False for security
    # SECRET_KEY has no default - must be set in .env
)

# Read .env file if it exists
environ.Env.read_env(os.path.join(BASE_DIR, ".env"))

# ============================================================
# Core Django
# ============================================================

# SECURITY WARNING: keep the secret key used in production secret!
try:
    SECRET_KEY = env("SECRET_KEY")
    if not SECRET_KEY:
        raise ValueError("SECRET_KEY is empty")
except (KeyError, ValueError) as e:
    raise ImproperlyConfigured(f"SECRET_KEY must be set in .env file. Error: {e}") from e

# Oude ondertekeningssleutel(s) na het vervangen van SECRET_KEY, alleen voor langlevende
# afmeld- en cadeaulinks (core/services/legacy_signing.py). Komma-gescheiden; leeg = uit.
LEGACY_SIGNING_KEYS: list[str] = env.list("LEGACY_SIGNING_KEYS", default=[])

# Fernet key for encrypting sensitive model fields (e.g. mollie_api_key).
# In production this MUST be set via env var. For local dev a deterministic
# fallback is derived from SECRET_KEY so devs don't need an extra env var.
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY", default="")
if not FIELD_ENCRYPTION_KEY:
    import base64
    import hashlib

    FIELD_ENCRYPTION_KEY = base64.urlsafe_b64encode(
        hashlib.sha256(SECRET_KEY.encode()).digest()
    ).decode()

# django-otp: eigen migraties (kopie + brede, versleutelde `key`), zie accounts/otp_sleutel.py.
MIGRATION_MODULES = {"otp_totp": "accounts.otp_totp_migraties"}

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = env("DEBUG")

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["*"] if DEBUG else ["localhost", "127.0.0.1"])
# CSRF trusted origins — in production, set via env to include all tenant domains:
# e.g. CSRF_TRUSTED_ORIGINS=https://korenschoof.example,https://backoffice.korenschoof.example
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# ============================================================
# Application Definition
# ============================================================

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    # Third-party apps
    "rest_framework",
    "anymail",
    "django_countries",
    "django_otp",  # TOTP-2FA fundering (P1); enforcement/middleware komt later (COMMIT_08)
    "django_otp.plugins.otp_totp",  # levert het TOTPDevice-model + migratie
    # Local apps
    "core",
    "customers",
    "gifts",
    "promotions",
    "vouchers",
    "products",
    "orders",
    "production",
    "site_settings",
    "branding",
    "announcements",
    "api",
    "payments",
    "notifications",
    "shop",
    "recipes",
    "sourcing",
    "accounts",
    "alerts",
    "axes",
    "pages",
    "website_agenda",
    "recurring_orders",
    "kassa",
    "integrations",
    "forecasting",
]

# Private MadeFlow-apps (verkoopsite, inrichtingswizard, beheerconsole, postvak, LinkedIn,
# demo-rondleiding).
# Ze horen niet bij de open bakkerijsoftware (D5b) en worden alleen geladen als ze in
# deze checkout staan. MADEFLOW_PRIVATE_APPS=false draait de kern zonder, ook als ze er
# wel staan: zo is de open versie lokaal te testen.
PRIVATE_APPS: list[str] = [
    app
    for app in ("landing", "onboarding", "platform_admin", "platform_mail", "linkedin", "demo_tour")
    if env.bool("MADEFLOW_PRIVATE_APPS", default=True) and (BASE_DIR / app / "apps.py").is_file()
]
INSTALLED_APPS += PRIVATE_APPS

# Eén bakkerij per installatie (docs/features/zelf-installeren.md). De open versie heeft
# geen beheerconsole en staat dus standaard op één bakkerij: `create_tenant` weigert een
# tweede. Het platform met beheerconsole houdt er meerdere. De scheiding per bakkerij in
# de code blijft in beide gevallen gelden.
MEERDERE_BAKKERIJEN = env.bool("MEERDERE_BAKKERIJEN", default="platform_admin" in PRIVATE_APPS)

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Vóór sessie en tenant-routing: /admin/ en /platform/ bestaan niet buiten de tailnet-ingang.
    "core.middleware_beheer.BeheerIngangMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "core.middleware.TenantRoutingMiddleware",  # Host-based URL routing
    "core.request_id.RequestIdMiddleware",  # uuid + tenant als rode draad (na tenant-routing)
    "core.middleware_language.GuestLanguageMiddleware",
    "shop.middleware_winkel_dicht.WinkelDichtMiddleware",  # winkel nog dicht (na tenant-routing)
    "django.middleware.common.CommonMiddleware",
    # Eigen deurbeleid: CSRF-trust alleen voor geverifieerde klant-domeinen
    # (vervangt django.middleware.csrf.CsrfViewMiddleware). Zie core/middleware_csrf.py.
    "core.middleware_csrf.VerifiedHostCsrfMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "accounts.middleware_security.SessionSecurityMiddleware",
    # Kassasessie loopt mee met het gebruik (na de sessiecontrole hierboven).
    "kassa.middleware_sessie.KassaSessieMiddleware",
    "core.middleware_language.ProfileLanguageMiddleware",
    "django_otp.middleware.OTPMiddleware",  # zet request.user.is_verified (TOTP)
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "accounts.middleware_totp.TotpEnforcementMiddleware",  # 2FA-gate (na OTP + tenant)
    "core.middleware.DemoReadOnlyMiddleware",  # Demo tenant read-only
    "core.middleware.WriteLockMiddleware",  # Write lock enforcement
    "accounts.middleware.ShopAccountMiddleware",  # Bewaakt is_active op webshop-routes
    # Leegtrekken van klantgegevens: boven de drempel noodknop (iedereen uit). Zie
    # docs/features/beveiligingsmeldingen.md.
    "accounts.middleware_bulk_lezen.BulkLezenMiddleware",
]
# Onboarding-wizard (private app) vlak voor de 2FA-gate, alleen als die app geladen is; de
# open versie heeft hem niet en zou anders bij het opstarten op de import stuklopen.
if "onboarding" in PRIVATE_APPS:
    MIDDLEWARE.insert(
        MIDDLEWARE.index("accounts.middleware_totp.TotpEnforcementMiddleware"),
        "onboarding.middleware.OnboardingMiddleware",  # Onboarding wizard redirect
    )

# ============================================================
# Django REST Framework
# ============================================================
# LET OP: GEEN DEFAULT_PERMISSION_CLASSES hier zetten - breekt publieke shop API's.
# Elke DRF view moet een expliciete permission_classes hebben.
# Zie CLAUDE.md Security conventies voor de regel.
#
# DEFAULT_AUTHENTICATION_CLASSES staat WEL expliciet op alleen sessie-auth.
# DRF's eigen default is [SessionAuthentication, BasicAuthentication]; Basic-Auth
# roept authenticate() rechtstreeks aan zonder sessie, waardoor axes (telt wel,
# blokkeert niet zonder AxesBackend) en de TOTP-2FA-middleware (ziet een
# AnonymousUser bij een request zonder sessie en laat door) allebei omzeild
# worden. Zie docs/audit/REDTEAM_2026-08-19.md R6.
REST_FRAMEWORK: dict[str, object] = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
}

ROOT_URLCONF = "bakery_backoffice.urls"

# ============================================================
# Templates
# ============================================================

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.template.context_processors.media",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.feature_flags",
                "core.context_processors.turnstile",
                "core.context_processors.brandkit",
                "core.context_processors.maintenance_state",
                "core.context_processors.sidebar_counts",
                "alerts.context_processors.alert_count",
                "core.context_processors.demo_tenant",
                "core.context_processors.staff_context",
                "core.context_processors.totp_renewal_nudge",
                "core.context_processors.observability",
                "core.context_processors.seo_indexing",
                "pages.context_processors.page_navigation",
                "accounts.context_processors.customer_account",
                "shop.context_processors.maatwerk",
            ],
        },
    },
]
if "demo_tour" in PRIVATE_APPS:
    TEMPLATES[0]["OPTIONS"]["context_processors"].append(  # type: ignore[index]
        "demo_tour.context_processors.demo_tour"
    )
if "platform_admin" in PRIVATE_APPS:
    TEMPLATES[0]["OPTIONS"]["context_processors"].append(  # type: ignore[index]
        "platform_admin.context_processors.container_status"
    )

WSGI_APPLICATION = "bakery_backoffice.wsgi.application"

# ============================================================
# Database
# ============================================================

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}


def with_token_alias(databases: dict[str, Any]) -> dict[str, Any]:
    """Voeg ``tokens`` toe: een tweede verbinding naar dezelfde database.

    Het verversen van een Exact-token commit daarover los van een lopende transactie
    (orders/services/exact_token_chain.py, TOKEN_DB).
    """
    databases["tokens"] = {**databases["default"]}
    return databases


DATABASES = with_token_alias(DATABASES)

# ============================================================
# Authentication & Security
# ============================================================

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        # Custom subclass met NL-melding: Django 5.2's gebundelde nl-vertaling
        # mist de %d-variant van de min-length-msgid, waardoor de standaard
        # validator in het Engels bleef. Validatie-gedrag is ongewijzigd.
        "NAME": "accounts.password_validators.DutchMinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
    {
        # HIBP gelekt-wachtwoord-check (k-anonymity, fail-open, forward-only).
        # Schakelbaar via PWNED_PASSWORD_CHECK_ENABLED; in tests uit.
        "NAME": "accounts.password_validators.PwnedPasswordValidator",
    },
]

# ============================================================
# Internationalization & Timezone
# ============================================================

LANGUAGE_CODE = "nl-nl"
TIME_ZONE = "Europe/Amsterdam"
USE_TZ = True

USE_I18N = True

# Catalogi installeren is geen tenantvrijgave; zie core.language_policy.
LANGUAGES = [
    ("nl", "Nederlands"),
    ("en", "English"),
    ("de", "Deutsch"),
    ("fr", "Français"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
LANGUAGE_COOKIE_NAME = "mf_language"

# ============================================================
# Static & Media Files
# ============================================================

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
# Maatwerk per klant (docs/features/website-stekkerdoos.md): een privé-map buiten de openbare
# code, met templates/maatwerk/<slug>/ en static/maatwerk/<slug>/. Ontbreekt hij, dan geen maatwerk.
MAATWERK_DIR = Path(env("MADEFLOW_MAATWERK_DIR", default=str(BASE_DIR / "maatwerk")))
if (MAATWERK_DIR / "templates").is_dir():
    TEMPLATES[0]["DIRS"].append(MAATWERK_DIR / "templates")  # type: ignore[attr-defined]
if (MAATWERK_DIR / "static").is_dir():
    STATICFILES_DIRS.append(MAATWERK_DIR / "static")
LANGUAGE_ASSET_DIR = Path(
    env("MADEFLOW_LANGUAGE_ASSET_DIR", default=str(GENERATED_LANGUAGE_ASSET_DIR))
)
if LANGUAGE_ASSET_DIR.is_dir():
    STATICFILES_DIRS.append(LANGUAGE_ASSET_DIR)
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ============================================================
# Feature Flags
# ============================================================

# BRANDKIT_ENABLED: Enable BrandKit (logo, colors, fonts) customization.
# When enabled, branding settings are exposed in admin and applied to templates.
BRANDKIT_ENABLED = env.bool("BRANDKIT_ENABLED", default=True)

# INVOICE_SELECTION_LEGACY: tijdelijke kill-switch voor de factuur-cron. True = val
# terug op de pre-fix selectie (pickup_date__gte=period_start, bezorg- en oude orders
# vallen weer buiten). Default False = de single-source billable()-selectie.
# Verwijderen (samen met de legacy-helper) na een bewezen prod-run.
INVOICE_SELECTION_LEGACY = env.bool("INVOICE_SELECTION_LEGACY", default=False)

# MAIL_CONTEXT_EMISSION: queue-producenten sturen de communicatiecontext (taal van de
# mail, COMMIT_69) mee. Pas aanzetten nadat alle mailworkers COMMIT_68 draaien; uit =
# alleen NL-payloads, een niet-NL-context wordt dan vóór enqueue geweigerd.
MAIL_CONTEXT_EMISSION = env.bool("MAIL_CONTEXT_EMISSION", default=False)

# PWNED_PASSWORD_CHECK_ENABLED: toetst nieuwe wachtwoorden tegen de Have I Been
# Pwned-lekkenlijst (PwnedPasswordValidator). In tests uit (settings/test.py) zodat
# de suite geen externe HIBP-calls doet.
PWNED_PASSWORD_CHECK_ENABLED = env.bool("PWNED_PASSWORD_CHECK_ENABLED", default=True)

# Test-vervoerder (NepAdapter, docs/features/verzendkoppeling.md): alleen dev, test en
# de feature-server (via env). In productie uit: een nep-label is een pakket dat nergens heen gaat.
VERVOERDER_NEP_TOEGESTAAN = env.bool("VERVOERDER_NEP_TOEGESTAAN", default=False)
# MyParcel in de koppelkaart: uit tot de echte test met een MyParcel-account is gedaan.
VERVOERDER_MYPARCEL_ZICHTBAAR = env.bool("VERVOERDER_MYPARCEL_ZICHTBAAR", default=False)

# TOTP_ENFORCEMENT_ENABLED: dwingt 2FA af voor in-scope backoffice-staff
# (TotpEnforcementMiddleware). Ops-killswitch voor gefaseerde uitrol; in tests uit
# (settings/test.py) zodat bestaande backoffice-tests niet door de gate worden geredirect.
TOTP_ENFORCEMENT_ENABLED = env.bool("TOTP_ENFORCEMENT_ENABLED", default=True)
# Agent-ingang (ADR-0018): platform-noodschakelaar, standaard uit. Daarnaast per tenant
# Tenant.agent_api_actief. Een van beide uit = 404 op alle agent-routes.
AGENT_API_ENABLED = env.bool("AGENT_API_ENABLED", default=False)
# Wie 2FA moet hebben leeft sinds de rollen-2FA-feature niet meer in een slug-lijst
# maar per tenant in de hoofdschakelaar ``Tenant.totp_active`` + per-rol
# ``TenantStaffTotpPolicy`` (zie accounts/services/totp_scope.py). Eén bron.

# ============================================================
# Email (Anymail / dual-provider: Mailgun + Postmark)
# ============================================================
#
# EMAIL_PROVIDER kiest de globale default-backend. Per-tenant override leeft in de
# verzendlaag (C5: tenant.email_provider). Velden additief; de Mailgun-config blijft
# staan voor omgevingen die er nog op draaien.
#
# Default = postmark sinds de cutover. Stond op "mailgun", en dat kostte ons de
# feature-omgeving: die zette EMAIL_PROVIDER niet expliciet, viel dus terug op
# Mailgun, en kreeg op elke mail een 401 omdat die key na de migratie is
# ingetrokken. De dead-letters stapelden zich in stilte op tot 65 stuks. Een
# default die de vorige provider aanwijst faalt niet luid maar sluipend, dus wijst
# hij nu naar de provider die we echt gebruiken. Fail-closed blijft: een omgeving
# zonder Postmark-token valt terug op de console-backend, niet op Mailgun.

from .mail_config import DEFAULT_EMAIL_PROVIDER  # noqa: E402

EMAIL_PROVIDER = env("EMAIL_PROVIDER", default=DEFAULT_EMAIL_PROVIDER)

# Mailgun (legacy; alleen actief als een omgeving of tenant er expliciet op staat)
MAILGUN_API_KEY = env("MAILGUN_API_KEY", default="")
MAILGUN_SENDER_DOMAIN = env("MAILGUN_SENDER_DOMAIN", default="")
MAILGUN_API_URL = env("MAILGUN_API_URL", default="")

# Winkelpagina's via de website van de bakkerij (docs/features/winkelpaginas.md, "Proxy").
# De reverse proxy van het hoofddomein stuurt dit geheim mee in X-Website-Proxy. Leeg =
# fail-closed: elk verzoek op het bestel-domein gaat met een 301 naar het hoofddomein.
WINKEL_PROXY_TOKEN = env("WINKEL_PROXY_TOKEN", default="")
# Beheerpaden (/admin/, /platform/) alleen via de tailnet-ingang (core/middleware_beheer.py,
# docs/features/beheer-via-tailnet.md). Lokaal en in tests uit; deploy.py zet het slot aan.
# De beheeringang (Caddy :81) stuurt het token mee in X-Beheer-Ingang.
BEHEER_ALLEEN_VIA_INGANG = env.bool("BEHEER_ALLEEN_VIA_INGANG", default=False)
BEHEER_INGANG_TOKEN = env("BEHEER_INGANG_TOKEN", default="")
# IndexNow (docs/features/winkelpaginas.md, "IndexNow"): sleutel die de winkelpagina's op
# /winkel/indexnow.txt tonen. Leeg = geen meldingen.
INDEXNOW_KEY = env("INDEXNOW_KEY", default="")
MAILGUN_WEBHOOK_SIGNING_KEY = env("MAILGUN_WEBHOOK_SIGNING_KEY", default="")

# Postmark (nieuwe provider; token via SOPS, niet platte .env)
POSTMARK_SERVER_TOKEN = env("POSTMARK_SERVER_TOKEN", default="")
POSTMARK_API_URL = env("POSTMARK_API_URL", default="")

# Basic-Auth-secret voor de provider-agnostische Anymail tracking-webhook (alle ESP's).
# LET OP: Anymail zélf is fail-OPEN bij een lege secret (alleen een warning, geen 401);
# de fail-closed weigering wordt afgedwongen in onze eigen tracking-view (C7), niet hier.
ANYMAIL_WEBHOOK_SECRET = env("ANYMAIL_WEBHOOK_SECRET", default="")

# Cloudflare Turnstile (bot-bescherming op publieke POST-formulieren: webshop-
# order, ophaalpunt-checkout, shop-login). BEIDE leeg = uit: verify_turnstile slaat
# dan over en de widget rendert niet. Zet beide keys via SOPS om de bescherming aan
# te zetten; deploy.py waarschuwt luid als er in productie maar een (of geen) staat.
TURNSTILE_SITE_KEY = env("TURNSTILE_SITE_KEY", default="")
TURNSTILE_SECRET_KEY = env("TURNSTILE_SECRET_KEY", default="")

# Provider-selectie via de pure helper (testbaar, dual-provider-bewust): ANYMAIL
# draagt de credentials van ELKE geconfigureerde provider zodat een per-tenant
# override tegen het juiste endpoint authenticeert (incl. EU-Mailgun-URL); de
# default EMAIL_BACKEND volgt EMAIL_PROVIDER + sleutel, anders console (fail-closed).
from .mail_config import resolve_mail_config  # noqa: E402

# Lokale mailopvang voor een eigen installatie (Mailpit in docker-compose.yml, zie
# docs/features/zelf-installeren.md). Alleen gebruikt zonder providersleutel.
EMAIL_SMTP_HOST = env("EMAIL_SMTP_HOST", default="")
if EMAIL_SMTP_HOST:
    EMAIL_HOST = EMAIL_SMTP_HOST
    EMAIL_PORT = env.int("EMAIL_SMTP_PORT", default=1025)

EMAIL_BACKEND, ANYMAIL = resolve_mail_config(
    email_provider=EMAIL_PROVIDER,
    mailgun_api_key=MAILGUN_API_KEY,
    mailgun_sender_domain=MAILGUN_SENDER_DOMAIN,
    mailgun_api_url=MAILGUN_API_URL,
    postmark_server_token=POSTMARK_SERVER_TOKEN,
    postmark_api_url=POSTMARK_API_URL,
    smtp_host=EMAIL_SMTP_HOST,
    postmark_message_stream=env("POSTMARK_MESSAGE_STREAM", default=""),
)

if ANYMAIL_WEBHOOK_SECRET:
    ANYMAIL["WEBHOOK_SECRET"] = ANYMAIL_WEBHOOK_SECRET

# Gedeeld, in Postmark geverifieerd verzenddomein. Nieuwe tenants krijgen dit
# automatisch als sender_domain (alleen wanneer leeg), zodat order-mail direct
# werkt. Fail-closed: leeg = oude gedrag (geen stille verkeerde afzender).
SHARED_SENDER_DOMAIN = env("SHARED_SENDER_DOMAIN", default="")
_default_from_email = (
    f"bestelling@{SHARED_SENDER_DOMAIN}" if SHARED_SENDER_DOMAIN else "bestelling@example.com"
)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default=_default_from_email)

# SnelStart B2B platform-sleutel (Ocp-Apim-Subscription-Key). Komt uit de
# B2B-partneraanvraag en geldt platform-breed; tenants leveren alleen hun eigen
# maatwerksleutel (client_key) via de connect-flow. Leeg tot de aanvraag rond is:
# de connect-view geeft dan een nette "nog niet beschikbaar"-melding.
SNELSTART_PRIMARY_KEY = env("SNELSTART_PRIMARY_KEY", default="")
# Korte naam van de MadeFlow-tegel in SnelStart (activatielink); test: "madeflowtest".
SNELSTART_APP_SHORTNAME = env("SNELSTART_APP_SHORTNAME", default="")
BAKERY_NOTIFICATION_EMAIL = env("BAKERY_NOTIFICATION_EMAIL", default="")

# Ontvanger van platformmail: nachtdigest (mailbezorging over alle LIVE-tenants),
# heartbeat, backup-alarm en restore-drill-reminder. Geen ingebakken default: leeg =
# niets verstuurd. Een installatie zet hem bewust via env/secrets (en cron-whitelist).
PLATFORM_DIGEST_EMAIL = env("PLATFORM_DIGEST_EMAIL", default="")
# De bakkerij waarvan de sterren (productbeoordelingen) in de mail-digest komen.
# Eén bakkerij: de feedbacktekst is klantinhoud. Leeg = geen sterren-blok.
# Tenant-specifieke waarden hieronder komen uit env/secrets; de code bakt geen
# bestaande bakkerij in. Cron ziet alleen de whitelist in entrypoint.cron.sh.
DIGEST_RATINGS_TENANT_SLUG = env("DIGEST_RATINGS_TENANT_SLUG", default="")

# Staat de workshoppagina van een tenant op diens eigen site, dan stuurt GET /workshop/
# daar permanent naartoe (bladwijzers, oude mails, zoekmachines). Leeg = 404.
# Env-vorm: slug=url,slug2=url (een komma kan dus niet in de url).
WORKSHOP_EXTERNE_URL: dict[str, str] = env.dict("WORKSHOP_EXTERNE_URL", default={})
# Slugs waarvan `reset_tenant_recipes` de recepten nooit mag wissen (productietenants).
# Komma-lijst via env/secrets; leeg = alleen de --confirm-naamcheck beschermt.
RECIPE_RESET_PROTECTED_SLUGS: list[str] = env.list("RECIPE_RESET_PROTECTED_SLUGS", default=[])

# ============================================================
# MadeFlow Landing Page
# ============================================================

# Platformdomein: tenants krijgen {slug}.<domein>, {slug}-backoffice.<domein> en
# {slug}-kassa.<domein>. Eigen installatie: zet MADEFLOW_DOMAIN op je eigen domein.
MADEFLOW_DOMAIN = env("MADEFLOW_DOMAIN", default="") or "madeflow.nl"
# Hoe uitgaande links naar de webshop, backoffice en kassa van een bakkerij beginnen
# (mails, menu, betaallinks; core.services.host_urls.host_url). Standaard https zonder poort.
# Alleen een proefinstallatie op de eigen computer zet http en de poort van Caddy (8080).
PUBLIC_URL_SCHEME = env("PUBLIC_URL_SCHEME", default="") or "https"
if PUBLIC_URL_SCHEME not in ("https", "http"):
    raise ImproperlyConfigured("PUBLIC_URL_SCHEME moet https of http zijn.")
PUBLIC_URL_PORT = env("PUBLIC_URL_PORT", default="")
if PUBLIC_URL_PORT and not PUBLIC_URL_PORT.isdigit():
    raise ImproperlyConfigured("PUBLIC_URL_PORT moet leeg of een getal zijn.")
# Extra hosts die de marketing-landing tonen (naast madeflow.nl + www.madeflow.nl).
# Leeg op productie; op de feature-server bv. "www-feature.madeflow.nl" zodat de
# landingspagina daar te reviewen is voordat we naar prod gaan.
LANDING_HOSTS: list[str] = env.list("LANDING_HOSTS", default=[])
# Twee installaties op één machine (PLAN_KLANTENLAAG_SCHEIDING): elke installatie zet een eigen
# voorvoegsel voor het OAuth-state-nonce (bv. "p." prod, "c." klanten). Een callback met het
# voorvoegsel van de andere installatie gaat met dezelfde query door naar een vaste host uit
# OAUTH_DOORSTUUR_HOSTS (JSON {"c.": "customers.madeflow.nl"}). Leeg = huidig gedrag.
OAUTH_STATE_PREFIX: str = env("OAUTH_STATE_PREFIX", default="")
OAUTH_DOORSTUUR_HOSTS: dict[str, str] = env.json("OAUTH_DOORSTUUR_HOSTS", default={})
_VOORVOEGSEL = re.compile(r"^[a-z]\.$")
_HOSTNAAM = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
if OAUTH_STATE_PREFIX and not _VOORVOEGSEL.match(OAUTH_STATE_PREFIX):
    raise ImproperlyConfigured("OAUTH_STATE_PREFIX moet leeg zijn of een letter plus punt.")
for _vv, _host in OAUTH_DOORSTUUR_HOSTS.items():
    if not _VOORVOEGSEL.match(_vv) or _vv == OAUTH_STATE_PREFIX or not _HOSTNAAM.match(_host):
        raise ImproperlyConfigured("OAUTH_DOORSTUUR_HOSTS: ongeldig voorvoegsel of host.")
# Host voor webhooks die onze eigen code bij een provider registreert (Moneybird-betaalmelding,
# vervoerder-statusupdates). Klantenlaag: customers.madeflow.nl, zodat die meldingen niet bij
# prod binnenkomen. Leeg = MADEFLOW_DOMAIN (huidig gedrag).
WEBHOOK_HOST: str = env("WEBHOOK_HOST", default="") or MADEFLOW_DOMAIN
if not _HOSTNAAM.match(WEBHOOK_HOST):
    raise ImproperlyConfigured("WEBHOOK_HOST moet een kale hostnaam zijn.")
# Ontvanger van demo-aanvragen en mailprovider-alerts. Leeg = niets verstuurd.
LANDING_NOTIFY_EMAIL = env("LANDING_NOTIFY_EMAIL", default="")
DEMO_TENANT_DOMAINS: list[str] = env.list("DEMO_TENANT_DOMAINS", default=[])
DEMO_AUTO_LOGIN_USERNAME = env("DEMO_AUTO_LOGIN_USERNAME", default="demo")
# Rondleiding: automatisch de bevestigingsmail naar de prospect sturen. Default UIT:
# pas aanzetten na akkoord (env DEMO_TOUR_AUTO_EMAIL=true), zodat we niet ongewild mailen.
DEMO_TOUR_AUTO_EMAIL = env.bool("DEMO_TOUR_AUTO_EMAIL", default=False)
# Afzender voor demo-mails: niet per demo-tenant een verzenddomein instellen; alle
# demo-mail gaat vanaf één geverifieerd adres. Leeg = DEFAULT_FROM_EMAIL.
DEMO_FROM_EMAIL = env("DEMO_FROM_EMAIL", default="")

# Platformcontact (supportmenu, eigenaarsmail). Leeg = kanaal of blok verdwijnt; nooit
# een vast adres. Uitleg per veld in .env.example; lezen via core.services.platform_contact.
PLATFORM_SUPPORT_EMAIL = env("PLATFORM_SUPPORT_EMAIL", default="")
PLATFORM_SUPPORT_PHONE = env("PLATFORM_SUPPORT_PHONE", default="")
PLATFORM_SUPPORT_PHONE_DISPLAY = env("PLATFORM_SUPPORT_PHONE_DISPLAY", default="")
PLATFORM_CONTACT_NAME = env("PLATFORM_CONTACT_NAME", default="")
PLATFORM_CONTACT_PHOTO_URL = env("PLATFORM_CONTACT_PHOTO_URL", default="")
PLATFORM_POSTAL_ADDRESS = env("PLATFORM_POSTAL_ADDRESS", default="")
PLATFORM_FROM_NAME = env("PLATFORM_FROM_NAME", default="")
PLATFORM_FROM_EMAIL = env("PLATFORM_FROM_EMAIL", default="")

# Blog: content los van de app. Default = de in-repo map; op prod wijst dit naar
# de gemounte content-repo. Zie docs/plans/PLAN_BLOG_CONTENT_ONTKOPPELING.md.
BLOG_CONTENT_DIR = env("BLOG_CONTENT_DIR", default=str(BASE_DIR / "landing" / "blog_posts"))
# URL-basis voor blog-afbeeldingen; default = de static-map, op prod een Caddy-route.
BLOG_MEDIA_URL = env("BLOG_MEDIA_URL", default="/static/landing/img/")

# LinkedIn: globaal merk-account, posten naar het persoonlijke profiel van de beheerder.
# Client-id/secret komen uit de prod-.env (nooit in de repo). Zie
# docs/plans/PLAN_LINKEDIN_INPLANNEN.md.
LINKEDIN_OAUTH_CLIENT_ID = env("LINKEDIN_OAUTH_CLIENT_ID", default="")
LINKEDIN_OAUTH_CLIENT_SECRET = env("LINKEDIN_OAUTH_CLIENT_SECRET", default="")
LINKEDIN_OAUTH_REDIRECT_URI = env(
    "LINKEDIN_OAUTH_REDIRECT_URI", default=f"https://{MADEFLOW_DOMAIN}/oauth/callback/linkedin/"
)
LINKEDIN_OAUTH_SCOPES = env("LINKEDIN_OAUTH_SCOPES", default="openid profile w_member_social")
LINKEDIN_API_VERSION = env("LINKEDIN_API_VERSION", default="202506")

# ============================================================
# Mollie Payments
# ============================================================

MOLLIE_API_KEY = env("MOLLIE_API_KEY", default="")
SITE_URL = env("SITE_URL", default="http://localhost:8000")

# ============================================================
# Google Places API
# ============================================================

GOOGLE_PLACES_API_KEY = env("GOOGLE_PLACES_API_KEY", default="")

# ============================================================
# Caching
# ============================================================

# DatabaseCache is required for multi-worker gunicorn deployments.
# LocMemCache is per-process and leads to stale data between workers.
# Cache table created via: python manage.py createcachetable
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
    }
}

# ============================================================
# Authentication
# ============================================================

SESSION_COOKIE_NAME = "shop_session"

# Sessieduur expliciet op 14 dagen (niet leunen op de impliciete Django-default).
SESSION_COOKIE_AGE = 60 * 60 * 24 * 14

# TOTP "vertrouw dit apparaat 30 dagen": signed cookie, los van de sessie. Zolang
# de cookie geldig is slaat de enforcement-gate de verify-stap over.
TOTP_TRUST_COOKIE = "totp_trust"
TOTP_TRUST_MAX_AGE = 60 * 60 * 24 * 30

LOGIN_URL = "/account/login/"
LOGIN_REDIRECT_URL = "/orders/"
LOGOUT_REDIRECT_URL = "/login/"

# Branded CSRF-403 i.p.v. het kale Django-scherm (menselijke taal, huisstijl).
CSRF_FAILURE_VIEW = "bakery_backoffice.views.csrf_failure"

AUTHENTICATION_BACKENDS = [
    # ModelBackend eerst: een exacte username/e-mail-match wint altijd.
    "django.contrib.auth.backends.ModelBackend",
    # Daarna pas de voornaam-route (tenant-gescoped, faalt met None); zie
    # accounts/auth_backends.py + docs/features/voornaam-login.md.
    "accounts.auth_backends.VoornaamBackend",
]

# ============================================================
# django-axes (brute-force bescherming)
# ============================================================

AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 0.25  # uur (= 15 min)
AXES_RESET_ON_SUCCESS = True
# Elke mislukte login apart bewaren (axes_accessfailurelog). RESET_ON_SUCCESS wist
# de teller in axes_accessattempt na een goede login, waardoor gokpogingen achteraf
# onzichtbaar waren; de beveiligingsmelding (docs/features/beveiligingsmeldingen.md)
# leest deze tabel. axes houdt per gebruiker maximaal 1000 regels.
AXES_ENABLE_ACCESS_FAILURE_LOG = True

# Geslaagde leesverzoeken op klant-/order-/betaalroutes per gebruiker per 10 minuten
# waarboven de noodknop vanzelf ingaat (accounts/middleware_bulk_lezen.py). 0 = uit.
BEVEILIGING_BULK_DREMPEL = 600
AXES_LOCKOUT_CALLABLE = "accounts.views.axes_lockout_response"
AXES_USERNAME_CALLABLE = "accounts.axes_helpers.get_username"
AXES_CLIENT_IP_CALLABLE = "accounts.axes_helpers.get_client_ip"
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
SILENCED_SYSTEM_CHECKS = [
    "axes.W002",  # Geen AxesMiddleware nodig, we gebruiken axes_dispatch
    "axes.W003",  # Geen AxesBackend nodig, axes trackt via signals
]

# ============================================================
# django-ratelimit (per-IP rate limiting op publieke endpoints)
# ============================================================
# Zonder deze setting leest django-ratelimit REMOTE_ADDR (django_ratelimit/core.py
# _get_ip); achter Cloudflare -> Caddy -> gunicorn is dat altijd het Docker-IP van
# de Caddy-container, dus alle 38 `@ratelimit(key="ip")`-decorators delen een
# platform-brede emmer in plaats van een emmer per aanvaller (REDTEAM_2026-08-19
# R5). Hergebruikt dezelfde callable + fail-closed aanname als axes
# (AXES_CLIENT_IP_CALLABLE hierboven): alleen CF-Connecting-IP vertrouwen (origin
# is Cloudflare-only + firewall), X-Forwarded-For nooit, zonder CF-header terug op
# het niet-spoofbare REMOTE_ADDR. In base.py (niet deploy.py) zodat test/dev/
# feature hetzelfde pad lopen; de feature-server staat ook achter een eigen
# Cloudflare-tunnel (docs/reference/OPERATIONS.md), maar áls dat ooit niet zo is
# blijft de REMOTE_ADDR-fallback het werkend houden. Dotted-path string (net als
# AXES_CLIENT_IP_CALLABLE) i.p.v. een directe callable-referentie, zodat settings
# geen accounts-app-import nodig heeft.
RATELIMIT_IP_META_KEY = "accounts.axes_helpers.get_client_ip"

# ============================================================
# Moneybird OAuth (boekhoudkoppeling)
# ============================================================
# Cutover dagomzet naar externe verkoopfactuur (ADR-0014). ALLEEN de feature-server mag een
# eerdere datum zetten (E2E vóór 1 okt 2026); prod laat hem leeg -> 2026-10-01 uit de code.
_CUTOVER_RAW = os.environ.get("MONEYBIRD_EXTERNAL_INVOICE_CUTOVER", "")
MONEYBIRD_EXTERNAL_INVOICE_CUTOVER = (
    datetime.date.fromisoformat(_CUTOVER_RAW) if _CUTOVER_RAW else None
)
MONEYBIRD_CLIENT_ID = os.environ.get("MONEYBIRD_CLIENT_ID", "")
MONEYBIRD_CLIENT_SECRET = os.environ.get("MONEYBIRD_CLIENT_SECRET", "")
MONEYBIRD_REDIRECT_URI = os.environ.get(
    "MONEYBIRD_REDIRECT_URI", f"https://{MADEFLOW_DOMAIN}/oauth/callback/moneybird/"
)

# ============================================================
# Exact Online OAuth (boekhoudkoppeling)
# ============================================================
EXACT_CLIENT_ID = os.environ.get("EXACT_CLIENT_ID", "")
EXACT_CLIENT_SECRET = os.environ.get("EXACT_CLIENT_SECRET", "")
# Webhook-geheim van de Exact-app (App Center); leeg = de webhook-route staat uit (COMMIT_16a).
EXACT_WEBHOOK_SECRET = os.environ.get("EXACT_WEBHOOK_SECRET", "")
EXACT_REDIRECT_URI = os.environ.get(
    "EXACT_REDIRECT_URI", f"https://{MADEFLOW_DOMAIN}/oauth/callback/exact/"
)

# ============================================================
# Google Business Profile OAuth (openingstijden/sluitingen-sync)
# ============================================================
GOOGLE_BUSINESS_CLIENT_ID = os.environ.get("GOOGLE_BUSINESS_CLIENT_ID", "")
GOOGLE_BUSINESS_CLIENT_SECRET = os.environ.get("GOOGLE_BUSINESS_CLIENT_SECRET", "")
GOOGLE_BUSINESS_REDIRECT_URI = os.environ.get(
    "GOOGLE_BUSINESS_REDIRECT_URI", f"https://{MADEFLOW_DOMAIN}/oauth/callback/google/"
)

# ============================================================
# Mollie Connect OAuth (settlements/uitbetalingen - zelf-bediening-koppeling)
# ============================================================
# Leeg = fail-closed: zonder volledige config bouwt de service geen authorize-URL
# en blijft de koppeling onbeschikbaar (het plak-token blijft als fallback).
MOLLIE_OAUTH_CLIENT_ID = os.environ.get("MOLLIE_OAUTH_CLIENT_ID", "")
MOLLIE_OAUTH_CLIENT_SECRET = os.environ.get("MOLLIE_OAUTH_CLIENT_SECRET", "")
MOLLIE_OAUTH_REDIRECT_URI = os.environ.get(
    "MOLLIE_OAUTH_REDIRECT_URI", f"https://{MADEFLOW_DOMAIN}/oauth/callback/mollie/"
)

# Lightspeed Retail (X-Series) kassa-koppeling (integrations-app, fase 1).
# Leeg = fail-closed: zonder volledige config bouwt de service geen authorize-URL
# en blijft de koppeling onbeschikbaar. Echte waarden komen uit de SOPS-secrets.
LIGHTSPEED_CLIENT_ID = os.environ.get("LIGHTSPEED_CLIENT_ID", "")
LIGHTSPEED_CLIENT_SECRET = os.environ.get("LIGHTSPEED_CLIENT_SECRET", "")
LIGHTSPEED_REDIRECT_URI = os.environ.get(
    "LIGHTSPEED_REDIRECT_URI", f"https://{MADEFLOW_DOMAIN}/oauth/callback/lightspeed/"
)

# ============================================================
# Celery task-routing (mail-queue nooit-kwijt COMMIT_3)
# ============================================================
# Routing leeft hier in base (gedeeld + testbaar in CI), NIET in deploy.py: de
# borging-test moet onder de test-settings draaien, en die laden deploy.py niet.
# Broker- en worker-tuning (ACKS_LATE, prefetch, time-limits) blijft wel in
# deploy.py. De mail-task krijgt een eigen queue `mail` zodat de ochtendpiek niet
# met backups/Moneybird/Google-sync (default-queue `celery`) concurreert; een
# aparte mail-worker (`-Q mail`) consumeert hem. Andere taken blijven default.
# Beat plant in UTC, net als cron: de cron-daemon in de container draait op UTC en de
# ``TZ=Europe/Amsterdam`` bovenin de crontabs geldt alleen voor de taak zelf. Zo blijven alle
# vaste uren gelijk bij de overstap, en kloppen RUN_UUR_UTC (factuurrun_bewaking) en
# DAGOMZET_RUN_UTC (accounting_home_check). Koude blik 26 dec 2026, hoog 1-3.
CELERY_TIMEZONE = "UTC"
# Geplande taken (PLAN_CELERY_BEAT): het schema komt uit de takenlijst, per installatieprofiel
# (hlw, klanten, demo, zelf; deploy/installaties/*.installatie, docker-compose.yml). Beat draait
# alleen bij PLANNING_BRON=beat (entrypoint.beat.sh); bij cron staat dit schema stil.
from core.planning import beat_schema  # noqa: E402

PLANNING_PROFIEL = os.environ.get("PLANNING_PROFIEL", "hlw")
CELERY_BEAT_SCHEDULE = beat_schema(PLANNING_PROFIEL)
CELERY_TASK_ROUTES = {
    "notifications.email_queue.send_email_task": {"queue": "mail"},
    # Alleen de beheer-worker kent het Cloudflare-token (hardening 11 dec 2026).
    "platform_admin.tasks.cloudflare_routes_taak": {"queue": "beheer"},
}

# ============================================================
# Cadeaucampagne "broodje als cadeautje" (docs/features/broodje-als-cadeautje.md)
# ============================================================
# Alles leeg = campagne en private gateway dicht (fail-closed). Ongeldige waarden
# worden genegeerd met een STARTUP WARNING, zonder de rest van de app te raken.
# - GIFT_PUBLIC_CAMPAIGNS_JSON: {"<webshophost>": {"tenant_id": 1, "campaign_id": 2,
#   "origins": ["https://korenschoof.example"]}}
# - NEWSLETTER_BROADCAST_ROUTES_JSON: {"<tenant_id>": {"provider": "postmark",
#   "stream": "...", "sender_domain": "...", "server_id": 123}}
# - GIFT_REFERRAL_ROUTES_JSON en GIFT_SHARE_BLOCK_ROUTES_JSON: vrijgave van doorgeven
#   resp. het doorgeefblok, per "<tenant_id>:<campaign_id>":
#   {"1:2": {"approval_reference": "...", "provider": "postmark",
#   "sender_domain": "mail.korenschoof.example", "stream": "outbound",
#   "classification": "transactional"}}. Bij "classification": "broadcast" hoort een
#   eigen stream plus "server_id": "123". Het blok moet provider/domein/stream/
#   classificatie van de referralroute delen (gifts/services/referral.py).
# - GIFT_TRUSTED_PROXY_NETWORKS: zet docker-compose op het vaste subnet gifts_internal;
#   alleen van daaruit telt X-Gift-Client-IP (gifts/http_security.py::client_key).
from gifts.config import json_mapping_env, trusted_proxy_networks_env  # noqa: E402

GIFT_PUBLIC_CAMPAIGNS = json_mapping_env(
    "GIFT_PUBLIC_CAMPAIGNS_JSON", os.environ.get("GIFT_PUBLIC_CAMPAIGNS_JSON")
)
GIFT_REFERRAL_ROUTES = json_mapping_env(
    "GIFT_REFERRAL_ROUTES_JSON", os.environ.get("GIFT_REFERRAL_ROUTES_JSON")
)
GIFT_SHARE_BLOCK_ROUTES = json_mapping_env(
    "GIFT_SHARE_BLOCK_ROUTES_JSON", os.environ.get("GIFT_SHARE_BLOCK_ROUTES_JSON")
)
NEWSLETTER_BROADCAST_ROUTES = json_mapping_env(
    "NEWSLETTER_BROADCAST_ROUTES_JSON", os.environ.get("NEWSLETTER_BROADCAST_ROUTES_JSON")
)
GIFT_TRUSTED_PROXY_NETWORKS = trusted_proxy_networks_env(
    "GIFT_TRUSTED_PROXY_NETWORKS", os.environ.get("GIFT_TRUSTED_PROXY_NETWORKS")
)

# Betaald per bank (COMMIT_15, Exact-koppeling): zolang de boekhouder nog moet afletteren,
# wacht een betalingsherinnering zoveel dagen extra bij een pakket dat betaald per bank meldt.
ACCOUNTING_PAID_WAIT_DAYS = 5
