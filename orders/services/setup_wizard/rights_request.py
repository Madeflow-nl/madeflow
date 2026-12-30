"""Stuur de boekhouder de vraag om ontbrekende rechten (opmerking eigenaar 2 dec 2026).

Bij ontbrekende rechten weet de eigenaar vaak niet wat hij moet vragen. Deze mail van de bakkerij
noemt de rechten uit de laatste controle (geen nieuwe aanroep naar het pakket) en waar ze staan;
daarna klikt de eigenaar op Opnieuw controleren. Alleen de eigenaar verstuurt; de wizard kent geen
pakketnaam, de stekker levert de rechten (``RightsPlug``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from core.services.activity_log import log_activity
from orders.services.setup_wizard.contract import RightsPlug
from orders.services.setup_wizard.flow import wizard_state
from orders.services.setup_wizard.registry import plug_for

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

    Actor = AbstractBaseUser | AnonymousUser | None


class NothingToAsk(Exception):
    """Er ontbreken geen rechten (of er is geen koppeling): niets te vragen, niets verstuurd."""


def missing_rights(tenant: Tenant) -> tuple[str, tuple[str, ...]]:
    """``(pakketnaam, ontbrekende rechten)`` uit de laatste controle; leeg als er niets mist."""
    state = wizard_state(tenant)
    plug = plug_for(state.package) if state.package else None
    if not state.connected or not isinstance(plug, RightsPlug):
        return "", ()
    report = plug.rights(state.config)
    if report is None or report.error:
        return "", ()
    return state.config.get_provider_display(), report.missing


def send_rights_request(
    *, tenant: Tenant, email: str, actor: Actor, request: HttpRequest | None = None
) -> bool:
    """Mail de boekhouder welke rechten ontbreken. ``True`` als de mail is verstuurd."""
    package, missing = missing_rights(tenant)
    if not missing:
        raise NothingToAsk("Er ontbreken geen rechten; er is niets verstuurd.")
    sent = _send_mail(tenant, email.strip(), package, missing)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="accountant_rights_requested",
        target_type="tenant",
        target_id=tenant.pk,
        target_label=f"Boekhoudwizard: {len(missing)} ontbrekende rechten gevraagd",
        request=request,
    )
    return sent


def _send_mail(tenant: Tenant, email: str, package: str, missing: tuple[str, ...]) -> bool:
    """Mail van de bakkerij zelf (huisstijl, afzender van de bakkerij), zoals de uitnodiging."""
    from branding.models import BrandKit
    from notifications.context import _build_brand_context
    from notifications.services import send_email
    from notifications.services.communication_context import context_voor_queue

    subject = f"{tenant.name} vraagt je rechten te zetten in {package}"
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {"subject": subject, "preheader": subject, "package": package, "missing": missing}
    )
    return send_email(
        template_name="emails/accountant_rights_request.html",
        context=context,
        recipient_email=email,
        subject=subject,
        tenant=tenant,
        email_type="accountant_rights_request",
        communication_context=context_voor_queue(
            tenant=tenant,
            event_key=f"accountant-rights:{tenant.pk}:{uuid4().hex}",
            recipient=email,
        ),
    )
