"""Een campagne-lock begrenst alle nieuwe rechten, onafhankelijk van de ingang."""

from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from core.models import Tenant
from core.services.activity_log import log_activity
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import ensure_code
from products.models import Product

# Interne redencodes voor het spoor (nooit klanttekst); onbekend = fail-closed vangnet.
ISSUANCE_REASONS = frozenset({"adres_ongeldig", "campagne_dicht", "onbekend"})


class GiftIssuanceError(ValueError):
    def __init__(self, reason: str = "onbekend") -> None:
        super().__init__("Er kan nu geen nieuw cadeau worden uitgegeven.")
        self.reason = reason if reason in ISSUANCE_REASONS else "onbekend"


def normalize_gift_email(email: str) -> str:
    if not isinstance(email, str):
        raise GiftIssuanceError("adres_ongeldig")
    address = email.strip().lower()
    try:
        validate_email(address)
    except ValidationError:
        raise GiftIssuanceError("adres_ongeldig") from None
    if len(address) > 254:
        raise GiftIssuanceError("adres_ongeldig")
    return address


def lock_campaign(tenant: Tenant, campaign_id: int) -> GiftCampaign:
    """Interne bouwsteen: caller houdt een transactie vast tot na de uitgifte."""
    if type(campaign_id) is not int:
        raise GiftIssuanceError("campagne_dicht")
    campaign: GiftCampaign | None = (
        GiftCampaign.objects.select_for_update().filter(tenant=tenant, pk=campaign_id).first()
    )
    if campaign is None:
        raise GiftIssuanceError("campagne_dicht")
    return campaign


def require_issuance_capacity(tenant: Tenant, campaign: GiftCampaign) -> None:
    """Alleen onder campagne-lock gebruiken; bestaande rechten blijven onaangetast."""
    now = timezone.now()
    if (
        campaign.tenant_id != tenant.pk
        or not campaign.is_active
        or not campaign.starts_at <= now < campaign.ends_at
        or campaign.validity_days != 90
        or campaign.issuance_limit <= 0
        or not Product.objects.filter(
            tenant=tenant,
            pk=campaign.product_id,
            is_active=True,
            is_archived=False,
            is_boeking=False,
        ).exists()
        or confirmed_grant_count(tenant, campaign) >= campaign.issuance_limit
    ):
        raise GiftIssuanceError("campagne_dicht")


def confirmed_grant_count(tenant: Tenant, campaign: GiftCampaign) -> int:
    """Rechten die tegen de limiet tellen: alleen bevestigde (B9, BakteamROOD okt 2026).

    Een onbevestigde aanmelding verbruikt de limiet niet, anders konden verzonnen
    adressen de campagne vol zetten voor echte aanmelders.
    """
    return GiftGrant.objects.filter(
        tenant=tenant, campaign=campaign, confirmed_at__isnull=False
    ).count()


@transaction.atomic
def issue_signup_gift(tenant: Tenant, campaign_id: int, email: str) -> tuple[GiftGrant, bool]:
    """Interne aanmelding geeft één recht uit of haalt dezelfde deelname op.

    De caller mag de private uitkomst niet als publieke adreslookup aanbieden.
    Nieuwe rechten, credentials en audit delen één transactie. Een bestaande
    deelname blijft opvraagbaar bij pauze of verval, zonder een tweede uitgifte.
    Geen consent, mail of account: daarvoor zijn afzonderlijke bewuste ingangen.
    """
    address = normalize_gift_email(email)
    campaign = lock_campaign(tenant, campaign_id)
    existing = GiftGrant.objects.filter(tenant=tenant, campaign=campaign, email=address).first()
    if existing is not None:
        return existing, False
    return _issue_new_grant(tenant, campaign, address), True


def _issue_new_grant(
    tenant: Tenant,
    campaign: GiftCampaign,
    address: str,
    *,
    referred_by: GiftGrant | None = None,
    first_name: str = "",
    giver_name: str = "",
    confirmed: bool = False,
) -> GiftGrant:
    """Interne writer, uitsluitend onder de campagne-lock van signup/referral.

    ``confirmed``: de mailbox is al bewezen (doorgegeven cadeau via een share-token);
    een eigen aanmelding wordt pas bij de bevestigklik bevestigd.
    """
    require_issuance_capacity(tenant, campaign)
    now = timezone.now()
    grant = GiftGrant.objects.create(
        confirmed_at=now if confirmed else None,
        tenant=tenant,
        campaign=campaign,
        email=address,
        product_id=campaign.product_id,
        issued_at=now,
        expires_at=now + timedelta(days=90),
        source=GiftGrant.Source.REFERRAL if referred_by else GiftGrant.Source.SIGNUP,
        referred_by=referred_by,
        first_name=first_name,
        giver_name=giver_name,
    )
    ensure_code(tenant, grant.pk)
    grant.refresh_from_db()
    log_activity(
        tenant=tenant,
        actor=None,
        action="gift_issued",
        target_type="gift_grant",
        target_id=grant.pk,
        changes={"campaign_id": campaign.pk, "source": grant.source},
    )
    return grant
