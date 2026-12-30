"""Bewaakt hoeveel klant-, order- en betaalpagina's één gebruiker opvraagt.

Ziet het eruit alsof iemand gegevens leegtrekt (meer dan
``BEVEILIGING_BULK_DREMPEL`` geslaagde leesverzoeken in tien minuten), dan drukt
deze middleware de noodknop in: iedereen wordt uitgelogd en de agent-sleutels
gaan op pauze. Exports worden altijd gelogd. De logregels zijn vaste markeringen
die de beveiligingsmelding (deploy/beveiligingsmelding/lees.sh) telt.

Een demo telt niet mee: daar logt elke bezoeker automatisch in, ook een zoekmachine.
Crawlers gaven op 1 dec 2026 een nacht lang exportalarmen, en meer dan 600 pagina's in tien
minuten had de noodknop ingedrukt voor alle zaken op de demo-installatie.

Zie docs/features/beveiligingsmeldingen.md.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse

from accounts.services.noodknop import druk_noodknop

logger = logging.getLogger(__name__)

VENSTER = 600  # seconden
GEVOELIG = ("/customers/", "/orders/", "/klanten/accounts/", "/payments/", "/api/", "/herhalingen/")
UITGEZONDERD = ("/api/v1/agent/", "/api/support-")  # agent heeft eigen logboek en anker
MEETSTAP = 100  # elke zoveel verzoeken een meetregel, om de drempel op echt gebruik te zetten


def _telt_mee(request: HttpRequest, response: HttpResponse) -> bool:
    pad = request.path
    tenant = getattr(request, "tenant", None)
    return (
        not getattr(tenant, "is_demo", False)
        and request.method in ("GET", "HEAD")
        and response.status_code == 200
        and pad.startswith(GEVOELIG)
        and not pad.startswith(UITGEZONDERD)
    )


def _tel(gebruiker_id: int) -> int:
    sleutel = f"bulk-lezen:{gebruiker_id}:{int(time.time() // VENSTER)}"
    if cache.add(sleutel, 1, VENSTER * 2):
        return 1
    try:
        return int(cache.incr(sleutel))
    except ValueError:  # net verlopen tussen add en incr
        cache.add(sleutel, 1, VENSTER * 2)
        return 1


def _registreer(request: HttpRequest, gebruiker_id: int) -> None:
    if "export" in request.path:
        logger.warning("beveiliging_export gebruiker=%d pad=%s", gebruiker_id, request.path)
    aantal = _tel(gebruiker_id)
    if aantal % MEETSTAP == 0:
        logger.info("beveiliging_lees_teller gebruiker=%d n=%d", gebruiker_id, aantal)
    drempel = int(getattr(settings, "BEVEILIGING_BULK_DREMPEL", 0))
    if drempel and aantal == drempel:
        druk_noodknop(f"automatisch: gebruiker {gebruiker_id} las {aantal} pagina's in 10 minuten")


class BulkLezenMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        user: Any = getattr(request, "user", None)
        # Een apparaat (ovenscherm) is wel geauthenticeerd, maar heeft geen gebruikersaccount.
        gebruiker_id = getattr(user, "pk", None)
        if gebruiker_id is not None and user.is_authenticated and _telt_mee(request, response):
            try:
                _registreer(request, int(gebruiker_id))
            except Exception:  # noqa: BLE001 - bewaking mag een pagina nooit laten falen
                logger.exception("beveiliging_bulk_lezen_fout")
        return response
