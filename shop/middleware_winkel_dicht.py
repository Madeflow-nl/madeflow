"""Coming-soon-gate: een dichte winkel stuurt de webshop door naar het eigen domein.

Zie docs/features/winkel-dicht.md. Alleen op webshop-hosts (urlconf ``shop.urls``); backoffice
en kassa merken niets. Fail-closed: alleen de allowlist hieronder blijft open.
"""

from __future__ import annotations

from collections.abc import Callable

from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponsePermanentRedirect,
    HttpResponseRedirect,
)
from django.template.loader import render_to_string

from core.context_processors import brandkit, feature_flags
from core.hostnames import WEBSHOP_URLCONFS
from shop.services.verhuizing import blijft_open, verhuis_doel
from shop.services.winkel_voorbeeld import COOKIE, gate_doel, voorbeeld_geldig

ALTIJD_OPEN: tuple[str, ...] = (
    "/account/mail/afmelden/",
    "/api/payments/",
    "/branding/",
    "/csp-report/",
    "/static/",
    "/media/",
    "/winkel-voorbeeld/",
    "/betaal/",
)
ALTIJD_OPEN_EXACT: frozenset[str] = frozenset({"/robots.txt"})


def winkel_is_dicht(request: HttpRequest) -> bool:
    tenant = getattr(request, "tenant", None)
    return bool(
        tenant is not None
        and getattr(request, "urlconf", None) == "shop.urls"
        and tenant.winkel_dicht
    )


class WinkelDichtMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        tenant = getattr(request, "tenant", None)
        if (
            tenant is not None
            and bool(getattr(tenant, "verhuisd_naar", ""))
            and getattr(request, "urlconf", None) in WEBSHOP_URLCONFS
            and not blijft_open(request.path_info)
        ):
            # Verhuisd (intern plan): elke link blijvend door.
            return HttpResponsePermanentRedirect(
                verhuis_doel(tenant, request.path_info, request.GET)
            )
        if not winkel_is_dicht(request):
            return self.get_response(request)
        pad = request.path_info
        if pad in ALTIJD_OPEN_EXACT or pad.startswith(ALTIJD_OPEN):
            return self.get_response(request)
        tenant = request.tenant  # type: ignore[attr-defined]
        if voorbeeld_geldig(tenant, request.COOKIES.get(COOKIE)):
            return self.get_response(request)
        doel = gate_doel(tenant)
        if doel:
            # Doel alleen uit de tenant, nooit uit de request (geen open redirect).
            return HttpResponseRedirect(doel)
        return HttpResponse(binnenkort_pagina(request), status=503)


def binnenkort_pagina(request: HttpRequest) -> str:
    """De "nog niet open"-pagina in de huisstijl van de tenant.

    Alleen brandkit- en static-context: de auth-middleware heeft nog niet gedraaid, dus geen
    context-processors die ``request.user`` lezen.
    """
    return render_to_string(
        "webshop/winkel_dicht.html", {**brandkit(request), **feature_flags(request)}
    )
