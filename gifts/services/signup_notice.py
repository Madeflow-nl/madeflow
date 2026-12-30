"""Melding aan de bakker bij een nieuwe cadeau-/nieuwsbriefaanmelding.

Alleen een nieuw recht (eerste aanmelding per adres) geeft een melding; herhaalde
invoer niet. De mail gaat pas na de commit, zodat een teruggedraaide aanmelding
geen melding oplevert. ``send_email`` vangt zelf alle fouten: een mailprobleem
raakt de bezoeker nooit, de aanmelding blijft leidend. Zelfde adreskeuze als de
workshop-aanvraag: ``tenant.notification_email``, anders de platformfallback.
"""

from __future__ import annotations

from functools import partial
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from branding.models import BrandKit
from core.logging import get_logger
from core.models import Tenant
from gifts.models import GiftGrant
from notifications.context._brand import _build_brand_context
from notifications.services import send_email

logger = get_logger(__name__)


def schedule_signup_notice(tenant: Tenant, grant: GiftGrant) -> None:
    # audit: geen gebruikersactie - interne melding bij een reeds gelogde aanmelding.
    transaction.on_commit(partial(send_signup_notice, tenant.pk, grant.pk))


def send_signup_notice(tenant_id: int, grant_id: int) -> bool:
    """Mail de bakker dat er iemand bij is gekomen; ``False`` als er niets verstuurd is."""
    # audit: geen gebruikersactie - interne melding bij een reeds gelogde aanmelding.
    tenant = Tenant.objects.get(pk=tenant_id)
    grant = GiftGrant.objects.filter(tenant=tenant, pk=grant_id).first()
    if grant is None:
        return False
    bakker_adres = tenant.notification_email or settings.BAKERY_NOTIFICATION_EMAIL
    if not bakker_adres:
        logger.warning("gift_signup_notice_overgeslagen", grant_id=grant.pk)
        return False
    naam = grant.first_name or grant.email
    verstuurd = send_email(
        template_name="emails/gift_signup_bakker.html",
        context={
            **_build_brand_context(tenant, BrandKit.load(tenant)),
            "subject": f"Nieuwe aanmelding nieuwsbrief: {naam}",
            "voornaam": grant.first_name,
            "email": grant.email,
            "tijdstip": timezone.localtime(grant.issued_at),
        },
        recipient_email=bakker_adres,
        tenant=tenant,
        email_type="gift_signup_bakker",
        communication_context=_notice_context(tenant, grant, bakker_adres),
    )
    logger.info("gift_signup_notice", grant_id=grant.pk, verstuurd=verstuurd)
    return verstuurd


def _notice_context(tenant: Tenant, grant: GiftGrant, address: str) -> Any:
    """Mailcontext voor de gedeelde mailbox in de tenantstandaard (COMMIT_77C004).

    Er is geen persoon, dus de standaardtaal van de bakkerij onder de vrijgaveregel; de
    taal van de bezoeker telt nooit. Eén event per aanmelding, zodat een herhaling dezelfde
    taal krijgt. `None` (uitrol uit of fout) laat de mail NL zoals vroeger.
    """
    from notifications.services.communication_context import context_voor_queue

    return context_voor_queue(
        tenant=tenant,
        event_key=f"gift-signup-notice:{grant.pk}",
        recipient=address,
    )
