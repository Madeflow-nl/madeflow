"""Een tafel van de getekende zaal opslaan (uit tafelplan.py, PLAN_KASSA_ZOALS_DE_DEMO COMMIT_15).

``save_floor_plan`` in ``kassa/services/tafelplan.py`` roept ``upsert_table`` aan per regel van het
plan. Verhuisd omdat tafelplan.py op de grens van 1000 regels zat; gedrag gelijk, plus ``ruimte``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from kassa.models import TABLE_SIZE_DEFAULT, Table

if TYPE_CHECKING:
    from core.models import Tenant


def upsert_table(*, tenant: Tenant, rij: dict[str, Any], bestaand: dict[int, Table]) -> Table:
    """Werk een bestaande tafel bij of maak een nieuwe; geeft de tafel terug.

    Matcht op ``id``, en anders op naam: een plan dat zonder id's wordt
    teruggestuurd maakt dan geen dubbele tafels aan.
    """
    # audit: geen gebruikersactie - save_floor_plan logt het opslaan van de hele zaal.
    from kassa.services.floorplan import floor_size

    breedte, diepte = floor_size(tenant=tenant)
    velden = {
        "naam": rij["naam"],
        "pos_x": min(int(rij["pos_x"]), breedte),
        "pos_y": min(int(rij["pos_y"]), diepte),
        "shape": rij["shape"],
        "seats": rij["seats"],
        # Vangnet: een caller die de buitendeur oversloeg krijgt de standaardmaat.
        "size_x": rij.get("size_x", TABLE_SIZE_DEFAULT),
        "size_y": rij.get("size_y", TABLE_SIZE_DEFAULT),
        "color": rij.get("color", ""),
        "ruimte": rij.get("ruimte", ""),
    }
    table = vind_bestaande(rij=rij, naam=velden["naam"], bestaand=bestaand)
    if table is None:
        return Table.objects.create(tenant=tenant, **velden)
    for veld, waarde in velden.items():
        setattr(table, veld, waarde)
    table.save(update_fields=[*velden.keys(), "updated_at"])
    return table


def vind_bestaande(*, rij: dict[str, Any], naam: str, bestaand: dict[int, Table]) -> Table | None:
    """De tafel die deze plan-regel bijwerkt: op id, anders op naam, anders None."""
    table_id = rij.get("id")
    if table_id is not None and int(table_id) in bestaand:
        return bestaand[int(table_id)]
    for table in bestaand.values():
        if table.naam.lower() == naam.lower():
            return table
    return None
