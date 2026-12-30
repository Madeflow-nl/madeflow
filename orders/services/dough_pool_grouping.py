"""Producten uit dezelfde deegpot samen toetsen bij het afrekenen.

De cap-check kijkt per product: past dit aantal binnen de plafonds van dit
product. Bij een gedeelde pot is dat niet genoeg. Drie broden van elk een kilo
uit een bak van tien kilo passen ieder apart moeiteloos (elk ziet de hele vrije
pot), maar vier plus vier plus vier is twaalf kilo in een bak van tien. Deze
module vangt precies dat gat: per pot de hele bestelling bij elkaar optellen en
tegen de vrije ruimte in de bak leggen.

**Alleen bij twee of meer leden in dezelfde bestelling.** Zit er maar een
product uit een pot in, dan is de gewone per-product-check al minstens zo
streng: die geeft het eigen vak of de vrije pot terug, nooit meer dan de vrije
pot. Een extra toets zou daar niets toevoegen en wel queries kosten.

**Vaste volgorde over de potten.** De potten worden op id gesorteerd voordat er
gegrendeld wordt, zodat twee bestellingen die dezelfde twee potten raken nooit
in omgekeerde volgorde op elkaar gaan wachten (deadlock).

**Onweegbare producten tellen niet mee.** Een lid zonder deeggewicht is een
inrichtingsfout die de backoffice meldt; hier zou nul gram betekenen dat het
gratis uit de bak komt.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from orders.services.capacity_error import CapacityProblem
from products.services import leescache
from products.services.dough_layer import EigenBijdrage, active_pool_id_for, pool_state_for

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.models import Tenant
    from products.models import DoughPool, Product

_GRAMS_PER_KILO = Decimal("1000")


def _pot_zonder_grendel(pool_id: int, tenant: Tenant) -> DoughPool | None:
    """De pot voor de voorspelling: geen grendel, en een keer per pot (``leescache``)."""
    from products.models import DoughPool

    return leescache.onthouden(
        ("pot", pool_id), lambda: DoughPool.objects.filter(pk=pool_id, tenant=tenant).first()
    )


def _kilos(grams: Decimal) -> Decimal:
    """Grammen als kilo's met een decimaal: de eenheid waarin een bakker denkt."""
    return (grams / _GRAMS_PER_KILO).quantize(Decimal("0.1"))


def pool_groups(
    roots_with_qty: Sequence[tuple[Product, int]],
    tenant: Tenant,
    *,
    minimaal: int = 2,
) -> dict[int, list[tuple[Product, int]]]:
    """De gevraagde producten per pot, vanaf *minimaal* leden in deze bestelling.

    Leeg zolang de vlag uit staat of er geen pot in het spel is; de caller weet
    daaraan dat hij het oude pad kan houden, zonder transactie eromheen.

    Bij het AANMAKEN staat de drempel op twee: met een enkel product is de
    gewone per-product-check al minstens zo streng, en een extra toets zou alleen
    queries kosten. Bij het BEWERKEN staat hij op een, want daar geeft de order
    zelf deeg terug: dat van andere regels uit dezelfde bak komt vrij, en dat
    ziet de per-product-check niet.
    """
    groepen: dict[int, list[tuple[Product, int]]] = {}
    for root, qty in roots_with_qty:
        pool_id = active_pool_id_for(root, tenant)
        if pool_id is None:
            continue
        groepen.setdefault(pool_id, []).append((root, qty))
    return {pool_id: leden for pool_id, leden in groepen.items() if len(leden) >= minimaal}


def pool_shortages(
    groepen: dict[int, list[tuple[Product, int]]],
    fulfilment_date: datetime.date,
    tenant: Tenant,
    session_key: str | None = None,
    *,
    own_qty_per_root: dict[int, int] | None = None,
    own_date: datetime.date | None = None,
    vergrendel: bool = True,
) -> list[CapacityProblem]:
    """Tekorten die pas zichtbaar worden als je de pot als geheel bekijkt.

    Waarheids-contract: leeg wanneer elke pot in deze bestelling de gevraagde
    producten samen nog kan dragen. Elk teruggegeven probleem betekent dat de
    som over die pot niet past, ook al past elk product afzonderlijk. Roep dit
    binnen dezelfde transactie als de per-product-check aan, zodat de grendel op
    de pot blijft staan tot de hele bestelling getoetst is. *session_key* houdt
    het deeg dat deze klant zelf vasthoudt buiten de aftrek.

    Het edit-pad geeft *own_qty_per_root* en *own_date* mee: wat de order die
    bewerkt wordt op dat moment zelf in de bak heeft staan. Dat deeg komt vrij
    zodra de order opnieuw getoetst wordt, want anders zou een wijziging van zes
    naar zes zichzelf tegenkomen. De pot trekt dat af op de dag waar de order NU
    staat, zodat het deeg terugkomt in de bak die het droeg; bedient die bak de
    nieuwe dag niet, dan levert het daar dus niets op.
    """
    from products.models import DoughPool

    problemen: list[CapacityProblem] = []

    for pool_id in sorted(groepen):
        # Grendel de pot voordat er geteld wordt: zonder deze regel telt een
        # gelijktijdige bestelling dezelfde vrije ruimte nog een keer.
        if vergrendel:
            pool = DoughPool.objects.select_for_update().filter(pk=pool_id, tenant=tenant).first()
        else:
            pool = _pot_zonder_grendel(pool_id, tenant)
        if pool is None:
            continue
        eigen = (
            EigenBijdrage(date=own_date, qty_per_root=own_qty_per_root)
            if own_date is not None and own_qty_per_root
            else None
        )
        staat = pool_state_for(pool, fulfilment_date, tenant, session_key, eigen=eigen)
        if staat is None:
            continue

        leden = sorted(groepen[pool_id], key=lambda paar: paar[0].pk)
        gevraagd = sum(
            (
                staat.grams_per_piece[root.pk] * qty
                for root, qty in leden
                if root.pk in staat.grams_per_piece
            ),
            Decimal(0),
        )
        beschikbaar = staat.remaining_grams
        if gevraagd <= beschikbaar:
            continue
        if gevraagd <= _eigen_grammen_terug(
            pool, fulfilment_date, own_date, own_qty_per_root, staat.grams_per_piece
        ):
            # Geen extra deeg uit deze bak: de order vraagt hooguit wat hij zelf
            # al in een bak heeft staan die de nieuwe dag ook bedient. Ook als de
            # bak al overboekt is (winkeldeeg in de productiematrix bovenop de
            # bestellingen) mag zo'n verplaatsing of verlaging dus door; anders
            # zit een bestelling vast op een dag terwijl het deeg niet verandert.
            continue

        anker = leden[0][0]
        problemen.append(
            CapacityProblem(
                product_id=anker.pk,
                product_name=anker.name,
                requested=sum(qty for _root, qty in leden),
                available=0,
                fulfilment_date=fulfilment_date,
                pool_name=staat.pool_name,
                pool_id=pool_id,
                pool_product_names=tuple(root.name for root, _qty in leden),
                pool_product_ids=tuple(root.pk for root, _qty in leden),
                pool_available_kilos=_kilos(beschikbaar),
                pool_requested_kilos=_kilos(gevraagd),
            )
        )
    return problemen


def _eigen_grammen_terug(
    pool: DoughPool,
    fulfilment_date: datetime.date,
    own_date: datetime.date | None,
    own_qty_per_root: dict[int, int] | None,
    grams_per_piece: dict[int, Decimal],
) -> Decimal:
    """Het deeg dat de bewerkte order al in een bak heeft die *fulfilment_date* bedient.

    Nul tenzij ELKE bak die de huidige dag van de order bedient ook de nieuwe dag
    bedient: alleen dan komt zijn eigen deeg zeker terug in een bak waar de nieuwe
    dag uit kan putten. Een order die van vrijdag naar zondag gaat terwijl de
    vrijdagbak zondag niet bedient, krijgt hier dus niets.
    """
    if own_date is None or not own_qty_per_root:
        return Decimal(0)
    from products.services.dough_window import window_for

    window = window_for(pool, fulfilment_date)
    if window is None:
        return Decimal(0)
    bakken_oud = [bak for bak in window.bakken if own_date in bak.pickup_dates]
    if not bakken_oud or not all(fulfilment_date in bak.pickup_dates for bak in bakken_oud):
        return Decimal(0)
    return sum(
        (
            grams_per_piece[root_pk] * qty
            for root_pk, qty in own_qty_per_root.items()
            if root_pk in grams_per_piece
        ),
        Decimal(0),
    )
