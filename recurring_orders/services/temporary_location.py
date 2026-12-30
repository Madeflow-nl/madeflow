"""Een vaste bestelling hoort niet op een tijdelijke afhaallocatie.

Een locatie met een beschikbaarheidsperiode (``PickupLocation.is_temporary``)
bestaat maar even; een vaste bestelling loopt door. Die combinatie zou na de
einddatum een afspraak opleveren die nooit meer een afhaaldag vindt. Daarom
weigeren alle ingangen haar met dezelfde tekst, via deze ene bron.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Q

if TYPE_CHECKING:
    from orders.models import PickupLocation

TEMPORARY_LOCATION_MESSAGE = (
    "Bij een tijdelijke afhaallocatie kun je geen vaste bestelling afspreken. "
    "Kies een andere locatie of bestel eenmalig."
)


def temporary_location_refusal(location: PickupLocation | None) -> str | None:
    """Weigertekst als ``location`` tijdelijk is, anders ``None``.

    ``None`` als locatie (bezorgen, of nog niet gekozen) geeft ook ``None``: over
    de afwezigheid van een locatie beslissen andere regels.
    """
    if location is not None and location.is_temporary:
        return TEMPORARY_LOCATION_MESSAGE
    return None


def open_recurring_count(location: PickupLocation) -> int:
    """Aantal lopende vaste bestellingen en nog te activeren herhaalwensen op ``location``.

    Telt schedules die actief zijn of op bevestiging wachten (via hun sjabloon), plus
    checkout-herhaalwensen die nog een afspraak kunnen worden. Zolang dit boven nul
    is, mag de locatie geen periode krijgen: die afspraken zouden na de einddatum
    vastlopen.
    """
    from recurring_orders.models import (
        INTENT_STATUS_AWAITING_ACTIVATION,
        INTENT_STATUS_PENDING,
        OrderSchedule,
        RecurringCheckoutIntent,
    )

    schedules = (
        OrderSchedule.objects.filter(tenant=location.tenant_id, template__pickup_location=location)
        .filter(Q(is_active=True) | Q(awaiting_confirmation=True))
        .count()
    )
    intents = RecurringCheckoutIntent.objects.filter(
        tenant=location.tenant_id,
        source_order__pickup_location=location,
        status__in=[INTENT_STATUS_PENDING, INTENT_STATUS_AWAITING_ACTIVATION],
    ).count()
    return int(schedules + intents)
