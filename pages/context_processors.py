"""Context processor voor pagina-navigatie."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from pages.models import Page


def page_navigation(request: HttpRequest) -> dict[str, Any]:
    """Maak de navigatie-pagina's beschikbaar in alle templates."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return {"nav_pages": []}

    pages = (
        Page.objects.filter(tenant=tenant, is_active=True, show_in_nav=True)
        .order_by("nav_order", "title")
        .values("id", "title", "slug", "page_type", "is_landing", "is_system", "external_url")
    )
    rijen = list(pages)
    language = getattr(request, "LANGUAGE_CODE", "nl")
    if language != "nl" and rijen:
        from pages.translated_content import vertaal_navigatie

        # Menutitel volgt dezelfde vertaling als de paginakop (COMMIT_43).
        vertaal_navigatie(tenant=tenant, language=language, pages=rijen)
    return {"nav_pages": rijen}
