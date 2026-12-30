"""Hercontrole 2FA: vóór een gevoelige handeling opnieuw de code (ADR-0018, besluit 4a).

Een geslaagde hercontrole is 5 minuten geldig in de sessie, gebonden aan de gebruiker. Na
uitloggen of sessierotatie is hij weg. Zonder bevestigd TOTP-device lukt hij nooit
(fail-closed). Brute force: ``verify_token`` throttelt zelf en de view heeft een ratelimit.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.utils import timezone

from accounts.services.totp import verify_login_code

if TYPE_CHECKING:
    from django.http import HttpRequest

SESSIE_SLEUTEL = "hercontrole_2fa"
GELDIGHEID = timedelta(minutes=5)


def bevestig(request: HttpRequest, code: str) -> bool:
    """Controleer ``code`` tegen het bevestigde device van de ingelogde gebruiker.

    Bij succes komt een tijdstempel plus gebruikers-id in de sessie; anders ``False`` en
    blijft een eerdere hercontrole ongewijzigd.
    """
    # audit: geen gebruikersactie - de handeling die de hercontrole vraagt logt zelf.
    user = request.user
    if not user.is_authenticated:
        return False
    if verify_login_code(user, code) is None:
        return False
    request.session[SESSIE_SLEUTEL] = {"user": user.pk, "op": timezone.now().timestamp()}
    return True


def is_vers(request: HttpRequest) -> bool:
    """Is er binnen de laatste 5 minuten een hercontrole gedaan door deze gebruiker?"""
    user = request.user
    waarde = request.session.get(SESSIE_SLEUTEL)
    if not user.is_authenticated or not isinstance(waarde, dict):
        return False
    if waarde.get("user") != user.pk:
        return False
    op = waarde.get("op")
    if not isinstance(op, int | float):
        return False
    leeftijd = timezone.now().timestamp() - op
    return 0 <= leeftijd <= GELDIGHEID.total_seconds()


def vergeet(request: HttpRequest) -> None:
    """Gebruik de hercontrole op (na de gevoelige handeling)."""
    request.session.pop(SESSIE_SLEUTEL, None)
