"""Welke bestellingen horen in de dagomzet, en op welke dag.

Eén bron voor de dagomzet-selectie, de nakomers en de wees-controle, zodat die
drie niet uit elkaar kunnen lopen.

- Online betaald (mollie, bitcoin): op de besteldag, zodra de bestelling in een
  omzetstatus staat.
- Aan de balie (cod, contant, pin): op de dag van afronden.
- Ingevoerd als "niet betaald" of zonder betaalwijze, maar daarna wel betaald
  (pinterminal, QR of betaallink op een bestaande bestelling): op de dag van
  afronden. De betaling is leidend, niet het veld op de bestelling. Zonder deze
  regel viel zulke omzet stil buiten de boekhouding.

Op rekening hoort hier nooit bij: dat loopt via de factuur.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Exists, OuterRef, Q, QuerySet

from core.constants import (
    COUNTER_REVENUE_METHODS,
    ONLINE_REVENUE_METHODS,
    ORDER_STATUS_COMPLETED,
    REVENUE_STATUSES,
    UNSETTLED_PAYMENT_METHODS,
)

PAID_FLAG = "has_paid_order_payment"


def with_paid_flag(orders: QuerySet[Any]) -> QuerySet[Any]:
    """Markeer bestellingen met een betaalde betaling voor de bestelling zelf.

    Een bijbetaling op een wijziging telt niet: die maakt een onbetaalde bestelling
    niet betaald.
    """
    from payments.models import Payment

    paid = Exists(
        Payment.objects.filter(
            order_id=OuterRef("pk"), status="paid", purpose=Payment.PURPOSE_ORDER
        )
    )
    flagged: QuerySet[Any] = orders.annotate(**{PAID_FLAG: paid})
    return flagged


def online_q(**order_date: Any) -> Q:
    """Online betaald: telt op de besteldag."""
    return Q(payment_method__in=ONLINE_REVENUE_METHODS, status__in=REVENUE_STATUSES, **order_date)


def completion_day_q(**completed_at: Any) -> Q:
    """Balie, of achteraf betaald: telt op de dag van afronden.

    Verwacht een queryset die door ``with_paid_flag`` is gehaald.
    """
    counter = Q(payment_method__in=COUNTER_REVENUE_METHODS)
    paid_later = Q(payment_method__in=UNSETTLED_PAYMENT_METHODS, **{PAID_FLAG: True})
    return Q(status=ORDER_STATUS_COMPLETED, **completed_at) & (counter | paid_later)
