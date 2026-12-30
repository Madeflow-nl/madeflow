"""Retour per post als inleg in de voorraad (docs/features/voorraad-ingekochte-artikelen.md).

Een ontvangen retourregel met "terug in de verkoop" legt ``ontvangen_aantal`` stuks
terug op de plank, naast ``StockProduction``. De orderregel blijft als verkoop
tellen (de orderstatus verandert niet), dus de voorraad komt precies één keer terug.

De rijen hebben dezelfde vorm als de inleg-aggregaten van ``StockProduction``
(``product_id``, ``qty``), zodat ``stock_estimate`` ze met een ``UNION ALL`` in
dezelfde query meeneemt: het query-budget van ``bulk_voorraad_delen`` blijft drie.
Het tijdstip is ``Retour.ontvangen_op``: op de teldag telt alleen wat na de telling
binnenkwam, net als bij ``_inleg_filter``.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from django.db.models import F, Q, Sum, Value
from django.db.models.functions import Coalesce

from orders.models import RetourRegel, RetourStatus

if TYPE_CHECKING:
    from core.models import Tenant

# Statussen waarin een retour binnen is (terugbetalen verandert daar niets aan).
ONTVANGEN_STATUSSEN = (RetourStatus.ONTVANGEN, RetourStatus.TERUGBETAALD)


def retour_venster_filter(
    product_ids: Iterable[int],
    start: date,
    horizon: date,
    teldag: date | None = None,
    geteld_op: datetime | None = None,
) -> Q:
    """Zelfde venster als ``_inleg_filter``, op het ontvangsttijdstip van de retour."""
    ids = list(product_ids)
    venster = Q(retour__ontvangen_op__date__range=(start, horizon))
    if teldag is not None and geteld_op is not None:
        venster |= Q(retour__ontvangen_op__date=teldag, retour__ontvangen_op__gt=geteld_op)
    return Q(orderregel__product_id__in=ids) & venster


def retour_inleg_rijen(tenant: Tenant, filter_q: Q) -> Any:
    """``values(product_id, qty)`` van teruggelegde retourregels binnen ``filter_q``."""
    return (
        RetourRegel.objects.filter(
            filter_q,
            retour__tenant=tenant,
            retour__status__in=ONTVANGEN_STATUSSEN,
            terug_in_verkoop=True,
            ontvangen_aantal__gt=0,
        )
        .order_by()
        .values(product_id=F("orderregel__product_id"))
        .annotate(qty=Coalesce(Sum("ontvangen_aantal"), Value(0)))
    )
