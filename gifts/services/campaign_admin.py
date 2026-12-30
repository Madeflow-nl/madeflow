"""Campagnebeheer: activeren alleen met complete, tenantcorrecte configuratie.

Pauzeren stopt nieuwe uitgifte (``require_issuance_capacity`` leest ``is_active``);
bestaande rechten, codes en hun verzilvering blijven daarbij ongemoeid.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from core.models import Tenant
from core.services.activity_log import log_activity
from gifts.models import GiftCampaign
from notifications.exceptions import MailPermanent
from notifications.services.broadcast import broadcast_route
from products.models import Product

_AUDITED_FIELDS = ("name", "slug", "product_id", "issuance_limit", "starts_at", "ends_at")


def _has_public_binding(tenant: Tenant, campaign: GiftCampaign) -> bool:
    routes = getattr(settings, "GIFT_PUBLIC_CAMPAIGNS", {})
    if not isinstance(routes, dict):
        return False
    for route in routes.values():
        if (
            isinstance(route, dict)
            and route.get("tenant_id") == tenant.pk
            and route.get("campaign_id") == campaign.pk
            and isinstance(route.get("origins"), list | tuple)
            and route["origins"]
        ):
            return True
    return False


def campaign_activation_problems(tenant: Tenant, campaign: GiftCampaign) -> list[str]:
    """Geef de redenen waarom deze campagne nog niet actief mag; leeg = gereed.

    Controleert alleen configuratie die de server zelf kan bewijzen. Juridische
    vrijgave, renders en feature-server-E2E blijven afzonderlijke releasecontroles.
    """
    if campaign.tenant_id != tenant.pk:
        return ["Deze campagne hoort bij een andere bakkerij."]
    problems: list[str] = []
    if (
        not campaign.product_id
        or not Product.objects.filter(
            tenant=tenant,
            pk=campaign.product_id,
            is_active=True,
            is_archived=False,
            is_boeking=False,
        ).exists()
    ):
        problems.append("Kies een actief, gewoon product van deze bakkerij als cadeaubrood.")
    if not campaign.issuance_limit or campaign.issuance_limit <= 0:
        problems.append("Stel een uitgifteplafond van minimaal 1 in.")
    if not campaign.ends_at or campaign.ends_at <= timezone.now():
        problems.append("De einddatum van de campagne ligt niet in de toekomst.")
    if campaign.pk is None or not _has_public_binding(tenant, campaign):
        problems.append(
            "De publieke aanmeldroute is nog niet ingericht (GIFT_PUBLIC_CAMPAIGNS). "
            "Sla de campagne eerst uitgeschakeld op."
        )
    try:
        broadcast_route(tenant)
    except MailPermanent:
        problems.append(
            "De nieuwsbriefroute van deze bakkerij is nog niet ingericht "
            "(NEWSLETTER_BROADCAST_ROUTES)."
        )
    return problems


def _changes(previous: GiftCampaign | None, campaign: GiftCampaign) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for field in (*_AUDITED_FIELDS, "is_active"):
        old = getattr(previous, field) if previous is not None else None
        new = getattr(campaign, field)
        if old != new:
            changes[field] = {"old": str(old) if old is not None else None, "new": str(new)}
    return changes


def _action(previous: GiftCampaign | None, campaign: GiftCampaign) -> str:
    if previous is None:
        return "gift_campaign_created"
    if campaign.is_active and not previous.is_active:
        return "gift_campaign_activated"
    if previous.is_active and not campaign.is_active:
        return "gift_campaign_paused"
    return "gift_campaign_updated"


@transaction.atomic
def save_campaign(
    tenant: Tenant,
    campaign: GiftCampaign,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> GiftCampaign:
    """Sla een beheerwijziging op; actief alleen als alle voorwaarden kloppen.

    Vangnet naast het beheerformulier: ook een directe aanroep kan geen
    campagne van een andere bakkerij wijzigen of onvolledig activeren. De
    campagnerij wordt gelockt zodat een gelijktijdige uitgifte consistent blijft.
    """
    if campaign.tenant_id is None:
        campaign.tenant = tenant
    if campaign.tenant_id != tenant.pk:
        raise ValidationError("Deze campagne hoort bij een andere bakkerij.")
    previous: GiftCampaign | None = None
    if campaign.pk is not None:
        previous = (
            GiftCampaign.objects.select_for_update().filter(tenant=tenant, pk=campaign.pk).first()
        )
        if previous is None:
            raise ValidationError("Deze campagne bestaat niet bij deze bakkerij.")
    if campaign.is_active:
        problems = campaign_activation_problems(tenant, campaign)
        if problems:
            raise ValidationError(problems)
    campaign.save()
    log_activity(
        tenant=tenant,
        actor=actor,
        action=_action(previous, campaign),
        target_type="gift_campaign",
        target_id=campaign.pk,
        target_label=campaign.name,
        changes=_changes(previous, campaign),
        request=request,
    )
    return campaign
