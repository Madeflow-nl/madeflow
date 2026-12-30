"""Gedeelde relevante OrderLine-scope voor productie-overzichten.

De helper is bewust lui: callers voegen hun eigen aggregatie, values en annotaties
toe zonder eerst rijen in Python te laden. Tenant en productiedatumbereik zijn
verplicht, zodat een vergeten context nooit een brede queryset oplevert.
"""

from __future__ import annotations

from datetime import date

from django.db.models import QuerySet

from core.constants import PRODUCTION_OVERVIEW_STATUSES
from core.models import Tenant
from orders.models import OrderLine


def relevant_production_order_lines(
    *,
    tenant: Tenant,
    date_from: date,
    date_to: date,
) -> QuerySet[OrderLine]:
    """Geef relevante productregels voor één tenant en inclusief datumbereik.

    De scope spiegelt de bestaande productiecontext. Productloze vrije regels en
    inactieve producten worden expliciet uitgesloten: de context kan ze niet in
    zijn actieve productset representeren en ze mogen later dus ook geen distinct
    bestelling toevoegen.

    De queryset wordt hier niet geëvalueerd. Een omgekeerd bereik faalt gesloten
    in plaats van stil een onverwachte query te bouwen.
    """
    if tenant is None:
        raise ValueError("tenant is verplicht")
    if date_from > date_to:
        raise ValueError("date_from moet op of vóór date_to liggen")

    return (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__production_date__range=(date_from, date_to),
            order__status__in=PRODUCTION_OVERVIEW_STATUSES,
            product__isnull=False,
            product__is_active=True,
        )
        .exclude(product__exclude_from_production=True)
        .exclude(product__is_shipping_fee=True)
        .exclude(order__at_open_table=True)
        .exclude(order__is_split_parent=True)
    )
