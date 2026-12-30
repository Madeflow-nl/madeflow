# api/turnstile.py
"""
Cloudflare Turnstile verification.

Skips verification if TURNSTILE_SECRET_KEY is not configured.
"""

from __future__ import annotations

import requests
from django.conf import settings

from core.logging import get_logger

logger = get_logger(__name__)

# Antwoord bij een geweigerde botcontrole. De webshop herkent de code, haalt een
# vers token op en probeert het een keer stil opnieuw; lukt dat niet, dan ziet de
# klant deze zin. Eerder stond hier Engels, en een klant las een geweigerde
# bestelling als geplaatst (een zakelijke klant, 5 okt 2026).
TURNSTILE_FAILED_CODE = "turnstile_failed"
TURNSTILE_FAILED_MESSAGE = (
    "Je bestelling is niet geplaatst: de beveiligingscontrole lukte niet. Probeer het nog een keer."
)


def turnstile_failed_body() -> dict[str, str]:
    """JSON-body voor de 403 na een geweigerde botcontrole."""
    return {"error": TURNSTILE_FAILED_MESSAGE, "code": TURNSTILE_FAILED_CODE}


def verify_turnstile(token: str | None) -> bool:
    """
    Verify a Turnstile token with Cloudflare.

    Returns True if:
    - TURNSTILE_SECRET_KEY is not configured (dev/test mode)
    - Token is valid according to Cloudflare

    Returns False if:
    - Token is missing/empty and TURNSTILE_SECRET_KEY IS configured
    - Cloudflare rejects the token
    """
    secret_key = getattr(settings, "TURNSTILE_SECRET_KEY", None)
    if not secret_key:
        return True  # No key configured = skip verification

    if not token:
        # Zonder deze regel is een weigering achteraf niet te verklaren.
        logger.warning("turnstile_rejected", reason="missing-token")
        return False

    # POST to Cloudflare verification endpoint
    try:
        response = requests.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={"secret": secret_key, "response": token},
            timeout=5,
        )
        result = response.json()
        if result.get("success", False):
            return True
        logger.warning(
            "turnstile_rejected",
            reason=",".join(result.get("error-codes") or []) or "unknown",
        )
        return False
    except requests.Timeout:
        logger.warning("turnstile_timeout", timeout_seconds=5)
        return False  # Fail closed — user can retry
    except requests.RequestException as e:
        logger.warning("turnstile_network_error", error=str(e))
        return False  # Fail closed — user can retry
    except Exception:
        logger.error("turnstile_unexpected_error", exc_info=True)
        return False  # Fail closed on unexpected errors
