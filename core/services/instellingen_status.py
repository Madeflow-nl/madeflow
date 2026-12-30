"""Wat een nieuwe bakkerij nog moet inrichten (PLAN_BACKOFFICE_OPRUIMEN COMMIT_17).

Precies vier dingen krijgen een stip "nog niet ingericht" op het instellingen-overzicht
(productowner, 29 nov 2026): zonder deze vier kan een bakkerij niet verkopen. Al het andere is
een keuze en krijgt geen stip.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.utils.translation import gettext_lazy as _

from kassa.models_bonprinter import BonPrinter
from orders.models import PickupLocation

if TYPE_CHECKING:
    from django.utils.functional import Promise

    from core.models import Tenant


@dataclass(frozen=True)
class OpenPunt:
    groep: str  # label van de groep in SETTINGS_SIDEBAR
    tab: str  # slug van de tab waar je het regelt
    tekst: Promise


def open_punten(tenant: Tenant) -> list[OpenPunt]:
    """De punten die nog niet ingericht zijn; hooguit twee queries."""
    punten: list[OpenPunt] = []
    if not (tenant.mollie_api_key or ""):
        punten.append(
            OpenPunt("Betalen & factureren", "betalingen", _("Mollie nog niet gekoppeld"))
        )
    if not BonPrinter.objects.for_tenant(tenant).exists():
        punten.append(OpenPunt("Kassa & printers", "bonprinters", _("Nog geen bonprinter")))
    if not PickupLocation.objects.for_tenant(tenant).exists():
        punten.append(OpenPunt("Bestellen & ophalen", "locaties", _("Nog geen ophaallocatie")))
    if tenant.cutoff_time is None:
        punten.append(OpenPunt("Bestellen & ophalen", "bestelproces", _("Nog geen besteltijden")))
    return punten
