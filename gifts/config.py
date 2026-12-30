"""Omgevingsconfig voor de cadeaucampagne, fail-closed ingelezen door de settings.

Geen Django- of modelimports: ``bakery_backoffice/settings/base.py`` gebruikt dit
vóórdat apps geladen zijn. Ongeldige waarden maken de betreffende instelling leeg
(campagne en gateway dicht) met een melding op stderr; ze laten de rest van de
applicatie niet crashen.
"""

from __future__ import annotations

import json
import sys
from ipaddress import ip_network
from typing import Any


def _warn(name: str, reason: str) -> None:
    print(
        f"STARTUP WARNING: {name} genegeerd ({reason}); cadeauroute blijft dicht.", file=sys.stderr
    )


def json_mapping_env(name: str, raw: str | None) -> dict[str, Any]:
    """Lees een JSON-object uit de omgeving; leeg of ongeldig wordt ``{}``."""
    if raw is None or not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        _warn(name, "geen geldige JSON")
        return {}
    if not isinstance(value, dict):
        _warn(name, "geen JSON-object")
        return {}
    return value


def trusted_proxy_networks_env(name: str, raw: str | None) -> tuple[str, ...]:
    """Kommagescheiden private netwerken; één fout of te breed netwerk = geen vertrouwen."""
    if raw is None or not raw.strip():
        return ()
    networks: list[str] = []
    for part in raw.split(","):
        try:
            network = ip_network(part.strip(), strict=True)
        except ValueError:
            _warn(name, "ongeldig netwerk")
            return ()
        if not network.is_private or network.num_addresses > 256:
            _warn(name, "alleen kleine private netwerken zijn toegestaan")
            return ()
        networks.append(str(network))
    return tuple(networks)
