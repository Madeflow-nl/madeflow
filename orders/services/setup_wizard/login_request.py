"""Vraag je boekhouder om een login voor de koppeling (V4, keuze eigenaar 3 dec 2026).

De mail van de bakkerij noemt wat de login moet kunnen; de stekker levert de eisen. Geen link naar
MadeFlow en geen code: de login komt van de boekhouder, koppelen doet de eigenaar.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from core.services.activity_log import log_activity
from orders.services.setup_wizard.contract import LoginHelp, LoginHelpPlug
from orders.services.setup_wizard.flow import WizardState, wizard_state
from orders.services.setup_wizard.registry import info_for, plug_for

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


class NoLoginToAsk(Exception):
    """Dit pakket stelt geen eisen aan de login, of er is nog geen pakket: niets verstuurd."""


def login_help(state: WizardState) -> LoginHelp | None:
    plug = plug_for(state.package) if state.package else None
    return plug.login_help() if isinstance(plug, LoginHelpPlug) else None


def send_login_request(
    *,
    tenant: Tenant,
    email: str,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> bool:
    """Mail de boekhouder welke login nodig is. ``True`` als de mail is verstuurd."""
    state = wizard_state(tenant)
    uitleg = login_help(state)
    if uitleg is None or not uitleg.requirements:
        raise NoLoginToAsk("Voor dit pakket is geen aparte login nodig; er is niets verstuurd.")
    sent = _send_mail(tenant, email.strip(), info_for(state.package).title, uitleg)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="accountant_login_requested",
        target_type="tenant",
        target_id=tenant.pk,
        target_label="Boekhoudwizard: boekhouder om een login gevraagd",
        request=request,
    )
    return sent


def _send_mail(tenant: Tenant, email: str, package: str, uitleg: LoginHelp) -> bool:
    from branding.models import BrandKit
    from notifications.context import _build_brand_context
    from notifications.services import send_email
    from notifications.services.communication_context import context_voor_queue

    subject = f"{tenant.name} vraagt je om een login voor {package}"
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "subject": subject,
            "preheader": subject,
            "package": package,
            "requirements": uitleg.requirements,
        }
    )
    return send_email(
        template_name="emails/accountant_login_request.html",
        context=context,
        recipient_email=email,
        subject=subject,
        tenant=tenant,
        email_type="accountant_login_request",
        communication_context=context_voor_queue(
            tenant=tenant,
            event_key=f"accountant-login:{tenant.pk}:{uuid4().hex}",
            recipient=email,
        ),
    )
