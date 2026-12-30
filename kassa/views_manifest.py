"""De kassa als app: webapp-manifest per zaak (PLAN_KASSA_HANDHELD COMMIT_12, besluit productowner 26 nov 2026).

"Toevoegen aan startscherm" maakt van de kassa een app: eigen icoon, volledig scherm zonder adresbalk,
los in de app-wisselaar. Alleen op de kassa-host (route in ``kassa/urls.py``). Chrome haalt het manifest
zonder cookies op, dus publiek: alleen naam, kleuren en icoon van de zaak van deze host.
"""

from __future__ import annotations

import json

from django.http import Http404, HttpRequest, HttpResponse
from django.templatetags.static import static
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from branding.services.brandkit import get_app_title, get_brandkit, get_color_tokens

# Zonder logo van de zaak: het MadeFlow-icoon (180 px; Chrome wil minstens 144 px om te installeren).
STANDAARD_ICOON = "landing/img/apple-touch-icon.png"


@require_GET
def kassa_manifest(request: HttpRequest) -> HttpResponse:
    # audit: geen gebruikersactie - de browser haalt het manifest zelf op, zonder invoer
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404
    titel = get_app_title(tenant)
    kleuren = get_color_tokens(tenant)
    huisstijl = get_brandkit(tenant)
    icoon = (
        huisstijl.apple_touch_icon.url
        if huisstijl and huisstijl.apple_touch_icon
        else static(STANDAARD_ICOON)
    )
    manifest = {
        "name": _("Kassa - %(naam)s") % {"naam": titel},
        "short_name": _("Kassa"),
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": kleuren.get("background", "#ffffff"),
        "theme_color": kleuren.get("accent", "#526D48"),
        "icons": [{"src": icoon, "sizes": "180x180", "type": "image/png", "purpose": "any"}],
    }
    response = HttpResponse(
        json.dumps(manifest, ensure_ascii=False), content_type="application/manifest+json"
    )
    # Kort cachen: een nieuw logo of nieuwe kleur komt binnen een uur door.
    response["Cache-Control"] = "public, max-age=3600"
    return response
