"""Voltooi-herinnering: tel bestellingen die klaar staan terwijl hun dag voorbij is.

Een bestelling op "klaar voor afhaal" of "klaar voor verzending" waarvan de afhaal- of
bezorgdag voorbij is, is vermoedelijk opgehaald of verzonden maar nog niet afgerond.
Dan blijft er iets liggen: contante omzet komt pas bij ``completed`` in de boeken (zie
``daily_revenue.py`` Fix 3) en een bestelling op rekening komt pas als ``completed`` op
een factuur (``Order.objects.billable``). De productowner, 20 dec 2026: "de dag erna een melding",
voor elke betaalwijze. Deze service telt precies die orders; er verandert niets aan de
status of factuur, het maakt ze alleen zichtbaar.

De filter-``Q`` staat op EXACT EEN plek (``overdue_cod_q``) en wordt gedeeld door de
teller, de bestellijst-filterchip (COMMIT_5), de in-app alert en de digest (COMMIT_6),
zodat de drie surfaces nooit uit elkaar lopen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Count, Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.constants import READY_STATUSES
from core.services.tenant_filters import LIVE_FK
from orders.models import Order

if TYPE_CHECKING:
    from datetime import date
    from typing import Any

    from django.db.models import QuerySet

    from core.models import Tenant


def overdue_cod_q(today: date) -> Q:
    """Filter-``Q`` voor orders die klaar staan maar waarvan de dag voorbij is.

    De naam is historisch (eerst alleen contant); sinds 20 dec 2026 telt elke
    betaalwijze en ook "klaar voor verzending". Vereist dat de queryset
    ``effective_date`` geannoteerd heeft (``Coalesce(pickup_date, delivery_date)``);
    zie ``annotate_effective_date``.
    """
    # Een interne bestelling (eigen verkooppunt) wordt niet "opgehaald"; een
    # split-parent houdt zijn status terwijl zijn kinderen op pad gaan.
    # Een pakket met een label via de vervoerderkoppeling (heen-zending) telt
    # voorlopig niet: daar wacht de bestelling op de bezorgscan en hoe dat moet
    # werken is nog open (productowner, 20 dec 2026; keuze ingevuld door de manager).
    return (
        Q(
            status__in=READY_STATUSES,
            effective_date__lt=today,
        )
        & ~Q(created_via="intern")
        & ~Q(is_split_parent=True)
        & ~Q(zendingen__richting="heen")
    )


def annotate_effective_date(qs: QuerySet[Order]) -> QuerySet[Order]:
    """Annoteer ``effective_date = Coalesce(pickup_date, delivery_date)`` op een qs."""
    return qs.annotate(effective_date=Coalesce("pickup_date", "delivery_date"))


def overdue_cod_orders(qs: QuerySet[Order], *, today: date | None = None) -> QuerySet[Order]:
    """Filter een (effective_date-geannoteerde) order-qs op de blijvers (klaar, dag voorbij)."""
    if today is None:
        today = timezone.localdate()
    return qs.filter(overdue_cod_q(today))


def count_for_tenant(tenant: Tenant, *, today: date | None = None) -> int:
    """Aantal blijvers (klaar, dag voorbij) voor een tenant (tenant-gescoopt)."""
    qs = annotate_effective_date(Order.objects.for_tenant(tenant))
    return overdue_cod_orders(qs, today=today).count()


def overdue_counts_by_live_tenant(*, today: date | None = None) -> list[dict[str, Any]]:
    """Aantal blijvers (klaar, dag voorbij) per LIVE-tenant (operator-digest).

    Eén bounded LIVE_FK-aggregatie (geen per-tenant loop). Alleen tenants met
    minstens een wachtende order komen terug. Rijen: ``tenant_id``, ``tenant__name``,
    ``count``.
    """
    # tenant-unscoped: operator-digest over alle LIVE-tenants (ADR-0008)
    qs = annotate_effective_date(Order.objects.filter(LIVE_FK))
    return list(
        overdue_cod_orders(qs, today=today)
        .values("tenant_id", "tenant__name")
        .annotate(count=Count("id"))
    )
