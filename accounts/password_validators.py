"""Wachtwoord-validators met Nederlandse meldingen.

Django 5.2 wijzigde de bron-msgid van ``MinimumLengthValidator`` naar een
``%d``-variant die niet in Django's gebundelde nl-vertaling zit. Daardoor bleef
juist de "te kort"-melding in het Engels terwijl de overige validators
(common, numeric) wel Nederlands tonen. Deze subclass levert de NL-tekst direct;
de validatie-logica (``min_length``) blijft ongewijzigd.
"""

from __future__ import annotations

import hashlib

import requests
from django.conf import settings
from django.contrib.auth.password_validation import MinimumLengthValidator
from django.core.exceptions import ValidationError
from django.utils.translation import gettext, ngettext


class DutchMinimumLengthValidator(MinimumLengthValidator):
    """MinimumLengthValidator met een Nederlandse fout- en help-tekst."""

    def get_error_message(self) -> str:
        return ngettext(
            "Dit wachtwoord is te kort. De minimale lengte is %(lengte)s teken.",
            "Dit wachtwoord is te kort. De minimale lengte is %(lengte)s tekens.",
            self.min_length,
        ) % {"lengte": self.min_length}

    def get_help_text(self) -> str:
        return ngettext(
            "Je wachtwoord moet minimaal %(lengte)s teken bevatten.",
            "Je wachtwoord moet minimaal %(lengte)s tekens bevatten.",
            self.min_length,
        ) % {"lengte": self.min_length}


# HIBP "Pwned Passwords" range-API. Alleen de eerste 5 hex-tekens van de
# SHA-1-hash gaan de deur uit (k-anonymity); het wachtwoord zelf nooit.
_HIBP_RANGE_URL = "https://api.pwnedpasswords.com/range/"
_HIBP_TIMEOUT_SECONDS = 2.5  # kort: zit op het reset/registratie-pad, mag de form niet ophangen.
_HIBP_HEADERS = {
    # Add-Padding laat HIBP de respons opvullen tegen response-size-analyse (best practice).
    "Add-Padding": "true",
    "User-Agent": "MadeFlow-password-check",
}


class PwnedPasswordValidator:
    """Weigert wachtwoorden die in een bekend datalek voorkomen (Have I Been Pwned).

    Haakt in de bestaande ``validate_password()``-keten, dus elk set/reset/wijzig-pad
    is in een klap gedekt. Forward-only: toetst alleen bij het instellen van een
    wachtwoord, geen retroactieve scan op bestaande gebruikers.

    FAIL-OPEN (bewuste afwijking van de fail-closed-default, plan-besluit 2026-06-24):
    is HIBP onbereikbaar of traag, dan slaagt de set toch. Een
    beschikbaarheids-afhankelijkheid op een externe dienst mag een wachtwoord-reset
    niet kunnen breken. SHA-1 wordt hier puur als HIBP-API-vorm gebruikt, niet voor
    opslag/beveiliging (vandaar ``usedforsecurity=False``).
    """

    def validate(self, password: str, user: object = None) -> None:
        if not getattr(settings, "PWNED_PASSWORD_CHECK_ENABLED", True):
            return

        digest = hashlib.sha1(password.encode("utf-8"), usedforsecurity=False).hexdigest().upper()
        prefix, suffix = digest[:5], digest[5:]

        try:
            response = requests.get(
                f"{_HIBP_RANGE_URL}{prefix}",
                timeout=_HIBP_TIMEOUT_SECONDS,
                headers=_HIBP_HEADERS,
            )
        except requests.RequestException:
            return  # FAIL-OPEN: HIBP onbereikbaar -> laat de set door.
        if response.status_code != 200:
            return  # FAIL-OPEN: onverwachte respons -> laat de set door.

        for line in response.text.splitlines():
            hash_suffix, _, _count = line.partition(":")
            if hash_suffix.strip().upper() == suffix:
                raise ValidationError(
                    gettext(
                        "Dit wachtwoord komt voor in een bekend datalek. "
                        "Kies een ander, uniek wachtwoord."
                    ),
                    code="password_pwned",
                )

    def get_help_text(self) -> str:
        return gettext("Kies een wachtwoord dat niet eerder in een bekend datalek is voorgekomen.")
