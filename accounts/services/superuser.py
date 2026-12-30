"""Een account tot superuser promoveren, alleen met bevestigd 2FA-apparaat.

Enige route naar een nieuwe beheerder (naast Django's ``createsuperuser``, die sinds
``mag_zelf_koppelen`` vastloopt op de koppelpagina): gewoon account, zelf 2FA koppelen, dan
op de server ``manage.py maak_superuser``. Zie docs/features/2fa-per-rol.md.
"""

from __future__ import annotations

import logging

from django.contrib.auth.models import User
from django.db import transaction

from accounts.services.totp import has_confirmed_device

logger = logging.getLogger(__name__)


class SuperuserGeweigerd(Exception):
    """Het account mag (nog) geen superuser worden; de boodschap zegt waarom."""


def promoveer_tot_superuser(user: User) -> None:
    """Zet ``is_superuser`` en ``is_staff`` aan. Fail-closed: inactief of zonder bevestigd apparaat weigert."""
    # audit: geen gebruikersactie - beheerhandeling via manage.py op de server; de logregel is het spoor.
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        if not user.is_active:
            raise SuperuserGeweigerd("Het account is niet actief.")
        if not has_confirmed_device(user):
            raise SuperuserGeweigerd(
                "Het account heeft nog geen bevestigd 2FA-apparaat. Log er eerst mee in en koppel 2FA."
            )
        user.is_superuser = True
        user.is_staff = True
        user.save(update_fields=["is_superuser", "is_staff"])
    logger.warning("beveiliging_superuser_gepromoveerd gebruiker=%d", user.pk)
