"""Een betaling op een bestelling die al in een dagomzet staat: de verdeling bijwerken.

Een online betaalde afhaalbestelling staat op de besteldag in de dagomzet, op Mollie.
Komt er aan de balie iets bij, dan boekt de regelcorrectie dat ook op Mollie, want dat is
op dat moment de enige betaling. Betaalt de klant dat deel daarna contant, met pin of
bitcoin, of in delen, dan moet het verschuiven. Zonder dit stond contant geld als Mollie
in de boeken en zag de kastelling een verschil.

Het verschil is de verdeling van het ordertotaal over de betalingen mét deze betaling,
min die zonder (``_verdeel_over_betalingen``, dezelfde regel als de dagomzet). Ligt de
dagomzet nog niet vast, dan wordt hij herberekend; ligt hij vast, dan komt er een
verschuivingsrij met totaal nul (zie ``contant_teruggave.py``).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from decimal import Decimal
from typing import TYPE_CHECKING

from django.utils import timezone

from orders.models import DailyRevenue
from orders.services.daily_revenue import (
    _betalingen_per_order,
    _verdeel_over_betalingen,
    payment_breakdown_rows,
)

if TYPE_CHECKING:
    from orders.models import Order
    from payments.models import Payment

logger = logging.getLogger(__name__)
_ZERO = Decimal("0.00")


def verschuiving_door(order: Order, payment: Payment) -> dict[str, Decimal]:
    """Per boekgroep wat er verschuift doordat ``payment`` erbij kwam; leeg als niets."""
    met = _betalingen_per_order([order]).get(order.pk, [])
    from orders.services.daily_revenue import boekgroep_van

    zonder = list(met)
    eigen = (boekgroep_van(payment), payment.amount)
    if eigen in zonder:
        zonder.remove(eigen)
    if not zonder or len(zonder) == len(met):
        return {}
    totaal = order.total or _ZERO
    na, voor = _verdeel_over_betalingen(totaal, met), _verdeel_over_betalingen(totaal, zonder)
    verschil: dict[str, Decimal] = defaultdict(Decimal)
    for groep in set(na) | set(voor):
        verschil[groep] = na.get(groep, _ZERO) - voor.get(groep, _ZERO)
    return {groep: bedrag for groep, bedrag in verschil.items() if bedrag != 0}


def boek_bijbetaling(order: Order, payment: Payment) -> DailyRevenue | None:
    """Werk de dagomzet bij na een betaling op een al geboekte of opgebouwde bestelling."""
    # audit: geen gebruikersactie - de betaling zelf is al vastgelegd door de aanroeper
    if order.daily_revenue_id is None:
        return None
    from orders.services.boekketen_rem import nieuwe_boekregels_aan

    if not nieuwe_boekregels_aan(order.tenant):
        return None
    from orders.services.accounting_entries import HOLD_FIXED, HOLD_FREE, hold_daily_revenue
    from orders.services.daily_revenue_correction import _recalculate_daily_revenue_with_orders

    verschil = verschuiving_door(order, payment)
    if not verschil:
        return None
    with hold_daily_revenue(order.daily_revenue_id, order.tenant_id) as hold:
        dr = hold.row
        if dr is None:
            return None
        if hold.state == HOLD_FREE:
            _recalculate_daily_revenue_with_orders(dr)
            return None
        if hold.state != HOLD_FIXED:
            logger.warning("bijbetaling_dagomzet_onbeslist", extra={"order": order.pk})
            return None
        vandaag = timezone.localdate()
        rij: DailyRevenue = DailyRevenue.objects.create(
            tenant=dr.tenant,
            date=vandaag,
            booking_date=vandaag,
            location=dr.location,
            is_correction=True,
            order_count=0,
            category_breakdown=[],
            vat_breakdown=[],
            ledger_vat_breakdown=[],
            payment_breakdown=payment_breakdown_rows(verschil),
        )
        return rij
