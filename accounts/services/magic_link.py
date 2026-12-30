"""Magic-link login: stuur een klant een e-mail-inloglink (naast wachtwoord).

De consume-kant (`magic_login`-view, 15 min, scope "magic") staat in
`accounts/views/tokens.py`. Deze service is de verstuur-kant: zoek een actief
account binnen de tenant en mail de inloglink. Geen account-enumeratie: bij een
onbekend e-mailadres gebeurt er stil niets (de view toont altijd dezelfde
"check je mail"-respons).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from django.http import HttpRequest
from django.utils import translation
from django.utils.translation import gettext

from accounts.models import CustomerAccount
from branding.models import BrandKit
from core.services.activity_log import log_activity
from core.services.host_urls import host_url
from notifications.context._brand import _build_brand_context
from notifications.services import send_email

if TYPE_CHECKING:
    from core.models import Tenant

logger = logging.getLogger(__name__)


def _absolute_brand_image_url(image: Any, tenant: Tenant) -> str:
    """Absolute https-URL voor een brandkit-afbeelding (e-mail kan geen /media-pad tonen).

    Geeft "" terug als er geen afbeelding is. Zelfde patroon als `logo_url` in
    `_build_brand_context`.
    """
    if not image:
        return ""
    url = str(image.url)
    domain = tenant.get_shop_domain()
    if url.startswith("/") and domain:
        return f"{host_url(domain)}{url}"
    return url


def send_magic_link(tenant: Tenant, email: str, request: HttpRequest | None = None) -> None:
    """Stuur een inloglink naar `email` als er een actief account bij de tenant is.

    Waarheids-contract: stuurt hoogstens één mail, en alleen als er een actief
    CustomerAccount met dit e-mailadres binnen `tenant` bestaat. Bij een onbekend
    of inactief account: geen mail, geen exception, geen zichtbaar verschil
    (anti-enumeratie). Geeft niets terug; de caller toont altijd dezelfde respons.
    """
    account = (
        CustomerAccount.objects.filter(
            tenant=tenant,
            is_active=True,
            user__username=email,
        )
        .select_related("user", "customer", "tenant")
        .first()
    )
    if account is None:
        return  # Onbekend/inactief: stil niets (geen enumeratie).

    recipient = account.user.email or account.customer.email
    if not recipient:
        logger.warning("magic_link: account %s heeft geen e-mailadres", account.pk)
        return

    # Lazy import: accounts.views -> shop_auth -> deze service zou anders circulair zijn
    # (zelfde patroon als accounts/services/__init__.py voor make_shop_auto_login_token).
    from accounts.views.tokens import make_magic_login_token

    token = make_magic_login_token(account.user_id)
    magic_url = f"{tenant.get_shop_url()}/account/inloglink/{token}/"

    from accounts.services import account_mail_context
    from notifications.email_queue.render_language import presentatietaal

    # In de taal van de klant, niet van het request (COMMIT_77); ook onderwerp en aanhef (77T025).
    mailcontext = account_mail_context(account, "magic-link", recipient)
    taal = mailcontext.language if mailcontext is not None else None
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit)
    full_name = account.customer.name or ""
    voornaam = full_name.split()[0] if full_name else ""
    with presentatietaal(taal) if taal else translation.override("nl"):
        teksten = {
            "subject": gettext("Je inloglink voor %(naam)s") % {"naam": tenant.name},
            "preheader": gettext("Klik om in te loggen - de link is 15 minuten geldig."),
            "aanhef": (
                gettext("Hoi %(naam)s,") % {"naam": voornaam} if voornaam else gettext("Hoi,")
            ),
        }
    context.update(
        {
            **teksten,
            "voornaam": voornaam,
            "bakkerij_naam": tenant.name,
            "magic_url": magic_url,
            # Sfeerfoto zoals op de datum/locatie-pagina: welcome_image, fallback
            # about_image. Absolute URL voor e-mail (zelfde patroon als het logo).
            "welcome_image_url": _absolute_brand_image_url(
                brandkit.welcome_image or brandkit.about_image, tenant
            ),
        }
    )

    send_email(
        template_name="notifications/magic_link_login.html",
        context=context,
        recipient_email=recipient,
        tenant=tenant,
        email_type="magic_link_login",
        communication_context=mailcontext,
    )

    log_activity(
        tenant=tenant,
        actor=account.user,
        action="magic_link_aangevraagd",
        target_type="customeraccount",
        target_id=account.pk,
        target_label=recipient,
        request=request,
    )
