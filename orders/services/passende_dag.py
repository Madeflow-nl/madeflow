"""Op welke dag past het hele mandje? De voorspelling naast de muur.

Zie ``docs/features/uitverkocht-duidelijk.md`` sectie "Voorspelling en muur".

Geen eigen rekenregels: per dag draait exact de toets van het plaatsen
(``_validate_capacity``), alleen met ``vergrendel=False``, zonder transactie en
grendels. Wat de voorspelling "past" noemt, laat de muur op dezelfde data door.
Daarbovenop de productdagen (``Product.is_available_on``), zoals ``create_order``
die ook vóór de cap-toets controleert.

Vastgehouden deeg telt niet mee, net als bij de muur.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from orders.services.capacity_error import CapacityError, CapacityProblem
from orders.services.order_create import OrderLineInput, _validate_capacity
from products.models import Product
from products.services.dough_layer import vak_als_plafond_for
from products.services.leescache import leescache

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from core.models import Tenant
    from customers.models import Customer

MAX_DAGEN = 14
"""Zoveel kandidaat-dagen toetst een verzoek hooguit: het rekenwerk per dag is
een volle cap-toets, en een publiek endpoint mag dat niet laten oplopen."""

MandjeRegel = tuple[int, int]
"""``(product_id, aantal)`` zoals het mandje het kent."""


def _mandje(
    regels: Sequence[MandjeRegel], tenant: Tenant
) -> tuple[list[OrderLineInput], dict[int, Product]]:
    """Regels en actieve producten van deze tenant; vreemde, inactieve of lege regels vallen weg.

    Een inactief product weigert het plaatsen met een eigen melding; telde het
    hier mee, dan was elke dag "vol" en sprong de stille dagkeuze weken vooruit.
    """
    gevraagd = [(pid, aantal) for pid, aantal in regels if aantal > 0]
    producten: dict[int, Product] = {
        p.pk: p
        for p in Product.objects.for_tenant(tenant)
        .filter(pk__in={pid for pid, _a in gevraagd}, is_active=True)
        .select_related("parent")
    }
    lines = [
        OrderLineInput(product_id=pid, quantity=aantal)
        for pid, aantal in gevraagd
        if pid in producten
    ]
    return lines, producten


def _cap_problemen(
    lines: list[OrderLineInput],
    producten: dict[int, Product],
    dag: datetime.date,
    tenant: Tenant,
    vak_als_plafond: bool,
) -> list[CapacityProblem]:
    try:
        _validate_capacity(
            lines, producten, dag, tenant, vak_als_plafond=vak_als_plafond, vergrendel=False
        )
    except CapacityError as exc:
        return list(exc.problems)
    return []


def _past(
    lines: list[OrderLineInput],
    producten: dict[int, Product],
    dag: datetime.date,
    tenant: Tenant,
    vak_als_plafond: bool,
) -> bool:
    if not all(p.is_available_on(dag) for p in producten.values()):
        return False
    return not _cap_problemen(lines, producten, dag, tenant, vak_als_plafond)


def cap_problemen_op_dag(
    tenant: Tenant,
    regels: Sequence[MandjeRegel],
    dag: datetime.date,
    klant: Customer | None,
) -> list[CapacityProblem]:
    """De cap-problemen die de muur op *dag* voor dit mandje zou melden.

    Contract: exact de problemen van ``_validate_capacity`` op dezelfde data,
    zonder grendel. Leeg als alles past of het mandje leeg is. Productdagen
    toetst deze functie niet: die meldt de datumcheck al apart (``product_blocks``).
    """
    lines, producten = _mandje(regels, tenant)
    if not lines:
        return []
    with leescache(tenant, [dag]):
        return _cap_problemen(lines, producten, dag, tenant, vak_als_plafond_for(klant))


def volle_dagen_voor_mandje(
    tenant: Tenant,
    regels: Sequence[MandjeRegel],
    dagen: Iterable[datetime.date],
    klant: Customer | None,
) -> set[datetime.date]:
    """De dagen uit *dagen* (hooguit ``MAX_DAGEN``) waarop dit mandje niet past.

    Contract: alleen lezen, geen grendel. Producten van een andere tenant tellen
    niet mee; een leeg mandje is nergens vol. *klant* bepaalt of het eigen vak
    het plafond is (``vak_als_plafond_for``), net als bij het plaatsen.

    Query-budget: een productquery plus de leescache (``products/services/leescache.py``):
    wat per verzoek gelijk blijft een keer, wat per dag verschilt een keer voor alle dagen.
    """
    lines, producten = _mandje(regels, tenant)
    if not lines:
        return set()
    plafond = vak_als_plafond_for(klant)
    kandidaten = list(dagen)[:MAX_DAGEN]
    with leescache(tenant, kandidaten):
        return {dag for dag in kandidaten if not _past(lines, producten, dag, tenant, plafond)}


def eerste_passende_dag(
    tenant: Tenant,
    regels: Sequence[MandjeRegel],
    dagen: Iterable[datetime.date],
    klant: Customer | None,
) -> datetime.date | None:
    """De eerste dag uit *dagen* (op volgorde, hooguit ``MAX_DAGEN``) waarop alles past.

    Contract: alleen lezen, geen grendel. *dagen* zijn de kandidaten die de
    caller al open weet (de winkel bakt, de cutoff is niet voorbij); deze functie
    toetst alleen productdagen en capaciteit. ``None`` als niets past of het
    mandje leeg is. Stopt bij de eerste passende dag.
    """
    lines, producten = _mandje(regels, tenant)
    if not lines:
        return None
    plafond = vak_als_plafond_for(klant)
    kandidaten = list(dagen)[:MAX_DAGEN]
    with leescache(tenant, kandidaten):
        for dag in kandidaten:
            if _past(lines, producten, dag, tenant, plafond):
                return dag
    return None
