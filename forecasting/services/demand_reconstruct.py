"""Echte-vraag-reconstructie uit de kassa-signalen (censored demand, B5).

De verkoop is niet de vraag: op een dag dat je uitverkocht was, stonden er klanten
die niets konden kopen, dus de echte vraag lag hoger dan wat je verkocht (censored).
De kassa vangt dat als nee-verkopen (`kassa.LostSale`, A1). Deze service tilt de
dag-vraag met die nee-verkopen op; een dag met over (`kassa.Leftover`, A2) en geen
nee-verkopen was niet uitverkocht en blijft dus exact (geen ophoging).

Forecasting leest de kassa-modellen alleen (schone afhankelijkheidsrichting). Fail-safe:
geen kassa-data -> lege correctie -> de demand blijft ongewijzigd (B5 is dan een no-op).
"""

from __future__ import annotations

from datetime import date

from core.models import Tenant
from kassa.models import LostSale


def lost_sale_uplift_by_day(tenant: Tenant) -> dict[date, int]:
    """Per dag het aantal nee-verkopen (de censored ophoging). Tenant-gescoopt.

    Leeg als er nog geen `LostSale`-data is; dan is de reconstructie een no-op.
    """
    return {rij.date: rij.count for rij in LostSale.objects.filter(tenant=tenant, count__gt=0)}


def reconstruct_totaal(totaal: dict[date, float], uplift: dict[date, int]) -> dict[date, float]:
    """Corrigeer de dag-totaal-vraag: tel de nee-verkopen erbij (censored ophoging).

    Alleen bestaande dagen worden gecorrigeerd; een uitverkocht-dag hoorde toch al
    verkoop te hebben. Over-dagen zonder nee-verkopen blijven exact (geen ophoging).
    """
    if not uplift:
        return totaal
    return {dag: qty + uplift.get(dag, 0) for dag, qty in totaal.items()}
