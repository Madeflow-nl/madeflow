"""De website op het hoofddomein van een bestelmodule-winkel (shop/urls_website.py).

Wat niet op de website hoort, gaat met een 302 naar hetzelfde pad op bestellen.{domein}. Het doel
komt alleen uit de tenant, nooit uit de request: geen open redirect.
"""

from __future__ import annotations

import re

from django.http import HttpRequest, HttpResponse, HttpResponseRedirect

from pages import views as pages_views
from pages.models import Page

_PAGINA = re.compile(r"(?P<slug>[-a-zA-Z0-9_]+)/")


def website_of_winkel(request: HttpRequest, pad: str = "") -> HttpResponse:
    """Een verhaalpagina toont de website zelf; al het andere hoort bij de winkel."""
    tenant = request.tenant  # type: ignore[attr-defined]
    pagina = _PAGINA.fullmatch(pad)
    # Alleen eigen inhoudspagina's: de systeempagina "assortiment" en winkelpagina's horen op bestellen.
    if (
        pagina
        and Page.objects.filter(
            tenant=tenant, slug=pagina["slug"], page_type=Page.TYPE_CONTENT, is_system=False
        ).exists()
    ):
        return pages_views.page_detail(request, slug=pagina["slug"])
    # get_full_path begint altijd met één "/" achter de host; "//x" blijft een pad op bestellen.
    return HttpResponseRedirect(f"https://bestellen.{tenant.domain}{request.get_full_path()}")
