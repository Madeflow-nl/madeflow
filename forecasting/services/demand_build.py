"""
MadeFlow-vraag aggregeren naar het `forecasting_demand`-model.

Waarheids-contract: `build_madeflow_demand` is idempotent. Twee keer draaien voor
dezelfde tenant levert exact dezelfde rijen op (geen verdubbeling): de bestaande
madeflow-rijen worden binnen één transactie gewist en herbouwd uit de bron.
De aggregatie is één DB-query per tenant (geen N+1); het segment wordt server-side
via een Case-expressie uit ``Customer.is_business`` afgeleid.
"""

from __future__ import annotations

from datetime import date

from django.db import transaction
from django.db.models import Case, Q, Sum, Value, When

from core.models import Tenant
from forecasting.models import Demand
from orders.models.order_line import OrderLine

# Server-side spiegel van Customer.is_business: zakelijk als company_name gevuld
# is OF de prijscategorie niet "retail" is; onbekend als er geen klant hangt
# (kan bij MadeFlow niet, maar fail-safe meegenomen).
_SEGMENT_EXPR = Case(
    When(order__customer__isnull=True, then=Value(Demand.Segment.ONBEKEND)),
    When(~Q(order__customer__company_name=""), then=Value(Demand.Segment.ZAKELIJK)),
    When(
        ~Q(order__customer__price_category__slug="retail"),
        then=Value(Demand.Segment.ZAKELIJK),
    ),
    default=Value(Demand.Segment.PARTICULIER),
)


def build_madeflow_demand(tenant: Tenant, sinds: date | None = None) -> int:
    """Bouw de MadeFlow-demand-rijen voor `tenant` op. Retourneert het aantal rijen.

    Aggregeert afgeronde orders (``status="completed"``, ``production_date`` gevuld)
    per (dag, segment, product) en zet ze idempotent in ``forecasting_demand``.
    `sinds` beperkt tot ``production_date >= sinds`` (zowel wissen als herbouwen).
    """
    # audit: geen gebruikersactie - interne data-build (nightly/seed), geen UI-actor.
    lines = OrderLine.objects.filter(
        order__tenant=tenant,
        order__status="completed",
        order__production_date__isnull=False,
    )
    if sinds is not None:
        lines = lines.filter(order__production_date__gte=sinds)

    aggregated = (
        lines.annotate(segment=_SEGMENT_EXPR)
        .values("order__production_date", "segment", "product")
        .annotate(qty=Sum("quantity"))
    )

    rows = [
        Demand(
            tenant=tenant,
            date=row["order__production_date"],
            segment=row["segment"],
            product_id=row["product"],
            product_naam="",
            qty=row["qty"],
            source=Demand.Source.MADEFLOW,
        )
        for row in aggregated
    ]

    with transaction.atomic():
        existing = Demand.objects.filter(tenant=tenant, source=Demand.Source.MADEFLOW)
        if sinds is not None:
            existing = existing.filter(date__gte=sinds)
        existing.delete()
        Demand.objects.bulk_create(rows)

    return len(rows)
