"""Renderer: melding aan de bakker over wat het teruglezen uit het boekhoudpakket vond."""

from __future__ import annotations

from typing import Any


def render_boekhouding_terugles_bakker(
    tenant_id: int, context_ids: dict[str, Any]
) -> tuple[str, str, str, str]:
    """Onderwerp, html, platte tekst en afzender."""
    from django.template.loader import render_to_string
    from django.urls import reverse

    from core.models import Tenant
    from notifications.context.boekhouding_terugles import build_boekhouding_terugles_context
    from notifications.exceptions import MailgunPermanent
    from notifications.services import _get_from_email, html_to_plain_text

    tenant = Tenant.objects.filter(pk=tenant_id).first()
    if tenant is None:
        raise MailgunPermanent(f"boekhouding_terugles_bakker: tenant {tenant_id} niet gevonden")
    path = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
    link = tenant.get_backoffice_url().rstrip("/") + path
    context = build_boekhouding_terugles_context(context_ids, link)
    html_body = render_to_string("emails/boekhouding_terugles_bakker.html", context)
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(tenant),
    )
