"""Leescache voor de voorspelling: dezelfde rekensom, de gegevens een keer geladen.

De voorspelling (``orders/services/passende_dag.py``) draait per kandidaat-dag
exact de toets van het plaatsen. Zonder deze module stelt die toets per product
per dag dezelfde vragen opnieuw: welke varianten, welke pot, wat is er besteld.
Bij een mandje van negen regels en veertien dagen waren dat er ruim 1500, en een
klant zag de kalender seconden later dan het mandje.

Deze module verandert geen enkele rekenregel. Hij onthoudt wat binnen een
verzoek niet verandert (varianten, lidmaatschap, potleden, limieten) en laadt
wat per dag verschilt (bestellingen, de extra uit de matrix, dag-instellingen)
een keer voor het hele venster. De leesfuncties van de engine vragen hem eerst;
staat hij uit, of valt een vraag buiten het geladen venster, dan doen ze hun
eigen query zoals altijd. Uitkomst: dezelfde getallen, uit minder vragen.

Alleen de voorspelling zet hem aan (``leescache(...)``). De muur bij het
plaatsen nooit: die leest onder een grendel, en een kopie van een moment eerder
zou daar precies het gat zijn dat de grendel dicht moet houden.

Een contextvar, geen globale: twee verzoeken tegelijk (threads, async) zien
elkaars cache niet.
"""

from __future__ import annotations

import datetime
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

from django.db.models import Q, Sum

from orders.models import OrderLine
from products.models import DailyCapacityOverride

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator

    from core.models import Tenant

BestelRij = tuple[datetime.date | None, datetime.date | None, int]
"""``(pickup_date, delivery_date, aantal)`` van de meetellende orderregels."""


class Leescache:
    """De gegevens van een voorspelling, geladen voor afhaaldagen in ``[van, tot]``."""

    def __init__(self, tenant: Tenant, van: datetime.date, tot: datetime.date) -> None:
        self.tenant = tenant
        self.van = van
        self.tot = tot
        self.memo: dict[tuple[object, ...], object] = {}
        self._besteld: dict[int, list[BestelRij]] = {}
        self._extra: dict[int, dict[datetime.date, int]] = {}
        self._dag_instellingen: dict[int, dict[datetime.date, int]] = {}

    def dekt(self, tenant: Tenant, dagen: Iterable[datetime.date]) -> bool:
        """Is dit de tenant van de cache en vallen alle *dagen* in het venster?

        Zo niet, dan vraagt de caller zelf: juist, alleen niet sneller.
        """
        return tenant.pk == self.tenant.pk and all(self.van <= dag <= self.tot for dag in dagen)

    def bestel_rijen(self, product_ids: Iterable[int]) -> dict[int, list[BestelRij]]:
        """Per product de orderregels met een afhaal- of bezorgdag in het venster.

        Zelfde filter als ``capacity_counting``: tenant, meetellende status, geen
        split-parent. Een product dat nog niet geladen is, kost een query voor
        alle nieuwe producten samen.
        """
        # Lokaal: capacity_counting leest zelf uit deze module.
        from products.services.capacity_counting import COUNTABLE_STATUSES

        ids = list(product_ids)
        nieuw = [pk for pk in ids if pk not in self._besteld]
        if nieuw:
            for pk in nieuw:
                self._besteld[pk] = []
            rijen = (
                OrderLine.objects.filter(
                    Q(order__pickup_date__range=(self.van, self.tot))
                    | Q(order__delivery_date__range=(self.van, self.tot)),
                    product_id__in=nieuw,
                    order__tenant=self.tenant,
                    order__status__in=COUNTABLE_STATUSES,
                    order__is_split_parent=False,
                )
                .values("product_id", "order__pickup_date", "order__delivery_date")
                .annotate(total=Sum("quantity"))
            )
            for rij in rijen:
                self._besteld[rij["product_id"]].append(
                    (rij["order__pickup_date"], rij["order__delivery_date"], rij["total"] or 0)
                )
        return {pk: self._besteld[pk] for pk in ids}

    def extra_stuks(self, product_ids: Iterable[int]) -> dict[int, dict[datetime.date, int]]:
        """Per product de extra stuks per afhaaldag in het venster (geen nullen)."""
        from products.services.dough_stock import stock_pieces_per_pickup_date_in_range

        ids = list(product_ids)
        nieuw = [pk for pk in ids if pk not in self._extra]
        if nieuw:
            for pk in nieuw:
                self._extra[pk] = {}
            with uit():
                gevonden = stock_pieces_per_pickup_date_in_range(
                    self.tenant, nieuw, self.van, self.tot
                )
            for (pk, dag), aantal in gevonden.items():
                self._extra[pk][dag] = aantal
        return {pk: self._extra[pk] for pk in ids}

    def dag_instellingen(self, root_pk: int) -> dict[datetime.date, int]:
        """De dag-instellingen (``DailyCapacityOverride``) van *root_pk* in het venster."""
        if root_pk not in self._dag_instellingen:
            self._dag_instellingen[root_pk] = dict(
                DailyCapacityOverride.objects.filter(
                    product_id=root_pk, date__range=(self.van, self.tot), tenant=self.tenant
                ).values_list("date", "capacity")
            )
        return self._dag_instellingen[root_pk]


_ACTIEF: ContextVar[Leescache | None] = ContextVar("leescache", default=None)


def actief() -> Leescache | None:
    """De cache van de lopende voorspelling, of None (dan leest de engine zelf)."""
    return _ACTIEF.get()


@contextmanager
def leescache(tenant: Tenant, dagen: Collection[datetime.date]) -> Iterator[None]:
    """Zet de cache aan voor een voorspelling over *dagen*.

    Het venster loopt een week voor en na de dagen: zo vallen de week-laag en de
    meeste bakvensters erin. Wat erbuiten valt (een lange periode-limiet) leest
    de engine zelf, dus dat blijft juist, alleen niet sneller.
    """
    if not dagen:
        yield
        return
    marge = datetime.timedelta(days=7)
    token = _ACTIEF.set(Leescache(tenant, min(dagen) - marge, max(dagen) + marge))
    try:
        yield
    finally:
        _ACTIEF.reset(token)


@contextmanager
def uit() -> Iterator[None]:
    """Zet de cache tijdelijk uit, voor de query die hem zelf vult."""
    token = _ACTIEF.set(None)
    try:
        yield
    finally:
        _ACTIEF.reset(token)


def onthouden[T](sleutel: tuple[object, ...], maak: Callable[[], T]) -> T:
    """*maak()* een keer per voorspelling; zonder cache gewoon elke keer.

    Alleen voor leesvragen waarvan het antwoord binnen een verzoek niet verandert.
    De uitkomst wordt gedeeld: de caller mag hem niet wijzigen.
    """
    cache = _ACTIEF.get()
    if cache is None:
        return maak()
    if sleutel not in cache.memo:
        cache.memo[sleutel] = maak()
    waarde: T = cache.memo[sleutel]  # type: ignore[assignment]
    return waarde
