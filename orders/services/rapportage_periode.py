"""Welke omzet de rapportage telt: op welke dag, tot wanneer, en wat nog niet betaald is.

De productowner, 15 dec 2026 ("1a 2a 3a"): omzet telt standaard op de **afhaal-/bezorgdag** (de dag dat
het brood de deur uitgaat), met de besteldag als keuze; alles telt mee, betaald of niet, met
apart "waarvan nog niet betaald"; overal excl. btw. Wat al besteld is voor na vandaag is
**prognose**, geen omzet: de cijfers lopen t/m vandaag, het al bestelde staat er los naast.

Toonbank en digitaal hebben geen afhaal- of bezorgdag: daar is de besteldag de dag.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import DateField, QuerySet, Sum
from django.db.models.expressions import Combinable
from django.db.models.functions import Coalesce, TruncDate

if TYPE_CHECKING:
    from core.models import Tenant

DATUM_LEVER = "lever"
DATUM_BESTELD = "besteld"


def datum_keuze(waarde: str | None) -> str:
    """De dagkeuze uit de querystring; alles behalve "besteld" is de afhaal-/bezorgdag."""
    return DATUM_BESTELD if waarde == DATUM_BESTELD else DATUM_LEVER


def rapportdag() -> Combinable:
    """Bezorgdag, anders afhaaldag, anders de besteldag (toonbank, digitaal)."""
    return Coalesce(
        "order__delivery_date",
        "order__pickup_date",
        TruncDate("order__order_date"),
        output_field=DateField(),
    )


def dagveld(datum: str) -> str:
    """Het veld waarop gegroepeerd wordt (na ``op_dag``): de rapportdag of de besteldatum."""
    return "rapportdag" if datum == DATUM_LEVER else "order__order_date"


def op_dag(qs: QuerySet[Any], datum: str, start: date, eind: date) -> QuerySet[Any]:
    """Orderregels waarvan de gekozen dag in [start, eind] valt."""
    if datum == DATUM_LEVER:
        gedag: QuerySet[Any] = qs.annotate(rapportdag=rapportdag())
        return gedag.filter(rapportdag__range=(start, eind))
    return qs.filter(order__order_date__date__range=(start, eind))


def zelfde_punt(start: date, vandaag: date, vorige_start: date, vorige_eind: date) -> date:
    """Het einde van de vorige periode op hetzelfde punt als vandaag in deze periode.

    Halverwege december tegen heel november vergelijken geeft altijd "daling"; dit is
    november t/m de 15e. Nooit voorbij het einde van de vorige periode.
    """
    verstreken = (vandaag - start).days
    return min(vorige_start + timedelta(days=verstreken), vorige_eind)


def nog_niet_betaald(tenant: Tenant, qs: QuerySet[Any]) -> Decimal:
    """Omzet excl. btw van orders die nog niet betaald zijn.

    Betaald = ``Order.is_paid`` (één bron met bestellijst, pakbon en kassa), of de factuur van
    een order op rekening is betaald.
    """
    from orders.models import Order

    per_order = {
        r["order_id"]: r["omzet"] or Decimal("0")
        for r in qs.values("order_id").annotate(omzet=Sum("total_price"))
    }
    if not per_order:
        return Decimal("0")
    open_ = Decimal("0")
    orders = (
        Order.objects.for_tenant(tenant)
        .filter(pk__in=per_order)
        .select_related("invoice")
        .prefetch_related("payments")
    )
    for order in orders:
        factuur_betaald = order.invoice is not None and order.invoice.is_paid
        if not (order.is_paid or factuur_betaald):
            open_ += per_order[order.pk]
    return open_
