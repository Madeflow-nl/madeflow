"""Wie en welk toestel een kassaverkoop deed, op de bestelling (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT).

Voor het dagrapport "per medewerker en toestel". Alleen nieuwe verkopen; een verkoop zonder
ingelogde medewerker of zonder vertrouwd toestel laat het veld leeg ("onbekend").
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.models import User

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from kassa.models import KassaTrustedDevice
    from orders.models import Order


def markeer_verkoper(
    order: Order,
    actor: AbstractBaseUser | AnonymousUser | None,
    toestel: KassaTrustedDevice | None,
) -> None:
    """Zet medewerker en toestelnaam op de bestelling als ze bekend zijn."""
    # audit: geen gebruikersactie - kenmerk van de verkoop zelf, de verkoop wordt al gelogd
    velden: list[str] = []
    if isinstance(actor, User) and actor.is_authenticated and order.kassa_medewerker_id != actor.pk:
        order.kassa_medewerker = actor
        velden.append("kassa_medewerker")
    naam = (toestel.label or "")[:60] if toestel is not None else ""
    if naam and order.kassa_toestel_naam != naam:
        order.kassa_toestel_naam = naam
        velden.append("kassa_toestel_naam")
    if velden:
        order.save(update_fields=[*velden, "updated_at"])
