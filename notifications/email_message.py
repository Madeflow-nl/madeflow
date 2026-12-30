"""Gedeelde MIME-hardening voor directe en gequeue-de e-mail."""

from __future__ import annotations

from email.mime.image import MIMEImage
from email.utils import make_msgid
from pathlib import Path
from typing import TYPE_CHECKING

from django.contrib.staticfiles import finders

from branding.models import BrandKit
from core.constants import MADEFLOW_LOGO_URL
from core.logging import get_logger
from core.services.host_urls import host_url
from notifications.context._footer import EMAIL_TYPE_TO_SOORT

if TYPE_CHECKING:
    from django.core.mail import EmailMultiAlternatives

    from core.models import Tenant

logger = get_logger(__name__)

_MADEFLOW_LOGO_STATIC_PATH = "landing/img/madeflow-logo-horizontal.png"


def _apply_tracking(msg: EmailMultiAlternatives, email_type: str) -> None:
    """Zet open- en linktracking per mail expliciet, los van de providerinstelling.

    Transactioneel (niet in ``EMAIL_TYPE_TO_SOORT``): geen openpixel en geen
    trackinglinks. Zo'n mail draagt vaak een geheime link (boekhouderlink,
    wachtwoordlink, volgtoken) en die hoort niet via de tracker van de provider te
    lopen. Postmark laat ``TrackLinks: "None"`` per mail de serverinstelling
    overschrijven; ``TrackOpens: false`` niet: staat "Open tracking" op de server
    aan, dan wint de server. Daarom moet die serverinstelling uit, en zetten de
    afmeldbare mails hun openpixel hier zelf aan, zodat zij hem houden.
    """
    if email_type in EMAIL_TYPE_TO_SOORT:
        msg.track_opens = True  # type: ignore[attr-defined]
        return
    msg.track_opens = False  # type: ignore[attr-defined]
    msg.track_clicks = False  # type: ignore[attr-defined]


def _inline_email_logo(html_body: str, tenant: Tenant | None) -> tuple[str, MIMEImage | None]:
    """Vervang alleen het headerlogo door een inline CID-afbeelding.

    Productfoto's en de decoratieve footer-afbeelding blijven extern. Bij een
    ontbrekend of onleesbaar logobestand blijft de bestaande externe URL staan,
    zodat een logo-probleem nooit de hele mail blokkeert.
    """
    if "<img" not in html_body or "src=" not in html_body:
        return html_body, None

    source = _madeflow_logo_source(html_body)
    if source is None and tenant is not None:
        source = _tenant_logo_source(html_body, tenant)
    if source is None:
        return html_body, None

    source_url, filename, content = source
    try:
        inline_logo = MIMEImage(content)
    except TypeError:
        logger.warning("email_inline_logo_unknown_image_type", filename=filename)
        return html_body, None

    content_id = make_msgid(idstring="email-logo", domain="inline")
    html_content_id = content_id.removeprefix("<").removesuffix(">")
    inline_logo.add_header("Content-ID", content_id)
    inline_logo.add_header("Content-Disposition", "inline", filename=filename)
    return html_body.replace(source_url, f"cid:{html_content_id}"), inline_logo


def _madeflow_logo_source(html_body: str) -> tuple[str, str, bytes] | None:
    if MADEFLOW_LOGO_URL not in html_body:
        return None
    path = finders.find(_MADEFLOW_LOGO_STATIC_PATH)
    if not isinstance(path, str):
        logger.warning("email_inline_madeflow_logo_not_found")
        return None
    try:
        content = Path(path).read_bytes()
    except OSError:
        logger.exception("email_inline_madeflow_logo_unreadable", path=path)
        return None
    return MADEFLOW_LOGO_URL, Path(path).name, content


def _tenant_logo_source(html_body: str, tenant: Tenant) -> tuple[str, str, bytes] | None:
    brandkit = BrandKit.objects.for_tenant(tenant).first()
    if brandkit is None or not brandkit.logo:
        return None

    logo_url = str(brandkit.logo.url)
    if logo_url.startswith("/"):
        shop_domain = tenant.get_shop_domain()
        if not shop_domain:
            return None
        logo_url = f"{host_url(shop_domain)}{logo_url}"
    if logo_url not in html_body:
        return None

    try:
        brandkit.logo.open("rb")
        content = brandkit.logo.read()
    except (OSError, ValueError):
        logger.exception(
            "email_inline_tenant_logo_unreadable",
            tenant_id=tenant.pk,
            logo_name=brandkit.logo.name,
        )
        return None
    finally:
        brandkit.logo.close()
    return logo_url, Path(brandkit.logo.name).name, content
