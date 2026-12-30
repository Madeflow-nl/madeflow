"""Template tags for the support menu (WhatsApp + e-mail)."""

from __future__ import annotations

from urllib.parse import quote

from django import template
from django.http import HttpRequest
from django.urls import reverse

from core.services.platform_contact import PlatformContact
from core.services.platform_contact import platform_contact as _platform_contact

register = template.Library()


@register.inclusion_tag("includes/_whatsapp_support.html", takes_context=True)
def whatsapp_support(context: dict[str, object]) -> dict[str, object]:
    """Render the support menu (WhatsApp + e-mail) with pre-filled message.

    Elk kanaal verschijnt alleen als het platformcontact het heeft ingesteld; zonder
    telefoon en zonder supportadres blijft het menu weg.
    """
    contact = _platform_contact()
    if not contact.whatsapp and not contact.support_email:
        return {"render": False}

    request: HttpRequest | None = context.get("request")  # type: ignore[assignment]
    if not request:
        return {"render": False}

    tenant = getattr(request, "tenant", None)
    if not tenant:
        return {"render": False}

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"render": False}

    user_label = (
        getattr(user, "first_name", "").strip()
        or getattr(user, "email", "").strip()
        or getattr(user, "username", "").strip()
        or "onbekend"
    )

    message = (
        f"Hoi, ik ben {user_label} van {tenant.name} ({tenant.slug}). "
        f"Ik zit op {request.path} en heb een vraag over MadeFlow."
    )

    whatsapp_url = (
        f"https://wa.me/{contact.whatsapp}?text={quote(message)}" if contact.whatsapp else ""
    )

    email_subject = f"Vraag over MadeFlow - {tenant.name}"
    email_url = (
        f"mailto:{contact.support_email}?subject={quote(email_subject)}&body={quote(message)}"
        if contact.support_email
        else ""
    )

    return {
        "render": True,
        "whatsapp_url": whatsapp_url,
        "email_url": email_url,
        "support_email": contact.support_email,
        "log_url": reverse("log_support_click"),
        "page_path": request.path,
        "csrf_token": context.get("csrf_token"),
    }


@register.simple_tag
def platform_contact() -> PlatformContact:
    """Platformcontact voor mailfooters: ``{% platform_contact as pc %}``."""
    return _platform_contact()
