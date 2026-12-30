"""Oude ondertekeningssleutel, alleen voor langlevende links in verstuurde mails.

Bij het vervangen van ``SECRET_KEY`` (security-punt 11, 15 dec 2026) blijven afmeld- en
cadeaulinks in al verstuurde mails werken, zonder dat de oude sleutel ergens anders iets
opent. Daarom bewust geen ``SECRET_KEY_FALLBACKS``: die zou ook sessies, inloglinks en
wachtwoordlinks met de oude sleutel geldig houden. Hier gaat het per link, en alleen waar
de link geen toegang tot een account geeft:

- ``customers.services.newsletter_links`` (afmelden, 365 dagen),
- ``gifts.services.credentials`` (cadeaulinks, 90 dagen).

``LEGACY_SIGNING_KEYS`` (env, komma-gescheiden) staat leeg tot er gewisseld wordt; na de
langste geldigheid (365 dagen) gaat de oude sleutel eruit.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core import signing


def loads_met_oude_sleutels(token: str, *, salt: str, max_age: int | None = None) -> Any:
    """``signing.loads`` met de huidige sleutel, daarna met elke oude sleutel.

    Een ongeldig, verlopen of vervalst token geeft dezelfde ``BadSignature`` als anders.
    """
    try:
        return signing.loads(token, salt=salt, max_age=max_age)
    except signing.BadSignature as eerste_fout:
        for oude_sleutel in settings.LEGACY_SIGNING_KEYS:
            try:
                return signing.loads(
                    token, key=oude_sleutel, salt=salt, max_age=max_age, fallback_keys=[]
                )
            except signing.SignatureExpired:
                raise
            except signing.BadSignature:
                continue
        raise eerste_fout
