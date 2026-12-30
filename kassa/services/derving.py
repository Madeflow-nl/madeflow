"""Gedeeld derving-beeld: één cijfer per product, twee bronnen.

Derving heeft twee oorzaken die allebei als derving worden geboekt:
- **oorzaak A**: over aan de toonbank (``kassa.Leftover``, te veel gebakken);
- **oorzaak B**: voorraad-correctie (``production.StockCorrection`` met richting=derving).

Deze aggregatie telt beide op tot de derving per product over een periode, zodat er
één beeld is en geen dubbel spoor. Leest alleen; tenant-gescoopt.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date as date_cls

from django.db.models import Sum

from core.models import Tenant
from kassa.models import Leftover
from production.models import CorrectieRichting, StockCorrection


def derving_per_product(*, tenant: Tenant, van: date_cls, tot: date_cls) -> dict[int, int]:
    """Totale derving (stuks) per product-id over [van, tot], beide bronnen opgeteld."""
    totaal: dict[int, int] = defaultdict(int)

    over = (
        Leftover.objects.filter(tenant=tenant, date__gte=van, date__lte=tot)
        .values("product")
        .annotate(som=Sum("aantal_over"))
    )
    for rij in over:
        totaal[rij["product"]] += int(rij["som"] or 0)

    correcties = (
        StockCorrection.objects.filter(
            tenant=tenant,
            correction_date__gte=van,
            correction_date__lte=tot,
            richting=CorrectieRichting.DERVING,
        )
        .values("product")
        .annotate(som=Sum("verschil"))
    )
    for rij in correcties:
        # verschil is negatief bij derving; het derving-aantal is de absolute waarde.
        totaal[rij["product"]] += abs(int(rij["som"] or 0))

    return dict(totaal)
