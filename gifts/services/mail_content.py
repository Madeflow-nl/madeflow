"""Read-only mailinhoud op basis van bestaande rechten en tenantbranding."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext

from branding.models import BrandKit
from core.models import Tenant
from core.services.host_urls import host_url
from customers.services.newsletter_links import make_gift_unsubscribe_url
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import InvalidGiftCredential, display_code
from gifts.services.links import (
    ORDER_START_PATH,
    gift_confirm_path,
    gift_order_path,
    last_order_day,
)
from notifications.context._brand import _build_brand_context


@dataclass(frozen=True, repr=False)
class GiftMailContent:
    subject: str
    html: str = field(repr=False)
    plain: str = field(repr=False)


def _origin(tenant: Tenant) -> str:
    domain = tenant.get_shop_domain()
    parsed = urlsplit(f"https://{domain}")
    if (
        not domain
        or parsed.netloc != domain
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username
    ):
        raise InvalidGiftCredential()
    return host_url(domain)


def _render(
    tenant: Tenant,
    *,
    first_name: str,
    giver_name: str,
    product_name: str,
    code: str,
    expires_at: datetime,
    signup: bool,
    main_url: str,
    unsubscribe_url: str = "",
) -> GiftMailContent:
    brandkit = BrandKit.objects.filter(tenant=tenant).first()
    if brandkit is None:
        raise InvalidGiftCredential()
    context: dict[str, Any] = _build_brand_context(tenant, brandkit)
    # In de mailtaal (78T021): de wachtrij rendert onder de vastgelegde taal van de mail.
    subject = (
        gettext("Een broodje als cadeautje, voor jou!")
        if signup
        else gettext("%(gever)s geeft je een broodje als cadeautje")
        % {"gever": " ".join(giver_name.splitlines())}
    )
    context.update(
        subject=subject,
        afmeld_url=unsubscribe_url,
        first_name=first_name,
        giver_name=giver_name,
        product_name=product_name,
        code=code,
        last_order_day=last_order_day(expires_at),
        signup=signup,
        main_url=main_url,
        gift_image_url=f"{_origin(tenant)}/static/img/gifts/broodje-gouden-strik.webp",
        cta_text=gettext("Bestel mijn cadeaubroodje"),
    )
    return GiftMailContent(
        subject,
        render_to_string("emails/gift_received.html", context),
        render_to_string("emails/gift_received.txt", context),
    )


def render_gift_mail(tenant: Tenant, grant_id: int) -> GiftMailContent:
    now = timezone.now()
    grant = (
        GiftGrant.objects.filter(
            tenant=tenant,
            pk=grant_id,
            issued_at__lte=now,
            expires_at__gt=now,
        )
        .select_related("product", "campaign")
        .first()
    )
    if grant is None or not grant.code:
        raise InvalidGiftCredential()
    # Doorgeven staat niet meer in deze mail; dat is de losse doorgeefmail na het
    # ophalen (gifts/services/forward_mail.py).
    unsubscribe_url = ""
    from gifts.services.referral import GiftReferralError, referral_route

    try:
        if referral_route(tenant, grant.campaign)["classification"] == "broadcast":
            unsubscribe_url = make_gift_unsubscribe_url(tenant, grant.pk)
    except GiftReferralError:
        pass
    return _render(
        tenant,
        first_name=grant.first_name,
        giver_name=grant.giver_name,
        product_name=grant.product.name,
        code=display_code(tenant, grant.code),
        expires_at=grant.expires_at,
        signup=grant.source == GiftGrant.Source.SIGNUP,
        main_url=f"{_origin(tenant)}{gift_order_path(tenant, grant)}",
        unsubscribe_url=unsubscribe_url,
    )


def render_gift_confirm_mail(tenant: Tenant, grant_id: int) -> GiftMailContent:
    """Bevestigmail na een eigen aanmelding: uitleg plus de bevestigknop, geen code.

    Read-only. Alleen een geldig, niet verlopen SIGNUP-recht van deze tenant;
    anders InvalidGiftCredential zonder render. Geen afmeldlink: het adres is nog
    niet aangemeld. De cadeaumail met code volgt pas na bevestigen.
    """
    now = timezone.now()
    grant = (
        GiftGrant.objects.filter(
            tenant=tenant,
            pk=grant_id,
            source=GiftGrant.Source.SIGNUP,
            issued_at__lte=now,
            expires_at__gt=now,
        )
        .select_related("campaign")
        .first()
    )
    brandkit = BrandKit.objects.filter(tenant=tenant).first()
    if grant is None or brandkit is None:
        raise InvalidGiftCredential()
    context: dict[str, Any] = _build_brand_context(tenant, brandkit)
    subject = gettext("Bevestig je aanmelding bij %(bakkerij)s") % {"bakkerij": tenant.name}
    context.update(
        subject=subject,
        afmeld_url="",
        first_name=grant.first_name,
        main_url=f"{_origin(tenant)}{gift_confirm_path(tenant, grant)}",
        cta_text=gettext("Bevestig mijn aanmelding"),
        persoonlijke_alinea=grant.campaign.persoonlijke_alinea.strip(),
    )
    return GiftMailContent(
        subject,
        render_to_string("emails/gift_signup_confirm.html", context),
        render_to_string("emails/gift_signup_confirm.txt", context),
    )


def render_gift_preview(
    tenant: Tenant,
    campaign_id: int,
    *,
    giver_name: str,
    first_name: str,
) -> GiftMailContent:
    """Volledige voorbeeldmail, zonder uitgifte of geheim van een ontvanger."""
    campaign = (
        GiftCampaign.objects.filter(tenant=tenant, pk=campaign_id).select_related("product").first()
    )
    if campaign is None or campaign.product.tenant_id != tenant.pk:
        raise InvalidGiftCredential()
    from gifts.services.referral import GiftReferralError, referral_route

    unsubscribe_url = ""
    try:
        if referral_route(tenant, campaign)["classification"] == "broadcast":
            unsubscribe_url = f"{_origin(tenant)}/cadeau/"
    except GiftReferralError:
        pass
    return _render(
        tenant,
        first_name=first_name,
        giver_name=giver_name,
        product_name=campaign.product.name,
        code="VOORBEELD-CODE",
        expires_at=timezone.now() + timedelta(days=90),
        signup=False,
        main_url=f"{_origin(tenant)}{ORDER_START_PATH}",
        unsubscribe_url=unsubscribe_url,
    )
