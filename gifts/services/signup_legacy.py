"""Eenmalige overgang naar de bevestigmail (besluit 30 sep 2026)."""

from __future__ import annotations

from datetime import datetime

from core.models import Tenant
from customers.models import NewsletterConsent
from customers.services.newsletter_consent import confirm_legacy_pending
from gifts.models import GiftDelivery, GiftGrant
from gifts.services.mail_dispatch import CONFIRM_KEY_PREFIX

LEGACY_SOURCE = "handmatig_bakker"
LEGACY_TEXT_VERSION = "hlw-handmatig-2026-09-30"


def legacy_pending_signups(
    tenant: Tenant, requested_before: datetime, *, apply: bool = False
) -> list[NewsletterConsent]:
    """Pending aanmelders die hun oude cadeaumail echt kregen; met `apply` op de lijst.

    Criterium is het feit waar het besluit op rust: een verzonden `gift:initial`-mail
    voor een eigen aanmelding. Wie een bevestigmail kreeg (nieuwe route, of een oude
    aanmelder via "opnieuw sturen") valt er altijd buiten: die bevestigt zelf en krijgt
    dan zijn code. Geen mail; schrijven, historie en audit doet `confirm_legacy_pending`.
    """
    has_confirm_mail = GiftDelivery.objects.filter(
        tenant=tenant, delivery_key__startswith=CONFIRM_KEY_PREFIX
    ).values("grant_id")
    emails = set(
        GiftDelivery.objects.filter(
            tenant=tenant,
            grant__source=GiftGrant.Source.SIGNUP,
            delivery_key__startswith="gift:initial:",
            sent_at__isnull=False,
        )
        .exclude(grant_id__in=has_confirm_mail)
        .values_list("grant__email", flat=True)
    )
    return confirm_legacy_pending(
        tenant,
        emails,
        requested_before,
        source=LEGACY_SOURCE,
        text_version=LEGACY_TEXT_VERSION,
        apply=apply,
    )
