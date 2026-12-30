"""Service worker voor backoffice offline lezen.

Het script staat op ``/offline-sw.js`` zodat zijn bereik de hele backoffice-host is.
Op de kassa-host (``kassa.urls``) geldt ``offline_kassa_enabled`` en bewaart het script
de kassa-shell en de productkiezer; elders ``offline_lezen_enabled``.
De inhoud volgt de feature gate van de tenant:

- gate aan: het werkende script (netwerk eerst, bewaarde kopie als het netwerk wegvalt);
- gate uit, geen tenant of uitgelogd: een opruimscript dat de bewaarde kopie wist en zichzelf
  afmeldt. Zo verdwijnt de kopie ook van apparaten die eerder offline lezen hadden.

Het script bevat geen klantgegevens; het is dezelfde code voor iedereen binnen de tenant.
Zie docs/features/backoffice-offline-lezen.md.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET

# Ophogen bij elke wijziging van het werkende script: de browser vergelijkt de bytes
# en een nieuwe versie wist de caches van de vorige. De release (VERSION) zit er ook in,
# zodat elke release een verse kopie van shell en statische bestanden geeft.
OFFLINE_SW_VERSIE = "4"


def _release() -> str:
    try:
        return (Path(settings.BASE_DIR) / "VERSION").read_text().strip()
    except OSError:
        return "0"


def offline_sw_versie() -> str:
    return f"{OFFLINE_SW_VERSIE}-{_release()}"


def is_kassa_host(request: HttpRequest) -> bool:
    return getattr(request, "urlconf", None) == "kassa.urls"


def offline_lezen_aan(request: HttpRequest) -> bool:
    """Fail-closed: zonder tenant, gate of ingelogde gebruiker is offline lezen uit.

    Uitgelogd krijgt de browser het opruimscript, zodat een update-check na het
    uitloggen de bewaarde kopie wist.
    """
    tenant = getattr(request, "tenant", None)
    user = getattr(request, "user", None)
    if not (tenant and user and user.is_authenticated):
        return False
    if is_kassa_host(request):
        return bool(tenant.offline_kassa_enabled)
    return bool(tenant.offline_lezen_enabled)


@require_GET
def offline_service_worker(request: HttpRequest) -> HttpResponse:
    # audit: geen gebruikersactie - de browser haalt dit script zelf op, zonder invoer
    if offline_lezen_aan(request):
        body = render_to_string(
            "backoffice/offline/sw.js",
            {"versie": offline_sw_versie(), "kassa": is_kassa_host(request)},
            request=request,
        )
    else:
        body = render_to_string("backoffice/offline/sw_opruimen.js", request=request)
    response = HttpResponse(body, content_type="application/javascript; charset=utf-8")
    # Nooit uit de HTTP-cache: een uitgezette gate moet bij het volgende bezoek gelden.
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response
