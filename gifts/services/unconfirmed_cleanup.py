"""Onbevestigde cadeau-aanmeldingen na 24 uur opruimen (BakteamROOD okt 2026, B9).

Alleen bevestigde rechten tellen tegen de campagnelimiet; een aanmelding die na
een dag nog niet bevestigd is, komt er niet meer en hoeft niet te blijven staan.
Bevestigde rechten, doorgegeven cadeaus en rechten met een bestelling blijven altijd.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.db import transaction

from gifts.models import GiftDelivery, GiftGrant

if TYPE_CHECKING:
    from core.models import Tenant

UNCONFIRMED_TTL = timedelta(hours=24)


@transaction.atomic
def delete_stale_unconfirmed_grants(tenant: Tenant, now: datetime) -> int:
    """Verwijder eigen aanmeldingen van deze bakkerij die na 24 uur onbevestigd zijn.

    Contract: alleen ``source=signup`` zonder ``confirmed_at``, zonder bestelling en
    zonder doorgegeven cadeau, uitgegeven vóór ``now - 24 uur``. De bevestigmail-
    registraties (``GiftDelivery``) gaan mee, anders blokkeert PROTECT. Geeft het
    aantal verwijderde rechten. De nieuwsbriefaanvraag blijft ongemoeid.
    """
    # audit: geen gebruikersactie - dagelijkse cron ruimt nooit bevestigde aanmeldingen op
    stale = GiftGrant.objects.filter(
        tenant=tenant,
        source=GiftGrant.Source.SIGNUP,
        confirmed_at__isnull=True,
        order__isnull=True,
        referral__isnull=True,
        issued_at__lt=now - UNCONFIRMED_TTL,
    )
    grant_ids = list(stale.values_list("pk", flat=True))
    if not grant_ids:
        return 0
    GiftDelivery.objects.filter(tenant=tenant, grant_id__in=grant_ids).delete()
    deleted, _ = GiftGrant.objects.filter(tenant=tenant, pk__in=grant_ids).delete()
    return int(deleted)
