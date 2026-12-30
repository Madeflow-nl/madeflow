"""Wat er op een factuur al betaald is en wat er nog openstaat.

Een factuur over een bestelling die aan de balie deels betaald is (splitsen, "deels op
rekening") gaat over het hele bedrag, met het betaalde deel eraf. Die twee getallen
komen hier vandaan, zodat PDF, mail, herinnering en betaallink hetzelfde zeggen.

Betaald telt: betaalde betalingen op de bestellingen van de factuur en op de factuur
zelf, min wat daarvan teruggaat (behalve teruggaven op een creditfactuur, die horen bij
die creditfactuur). Een factuur die op betaald staat heeft niets meer open.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db.models import Q

if TYPE_CHECKING:
    from orders.models import Invoice

_ZERO = Decimal("0.00")


@dataclass(frozen=True)
class FactuurSaldo:
    al_betaald: Decimal
    te_betalen: Decimal

    @property
    def deels_betaald(self) -> bool:
        """Er is iets betaald, maar niet alles."""
        return self.al_betaald > 0 and self.te_betalen > 0


def factuur_saldo(invoice: Invoice) -> FactuurSaldo:
    """Al betaald en nog te betalen voor deze factuur; een creditfactuur heeft niets open."""
    from payments.models import Payment

    totaal = invoice.total_incl_vat or _ZERO
    if invoice.is_credit_note or totaal <= 0:
        return FactuurSaldo(_ZERO, _ZERO)
    betaald = _ZERO
    for payment in (
        # tenant-unscoped: gescoopt via de tenant-gebonden factuur en haar orders
        Payment.objects.filter(Q(invoice=invoice) | Q(order__invoice=invoice), status="paid")
        .prefetch_related("refunds")
        .distinct()
    ):
        terug = sum(
            (
                r.amount
                for r in payment.refunds.all()
                if r.status not in ("failed", "canceled") and r.credit_note_id is None
            ),
            _ZERO,
        )
        betaald += max(payment.amount - terug, _ZERO)
    if invoice.is_paid:
        return FactuurSaldo(min(betaald, totaal) if betaald else totaal, _ZERO)
    betaald = min(betaald, totaal)
    return FactuurSaldo(betaald, totaal - betaald)
