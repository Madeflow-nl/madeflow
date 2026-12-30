"""Welke inrichtingsstekker hoort bij een pakketnaam (ADR-0022 regel 5).

Los van ``orders/services/providers/registry.py``: dat register bepaalt het boekpad, dit
alleen de inrichting. Een pakket kan hier staan zonder op de boekafspraak te staan.
Een nieuw pakket is één stekkerbestand (``<pakket>_plug.py``) plus een regel hier.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.apps import apps

from orders.services.setup_wizard.contract import SetupPlug
from orders.services.setup_wizard.exact_plug import ExactPlug
from orders.services.setup_wizard.moneybird_plug import MoneybirdPlug
from orders.services.setup_wizard.snelstart_plug import SnelStartPlug

# Hoe de bakker koppelt: inloggen bij het pakket, of een activatielink vanuit het pakket.
CONNECT_OAUTH = "oauth"
CONNECT_ACTIVATION = "activation"


@dataclass(frozen=True)
class PackageInfo:
    """Wat de bakker in stap 1 en 2 over het pakket te zien krijgt."""

    title: str
    intro: str
    connect: str
    logo_file: str = ""

    @property
    def logo(self) -> str:
        """Pad voor ``{% static %}``; leeg in de open versie: daar zitten de merklogo's niet in."""
        if not self.logo_file or not apps.is_installed("landing"):
            return ""
        return f"landing/site/img/logos/{self.logo_file}"


_PLUGS: dict[str, SetupPlug] = {
    "exact": ExactPlug(),
    "snelstart": SnelStartPlug(),
    "moneybird": MoneybirdPlug(),
}


_INFO: dict[str, PackageInfo] = {
    "exact": PackageInfo(
        "Exact Online",
        "Koppelen met je Exact-login. Werkt ook als je boekhouder de administratie beheert.",
        CONNECT_OAUTH,
        "exact.png",
    ),
    "moneybird": PackageInfo(
        "Moneybird",
        "Koppelen met je Moneybird-login. Dagboeken kiezen hoeft niet.",
        CONNECT_OAUTH,
        "moneybird.png",
    ),
    "snelstart": PackageInfo(
        "SnelStart",
        "Koppelen vanuit SnelStart met een activatielink.",
        CONNECT_ACTIVATION,
        "snelstart.png",
    ),
}


class UnknownSetupPackage(Exception):
    """Voor dit pakket is er geen inrichtingsstekker. Fail-closed: geen lege wizard."""


def packages() -> tuple[str, ...]:
    """De pakketnamen waarvoor de wizard een stekker heeft."""
    return tuple(_PLUGS)


def plug_for(name: str | None) -> SetupPlug:
    """De stekker voor dit pakket; onbekend of leeg geeft ``UnknownSetupPackage``."""
    try:
        return _PLUGS[str(name or "")]
    except KeyError:
        raise UnknownSetupPackage(f"Geen inrichtingsstekker voor pakket '{name}'") from None


def info_for(name: str) -> PackageInfo:
    """Titel, uitleg en koppelwijze van het pakket; onbekend geeft ``UnknownSetupPackage``."""
    plug_for(name)
    try:
        return _INFO[name]
    except KeyError:
        raise UnknownSetupPackage(f"Geen pakketinformatie voor '{name}'") from None
