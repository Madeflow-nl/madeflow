# ruff: noqa: F401, F403, F405
import logging

from .base import *  # noqa: F401,F403

logger = logging.getLogger(__name__)

# Database: standaard SQLite (base.py); met DATABASE_URL Postgres, zoals de losse demo van een
# eigen installatie (scripts/zelf/demo.sh, docs/features/zelf-installeren.md).
if env("DATABASE_URL", default=""):
    DATABASES = with_token_alias({"default": env.db("DATABASE_URL")})  # noqa: F405

if DEBUG:
    # Simple startup log to confirm flag value in runserver output
    logger.debug("BRANDKIT_ENABLED=%s", BRANDKIT_ENABLED)

# --- Celery: synchroon uitvoeren in dev / tests ---
# Geen worker nodig; .delay() / .apply_async() draaien in-process.
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

# --- Rate-limiting uit in lokale dev (net als test.py) ---
# Lokaal herhaaldelijk herladen/klikken mag nooit een 429 geven; de ratelimit is
# een prod/feature-bescherming, niet voor de dev-server. (Demo-rondleiding-werk.)
RATELIMIT_ENABLE = False

VERVOERDER_NEP_TOEGESTAAN = True
