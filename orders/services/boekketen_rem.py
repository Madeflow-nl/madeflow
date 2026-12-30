"""De rem op nieuwe boekregels tijdens de SnelStart-certificering (tot en met 21 dec 2026).

SnelStart meet aanroepen en fouten op SnelStart Test. Nieuwe soorten boekregels uit de kassa
(verschuivingen bij teruggeven en bijbetalen, een factuur via de dagomzet, een ontvangst bij
"factuur betalen") mogen daar niets aan veranderen. Daarom doen ze niets bij een bakkerij
met een SnelStart-koppeling, tot ``SNELSTART_BEVROREN_TOT`` voorbij is. Daarna valt de rem
vanzelf weg; de instelling kan dan weg.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from django.conf import settings
from django.utils import timezone

if TYPE_CHECKING:
    from core.models import Tenant

STANDAARD_TOT = date(2026, 12, 21)


def nieuwe_boekregels_aan(tenant: Tenant, *, vandaag: date | None = None) -> bool:
    """Mogen de nieuwe boekregels voor deze bakkerij ontstaan? Nee bij SnelStart tot de datum."""
    from orders.models import AccountingConfig

    tot: date = getattr(settings, "SNELSTART_BEVROREN_TOT", STANDAARD_TOT)
    if (vandaag or timezone.localdate()) > tot:
        return True
    return not AccountingConfig.objects.filter(tenant=tenant, provider="snelstart").exists()


def factuurroute_aan(tenant: Tenant) -> bool:
    """Kopiebon via de dagomzet: per bakkerij aan, en niet bij SnelStart tijdens de
    certificering."""
    return bool(getattr(tenant, "factuurroute_aan", False)) and nieuwe_boekregels_aan(tenant)


def factuur_betalen_aan(tenant: Tenant) -> bool:
    """Factuur betalen aan de kassa: losse optie per bakkerij, niet bij SnelStart tijdens de
    certificering."""
    return bool(getattr(tenant, "factuur_betalen_aan", False)) and nieuwe_boekregels_aan(tenant)
