"""Een pagina bijwerken: de ene schrijver voor het scherm en de agent-ingang (ADR-0002, ADR-0019).

Uit ``pages/views_settings.py`` gehaald zodat de AI-assistent geen tweede pad bouwt. Regels:
een systeempagina houdt zijn slug en zijn dynamische inhoud; "assortiment" blijft actief; een
nieuwe slug moet uniek zijn binnen de tenant; inhoud gaat door ``sanitize_html``.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.http import HttpRequest
from django.utils.translation import gettext as _

from core.models import Tenant
from core.sanitize import sanitize_html
from core.services.activity_log import log_activity
from pages.models import Page


class PaginaFout(ValueError):
    """De pagina kan niet zo worden bijgewerkt; de melding is voor de bakker."""


def werk_pagina_bij(
    tenant: Tenant,
    page_id: int,
    velden: dict[str, Any],
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> Page:
    """Werk pagina ``page_id`` van ``tenant`` bij met ``velden`` (alle velden van het formulier)."""
    page: Page | None = Page.objects.filter(pk=page_id, tenant=tenant).first()
    if page is None:
        raise PaginaFout(_("Pagina niet gevonden."))

    page.title = velden["title"].strip()
    if not page.is_system:
        nieuwe_slug = (velden.get("slug") or page.slug).strip().lower()
        if nieuwe_slug != page.slug:
            if Page.objects.filter(tenant=tenant, slug=nieuwe_slug).exclude(pk=page.pk).exists():
                raise PaginaFout(
                    _('Er bestaat al een pagina met slug "%(slug)s".') % {"slug": nieuwe_slug}
                )
            page.slug = nieuwe_slug
    page.meta_description = velden["meta_description"].strip()
    page.show_in_nav = velden["show_in_nav"]
    # Een systeempagina wist dit veld zelf bij het opslaan.
    page.external_url = velden["external_url"]
    if not (page.is_system and page.slug == "assortiment"):
        page.is_active = velden["is_active"]
    if not page.is_system and page.page_type == Page.TYPE_CONTENT:
        page.content = sanitize_html(velden.get("content", ""))
    page.save()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="page_updated",
        target_type="page",
        target_id=page.pk,
        target_label=page.title,
        request=request,
    )
    return page


def huidige_velden(page: Page) -> dict[str, Any]:
    """De bewerkbare velden zoals ze nu zijn; basis voor een gedeeltelijke wijziging."""
    return {
        "title": page.title,
        "slug": page.slug,
        "meta_description": page.meta_description,
        "show_in_nav": page.show_in_nav,
        "external_url": page.external_url,
        "is_active": page.is_active,
        "content": page.content,
    }
