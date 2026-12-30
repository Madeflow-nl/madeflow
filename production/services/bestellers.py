"""Wie heeft dit product op deze productiedag besteld (uitklap in de dag-quickview).

Dezelfde scope als de productiematrix (``relevant_production_order_lines``, op
``order.production_date``), zodat de som van de lijst altijd gelijk is aan
besteld plus intern in de rij. Een interne bestelling staat erin onder de naam
van haar eigen verkooppunt, niet onder de systeemklant. Bewust NIET
de scope van het bestellingenoverzicht-PDF (die telt op afhaaldag en kent andere
statussen).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db.models import Sum

from core.constants import STATUS_LABELS
from orders.models import OrderCreatedVia
from production.services.order_scope import relevant_production_order_lines

if TYPE_CHECKING:
    from datetime import date

    from core.models import Tenant
    from products.models import Product


@dataclass(frozen=True)
class Besteller:
    """Een order met dit product: genoeg om de order in het orderpaneel te openen."""

    order_id: int
    order_number: str
    klant: str
    aantal: int
    status: str
    status_label: str
    # Bestelling voor een eigen verkooppunt; ``klant`` is dan de puntnaam.
    intern: bool = False


def bestellers_voor(tenant: Tenant, product: Product, productiedag: date) -> list[Besteller]:
    """De orders van *tenant* met *product* op matrix-dag *productiedag*.

    Contract:
    * Sleutel is het eigen ``product_id`` van de regel: een variant heeft zijn
      eigen lijst, net als zijn eigen rij in de matrix.
    * Som van ``aantal`` == besteld + intern in de matrix voor dit product en
      deze dag; meerdere regels van dezelfde order tellen samen.
    * Een interne bestelling heet naar haar punt (``order.pickup_location``).
    * Split-parents, geannuleerde orders, open-tafel-orders en uitgesloten
      producten vallen eruit (de matrix-scope).
    * Gesorteerd op klantnaam (bedrijfsnaam als die er is), dan ordernummer.
    * Een query.
    """
    rijen = (
        relevant_production_order_lines(tenant=tenant, date_from=productiedag, date_to=productiedag)
        .filter(product=product)
        .order_by()  # geen default-ordering in de GROUP BY: een rij per order
        .values(
            "order_id",
            "order__order_number",
            "order__customer__name",
            "order__customer__company_name",
            "order__status",
            "order__created_via",
            "order__pickup_location__name",
        )
        .annotate(aantal=Sum("quantity"))
    )
    bestellers = [
        Besteller(
            order_id=rij["order_id"],
            order_number=rij["order__order_number"] or "",
            klant=_naam(rij),
            aantal=rij["aantal"] or 0,
            status=rij["order__status"],
            status_label=STATUS_LABELS.get(rij["order__status"], rij["order__status"]),
            intern=rij["order__created_via"] == OrderCreatedVia.INTERN,
        )
        for rij in rijen
    ]
    return sorted(bestellers, key=lambda b: (b.klant.lower(), b.order_number))


def _naam(rij: dict[str, Any]) -> str:
    if rij["order__created_via"] == OrderCreatedVia.INTERN:
        return rij["order__pickup_location__name"] or ""
    return rij["order__customer__company_name"] or rij["order__customer__name"] or ""
