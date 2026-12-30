"""Een verhuisde winkel stuurt elke link door naar dezelfde plek in de nieuwe webshop.

Plan: (intern plan) De kaart (``Tenant.verhuis_kaart``) maakt
``copy_tenant_content --samenvoegen``: ``/product/<oud>/`` naar ``/product/<nieuw>/`` en
``categorie:<oude-slug>`` naar de nieuwe slug. Het doel komt altijd uit de tenant, nooit uit de
request (geen open redirect); alleen ``?code=`` (actiecode) gaat mee, gevalideerd.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

# Wat een klant met een lopende bestelling na de verhuizing nog nodig heeft: status, herroepen,
# betalen en betaal-webhooks, afmelden, zijn account en downloads. Plus wat de pagina zelf laadt.
OPEN_NA_VERHUIZING: tuple[str, ...] = (
    "/bestelling/",
    "/herroepen/",
    "/betaal/",
    "/api/",
    "/account/",
    "/branding/",
    "/csp-report/",
    "/static/",
    "/media/",
)
OPEN_EXACT: frozenset[str] = frozenset({"/robots.txt"})

STANDAARD_PAD = "/bestellen/deur/post/"
_CODE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


_PRODUCT = re.compile(r"^/product/(\d+)/$")
_CATEGORIE = re.compile(r"^/assortiment/\?categorie=([-a-zA-Z0-9_]+)$")


def _door_de_postdeur(doel: str) -> str:
    """Een oude WW-link kiest meteen de deur Meel & bakspullen (shop-kies-deur ``post``)."""
    if m := _PRODUCT.match(doel):
        return f"{STANDAARD_PAD}?product={m.group(1)}"
    if m := _CATEGORIE.match(doel):
        return f"{STANDAARD_PAD}?categorie={m.group(1)}"
    return doel


def blijft_open(pad: str) -> bool:
    return pad in OPEN_EXACT or pad.startswith(OPEN_NA_VERHUIZING)


def verhuis_doel(tenant: Any, pad: str, query: Any) -> str:
    """De volledige nieuwe URL voor ``pad`` met ``query`` (een QueryDict of dict)."""
    # audit: geen gebruikersactie - pure afleiding uit de tenant
    basis = str(tenant.verhuisd_naar).rstrip("/")
    kaart: dict[str, str] = tenant.verhuis_kaart or {}
    doel: str | None = kaart.get(pad)
    if doel is None and pad.rstrip("/") in ("", "/assortiment"):
        product = str(query.get("product") or "")
        categorie = str(query.get("categorie") or "")
        if product.isdigit():
            doel = kaart.get(f"/product/{product}/")
        elif categorie:
            doel = kaart.get(f"categorie:{categorie}")
    # Onbekend product of pad: naar de winkel, niet naar een 404.
    uit = _door_de_postdeur(str(doel or STANDAARD_PAD))
    code = str(query.get("code") or "")
    if code and _CODE.match(code):
        uit += ("&" if "?" in uit else "?") + urlencode({"code": code})
    return basis + uit
