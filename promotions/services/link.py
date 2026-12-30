"""Deeplink ``?code=X``: de code bewaren tot het assortiment (docs/features/actiecodes.md).

Een bakker met "Eerst de dag vragen" stuurt de kale link door naar de landingspagina; daar
viel ``code`` stil weg (Tripwire 15 okt). Daarom bewaart elke ingang de code in de sessie
en geeft het assortiment hem één keer aan de pagina (``json_script``). Daarna houdt de
browser hem vast (sessionStorage). Geldigheid toetst de quote; hier alleen vorm en vlag.
"""

from __future__ import annotations

from typing import Any

from core.models import Tenant

SESSION_KEY = "promo_link"


def remember_promo_link(session: Any, tenant: Tenant, code: str) -> bool:
    """Bewaar een genormaliseerde code voor deze bakkerij; ``False`` = niets bewaard."""
    # audit: geen gebruikersactie - een link openen bewaart alleen een sessiewaarde
    if not code or not tenant.promo_codes_enabled:
        return False
    session[SESSION_KEY] = {"tenant": tenant.pk, "code": code}
    return True


def take_promo_link(session: Any, tenant: Tenant) -> str:
    """Geef de bewaarde code één keer af (en wis hem); leeg bij een andere bakkerij of vlag uit."""
    # audit: geen gebruikersactie - readonly overdracht naar de pagina
    stored = session.pop(SESSION_KEY, None)
    if not isinstance(stored, dict) or stored.get("tenant") != tenant.pk:
        return ""
    code = stored.get("code")
    if not isinstance(code, str) or not tenant.promo_codes_enabled:
        return ""
    return code
