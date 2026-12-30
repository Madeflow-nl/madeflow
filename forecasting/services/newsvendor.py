"""Newsvendor-output: het bak-aantal als service-level-quantiel.

Het optimale bak-aantal is niet het gemiddelde maar een quantiel op de kritieke
fractie CF = marge / (marge + dervingskosten), met restwaarde 0: onder-bakken kost
de gemiste marge, over-bakken kost de kostprijs van het weggegooide. Voor typische
bakkerij-marges (71-90%) valt CF rond 0,8, dus ~P80. Zolang de kostprijs per product
nog niet in het systeem staat, gebruiken we één tenant-brede default (P80); de
per-product-override-haak is aanwezig maar levert nog niets.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Tenant
    from products.models import Product

SERVICE_LEVEL_DEFAULT = 0.80  # tenant-brede bak-fractie (marges 71-90% -> ~P80)
BAND_LOW_QUANTILE = 0.5  # ondergrens van de band (mediaan)
BAND_HIGH_QUANTILE = 0.9  # bovengrens van de band


def critical_fraction(marge: float, dervingskosten: float) -> float:
    """Newsvendor CF = marge / (marge + dervingskosten); restwaarde 0.

    Geklemd op [0, 1]; fail-safe naar de tenant-default als de noemer 0 is (onbekende
    kosten). Voorbeeld: marge 4, dervingskosten 1 -> CF = 0,8 (bak op P80).
    """
    noemer = marge + dervingskosten
    if noemer <= 0:
        return SERVICE_LEVEL_DEFAULT
    return min(1.0, max(0.0, marge / noemer))


def bake_quantile(*, product: Product | None = None, tenant: Tenant | None = None) -> float:
    """De bak-fractie (service-level-quantiel) waarop v2 het bak-aantal legt.

    Override-haak: zodra de kostprijs per product bestaat, kan hier per product de CF
    uit de eigen marge komen (`critical_fraction`). Nu nog leeg -> tenant-brede default
    (P80) voor elk product.
    """
    # Override-punt (nog leeg): geen kostprijs -> geen per-product marge/CF.
    _ = (product, tenant)
    return SERVICE_LEVEL_DEFAULT
