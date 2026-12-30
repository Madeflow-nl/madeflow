"""Welke schrijfverzoeken een demo-bakkerij toch doorlaat (DemoReadOnlyMiddleware).

Een demo is alleen-lezen, behalve wat een bezoeker moet kunnen proberen: bestellen in de
webshop, afrekenen en tafels in de kassa, en rekenen en proeven bij recepten, en
inloggen met een eigen account plus de tweede factor (een superuser die meekijkt). Per host
(urlconf), zodat een pad op de ene host niet per ongeluk een gelijknamig pad op een
andere host vrijgeeft. Een proef in gebruik nemen, recepten archiveren of verwijderen,
instellingen en de rest blijven dicht.
"""

from __future__ import annotations

import re

_OVERAL = {"/api/demo/send-email/", "/api/orders/"}

_PER_HOST: dict[str, tuple[re.Pattern[str], ...]] = {
    "kassa.urls": (
        re.compile(r"^/api/(checkout|place-order|korting/quote)/$"),
        re.compile(r"^/api/held-cart/(save|discard|resume)/$"),
        re.compile(r"^/api/tables/(open|add|settle|release|cancel|edit-lines)/$"),
    ),
    "bakery_backoffice.urls": (
        # Inloggen met een eigen account (superuser die meekijkt) en de tweede factor:
        # de demo blijft daarna alleen-lezen, want dit slot geldt voor iedereen.
        re.compile(r"^/(login|logout)/$"),
        re.compile(r"^/account/2fa/(instellen|verifieren|herstelcode)/$"),
        re.compile(r"^/account/hercontrole/$"),
        re.compile(r"^/recipes/api/calculate/\d+/$"),
        # Rekenen met wijzigingen zonder op te slaan (rekenblad-voorbeeld, ADR-0027).
        re.compile(r"^/recipes/api/recipes/(\d+/)?rekenblad/voorbeeld/$"),
        re.compile(r"^/recipes/api/recipes/\d+/proeven/$"),
        re.compile(r"^/recipes/api/recipes/\d+/proeven/\d+/(opslaan|weggooien|gevolgen)/$"),
        # g of kg kiezen: een weergavekeuze, geen receptwijziging (koude blik ecee1cee7, L3).
        re.compile(r"^/recipes/api/recipes/\d+/eenheden/$"),
    ),
}


def demo_schrijven_toegestaan(urlconf: str | None, pad: str) -> bool:
    """Mag dit schrijfverzoek op een demo-bakkerij door?"""
    if pad in _OVERAL:
        return True
    return any(p.match(pad) for p in _PER_HOST.get(urlconf or "", ()))
