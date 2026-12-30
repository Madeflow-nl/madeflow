"""Beheerpaden alleen via de tailnet-ingang (hardening na de koude audit, 11 dec 2026, punt 3).

``/admin/`` en ``/platform/`` zijn cross-tenant superuser-schermen. Via de publieke ingang
(Cloudflare-tunnel -> Caddy :80) bestaan ze niet: Caddy geeft daar al een 404 en haalt de
ingang-header weg. Deze middleware is de tweede laag: zonder de geheime header die alleen de
beheeringang (Caddy :81, gebonden aan loopback en via ``tailscale serve`` alleen in het tailnet)
meestuurt, antwoordt Django ook 404. Fail-closed: staat het slot aan en is er geen token, dan
is de admin via HTTP helemaal dicht (``docker exec ... manage.py`` blijft werken).

Contract en uitrol: ``docs/features/beheer-via-tailnet.md``.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse, HttpResponseNotFound

BEHEER_PREFIXEN = ("/admin", "/platform")
INGANG_HEADER = "HTTP_X_BEHEER_INGANG"


def is_beheerpad(pad: str) -> bool:
    """``/admin``, ``/admin/...``, ``/platform``, ``/platform/...``; niet ``/administratie/``.

    Hoofdletterongevoelig, net als Caddy's ``path``-matcher, zodat de twee lagen hetzelfde
    afbakenen (Django's eigen routes zijn hoofdlettergevoelig, dus dit is alleen strenger).
    """
    pad = pad.lower()
    return any(pad == p or pad.startswith(p + "/") for p in BEHEER_PREFIXEN)


def via_beheeringang(request: HttpRequest) -> bool:
    token = getattr(settings, "BEHEER_INGANG_TOKEN", "")
    if not token:
        return False
    meegestuurd = request.META.get(INGANG_HEADER, "")
    return hmac.compare_digest(meegestuurd.encode(), token.encode())


class BeheerIngangMiddleware:
    """404 op de beheerpaden tenzij het verzoek via de tailnet-ingang binnenkwam."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if (
            getattr(settings, "BEHEER_ALLEEN_VIA_INGANG", False)
            and is_beheerpad(request.path)
            and not via_beheeringang(request)
        ):
            return HttpResponseNotFound()
        return self.get_response(request)
