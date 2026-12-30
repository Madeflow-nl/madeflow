"""Klant start de betaling van het retourlabel vanaf de statuspagina (docs/features/retour.md).

Dunne laag boven ``retour_label.start_labelbetaling``: zoekt de retour via het
volgtoken binnen de tenant, zodat een retour van een andere bestelling of bakker
nooit te betalen is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from orders.models import Order, Retour
from orders.services.retour_aanmelden import OrderNietGevonden
from orders.services.retour_label import start_labelbetaling

if TYPE_CHECKING:
    from core.models import Tenant


def betaal_retourlabel(tenant: Tenant, token: str, retour_id: int) -> str:
    """Betaallink voor de eigen retour; ``OrderNietGevonden`` als token of retour niet klopt."""
    # audit: geen gebruikersactie - start_labelbetaling logt het betaalverzoek
    order = Order.get_by_tracking_token(token, tenant=tenant)
    retour = (
        Retour.objects.for_tenant(tenant).filter(order=order, pk=retour_id).first()
        if order
        else None
    )
    if retour is None:
        raise OrderNietGevonden("Deze retour bestaat niet.")
    return start_labelbetaling(retour)
