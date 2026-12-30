"""Geld op een automatisch of door de klant geannuleerde bestelling meldt zich bij de bakker.

Een onbetaalde webshoporder kan al een betaalde bijbetaling hebben (die activeert de
bestelling niet, BakteamROOD golf A). Vervalt zo'n bestelling (cron of de knop
"Aanpassen" op de open-orderkaart), dan verdween dat geld stil met de annulering
(koude blik should-punten, okt 2026). De bestaande alert "Betaling ontvangen zonder
actieve bestelling" laat de bakker beslissen: terugbetalen of alsnog leveren.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.logging import get_logger

if TYPE_CHECKING:
    from orders.models import Order

logger = get_logger(__name__)


def alert_if_money_on_cancelled(order: Order) -> bool:
    """Maak de alert als er netto (betaald min teruggestort) geld op *order* staat.

    Contract: ``True`` als er een alert is gemaakt of al openstond, anders ``False``.
    Faalveilig: een fout wordt gelogd en geeft ``False``; de annulering zelf is dan al
    gebeurd en mag niet alsnog stuklopen, en een cronrun stopt er niet op.
    """
    from alerts.services import AlertService

    try:
        net_paid = order.amount_paid - order.amount_refunded
        if net_paid <= 0:
            return False
        AlertService.create_payment_without_activation_alert(order, amount=net_paid)
    except Exception:
        logger.exception("alert_money_on_cancelled_failed", order_id=order.pk)
        return False
    return True
