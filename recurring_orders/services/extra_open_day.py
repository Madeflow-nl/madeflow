"""Een vaste bestelling valt niet op een extra open dag.

Een extra open dag (``PickupLocation.extra_open_days``, zie
docs/features/extra-openingsdag.md) is één losse datum op een weekdag waarop het
afhaalpunt anders dicht is. Een vaste bestelling die daar begint of naartoe
verschuift, neemt die weekdag mee in haar ritme en valt daarna elke keer op een
dichte dag. Daarom weigeren alle ingangen het met dezelfde tekst, via deze ene bron.
Voor die dag bestelt de klant eenmalig.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from orders.models import PickupLocation

EXTRA_OPEN_DAY_MESSAGE = (
    "Op een extra openingsdag kan geen vaste bestelling vallen. "
    "Kies een gewone afhaaldag, of bestel voor die dag eenmalig."
)


def extra_open_day_refusal(location: PickupLocation | None, dag: date) -> str | None:
    """Weigertekst als ``dag`` alleen dankzij een extra open dag open is, anders ``None``.

    ``None`` als locatie (bezorgen) geeft ``None``. Leest alleen; geen query.
    """
    # audit: geen gebruikersactie - pure toets, geen mutatie.
    if location is None or location.is_regular_open_day(dag):
        return None
    return EXTRA_OPEN_DAY_MESSAGE if location.is_extra_open_on(dag) else None
