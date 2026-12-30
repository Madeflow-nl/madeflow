"""De vloer die er nog niet is: zes tafels voor een bakkerij zonder zaal.

Aparte module omdat ``tafelplan.py`` tegen zijn bestandsbudget aan zit
(ADR-0007) en dit een eenmalige bootstrap is, geen dagelijkse tafel-handeling.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.services.activity_log import log_activity
from kassa.models import TABLE_SIZE_DEFAULT, Table
from kassa.services.floorplan import floor_size
from kassa.services.tafelplan import _TARGET_TYPE, list_tables

if TYPE_CHECKING:
    from core.models import Tenant

# Zes, net zoveel als de chips van het oude kladje.
STANDAARDRIJ_AANTAL = 6


def ensure_default_tables(*, tenant: Tenant) -> list[Table]:
    """Geef de tafels van deze bakkerij, en maak er zes als er nog geen zijn.

    Een bakkerij die de zaal nog niet getekend heeft moet toch een tafel kunnen
    kiezen bij "Tafel opslaan": zonder deze rij zou de eerste horeca-handeling op
    een lege vloer stuiten. Idempotent, dus veilig vanuit elk pad dat tafels
    nodig heeft; is er al een tafel, dan komt er niets bij.

    Geen migratie: dit is data die pas ontstaat als iemand hem nodig heeft.
    ``ignore_conflicts`` vangt twee kassa's die tegelijk als eerste kijken (de
    naam is uniek per tenant); dan kan er hoogstens een dubbele auditregel
    ontstaan, nooit een dubbele tafel.
    """
    bestaand = list_tables(tenant=tenant)
    if bestaand:
        return bestaand

    breedte, hoogte = floor_size(tenant=tenant)
    halve = TABLE_SIZE_DEFAULT // 2
    stap = max(1, breedte // (STANDAARDRIJ_AANTAL + 1))
    rechts = max(halve, breedte - halve)

    Table.objects.bulk_create(
        [
            Table(
                tenant=tenant,
                naam=f"Tafel {nummer}",
                # Op een rij midden op de vloer, geklemd zodat geen enkele tafel
                # over de rand hangt op een kleine zaal.
                pos_x=min(max(stap * nummer, halve), rechts),
                pos_y=max(halve, hoogte // 2),
                shape="vierkant",
                seats=4,
                size_x=TABLE_SIZE_DEFAULT,
                size_y=TABLE_SIZE_DEFAULT,
            )
            for nummer in range(1, STANDAARDRIJ_AANTAL + 1)
        ],
        ignore_conflicts=True,
    )
    log_activity(
        tenant=tenant,
        actor=None,
        action="standaardrij_aangemaakt",
        target_type=_TARGET_TYPE,
        target_label=f"Tafel 1 t/m {STANDAARDRIJ_AANTAL}",
    )
    return list_tables(tenant=tenant)
