"""Wat lopende online reserveringen nu vasthouden, voor de kassategel.

De kassa toont per brood 'N ligt vast voor online, nog M min' en vraagt
'Toch verkopen?' als een verkoop in vastgelegd brood zou happen. De balie mag
altijd doorverkopen; dit is een signaal (zie ``orders/services/picker_query.py``).
Geen lopende vastlegging: één query en een leeg antwoord.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.db.models import Min
from django.utils import timezone

from core.constants import ORDER_STATUS_PENDING
from production.models import OnlineReservering
from production.services.winkelstand import vastgelegd_online, winkelstand

if TYPE_CHECKING:
    from core.models import Tenant


def vast_online_per_product(
    tenant: Tenant, nu: datetime | None = None
) -> dict[int, dict[str, Any]]:
    """Per product: ``aantal`` vastgelegd, ``minuten`` tot de eerste vrijkomt, ``vrij`` zonder die."""
    # audit: geen gebruikersactie - readonly signaal voor de kassategel
    moment = nu or timezone.now()
    lopend = OnlineReservering.objects.filter(
        tenant=tenant, vast_tot__gt=moment, order__status=ORDER_STATUS_PENDING
    )
    eerste = lopend.aggregate(eerste=Min("vast_tot"))["eerste"]
    if eerste is None:
        return {}
    eind_per_product: dict[int, datetime] = {}
    for pk, vast_tot in lopend.values_list("order__lines__product_id", "vast_tot"):
        if pk is not None:
            eind_per_product[pk] = min(vast_tot, eind_per_product.get(pk, vast_tot))
    stand = winkelstand(tenant, timezone.localtime(moment).date(), nu=moment)
    vastgelegd = vastgelegd_online(tenant, timezone.localtime(moment).date(), moment)
    return {
        regel.product_id: {
            "aantal": vastgelegd[regel.product_id],
            "minuten": max(
                1, math.ceil((eind_per_product[regel.product_id] - moment).total_seconds() / 60)
            ),
            "vrij": regel.vrij,
        }
        for regel in stand
        if regel.product_id in vastgelegd and regel.product_id in eind_per_product
    }
