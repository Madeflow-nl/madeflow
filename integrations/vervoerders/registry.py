"""Welke adapter hoort bij een koppeling (docs/features/verzendkoppeling.md).

Fail-closed: onbekende provider, inactieve koppeling of ``nep`` zonder
``VERVOERDER_NEP_TOEGESTAAN`` geeft een ``VervoerderFout``; nooit een stille
terugval op de NepAdapter (een nep-label in productie is een pakket dat nergens
heen gaat).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.conf import settings

from integrations.vervoerders.base import Vervoerder, VervoerderFout
from integrations.vervoerders.myparcel import MyParcelAdapter
from integrations.vervoerders.nep import NepAdapter


def _nep(_koppeling: Any) -> Vervoerder:
    if not getattr(settings, "VERVOERDER_NEP_TOEGESTAAN", False):
        raise VervoerderFout("De test-vervoerder staat op deze server uit.")
    return NepAdapter()


def _myparcel(koppeling: Any) -> Vervoerder:
    return MyParcelAdapter(getattr(koppeling, "api_key", ""))


_FABRIEKEN: dict[str, Callable[[Any], Vervoerder]] = {"nep": _nep, "myparcel": _myparcel}
_NAMEN = {"nep": "Test-vervoerder", "myparcel": "MyParcel"}
# Welke setting een provider zichtbaar maakt in de koppelkaart. MyParcel staat uit
# tot de echte test met een MyParcel-account gedaan is (COMMIT_22 stap 8).
_ZICHTBAAR_ALS = {"nep": "VERVOERDER_NEP_TOEGESTAAN", "myparcel": "VERVOERDER_MYPARCEL_ZICHTBAAR"}


def beschikbare_providers() -> list[tuple[str, str]]:
    """Providers die op deze server gekoppeld mogen worden (zie ``_ZICHTBAAR_ALS``)."""
    return [
        (provider, _NAMEN.get(provider, provider))
        for provider in _FABRIEKEN
        if getattr(settings, _ZICHTBAAR_ALS[provider], False)
    ]


def adapter_voor(koppeling: Any) -> Vervoerder:
    """Adapter voor een ``VervoerderKoppeling`` (provider + is_active)."""
    if not getattr(koppeling, "is_active", False):
        raise VervoerderFout("De verzendkoppeling staat uit.")
    fabriek = _FABRIEKEN.get(getattr(koppeling, "provider", ""))
    if fabriek is None:
        raise VervoerderFout("Onbekende vervoerder.")
    return fabriek(koppeling)
