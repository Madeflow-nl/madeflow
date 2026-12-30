"""Massabalans van telling naar telling: beginvoorraad en teldatum-vensters.

Een telling is het ijkpunt. De beginvoorraad op ``start`` is de laatste telling vóór ``start``
plus wat er daarna tot en met ``start - 1`` binnenkwam en verbruikt werd. Een telling geldt aan
het **eind van de teldag** (de bakker telt op een dag zonder bakken, besluit productowner 23 nov 2026):
een levering op de teldag zit in de telling, de stroom erna begint de dag erna.

De stroom (inkoop en verbruik) wordt per venster berekend: van een anker tot ``start - 1``, de
periode zelf, en tussen twee tellingen. Elk verschillend venster één keer (gecachet); een telronde
voor alle ingrediënten deelt dus zijn vensters. Deze module rekent niet zelf: de
``StroomBron`` (``massabalans.stroom``) levert de grammen per venster, zodat er geen import-kring
is en de vensterlogica los te testen valt (``PLAN_MASSABALANS_VAN_TELLING_NAAR_TELLING.md``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from core.models import Tenant
from sourcing.models import Voorraadtelling

NUL = Decimal("0")
EEN_DAG = timedelta(days=1)


@dataclass(frozen=True)
class Stroom:
    """Ingekochte en verbruikte grammen per (doel)ingrediënt over een aaneengesloten venster."""

    ingekocht: dict[int, Decimal] = field(default_factory=dict)
    verbruikt: dict[int, Decimal] = field(default_factory=dict)
    niet_meetbaar: frozenset[int] = frozenset()
    bio_ids: frozenset[int] = frozenset()

    def plus(self, ander: Stroom) -> Stroom:
        return Stroom(
            ingekocht=_som(self.ingekocht, ander.ingekocht),
            verbruikt=_som(self.verbruikt, ander.verbruikt),
            niet_meetbaar=self.niet_meetbaar | ander.niet_meetbaar,
            bio_ids=self.bio_ids | ander.bio_ids,
        )

    def netto(self, ingredient_id: int) -> Decimal:
        """Ingekocht min verbruikt voor één ingrediënt."""
        return self.ingekocht.get(ingredient_id, NUL) - self.verbruikt.get(ingredient_id, NUL)


StroomBron = Callable[[date, date], Stroom]


@dataclass(frozen=True)
class Telling:
    datum: date
    gram: Decimal


def _som(a: dict[int, Decimal], b: dict[int, Decimal]) -> dict[int, Decimal]:
    uit = dict(a)
    for sleutel, waarde in b.items():
        uit[sleutel] = uit.get(sleutel, NUL) + waarde
    return uit


def tellingen_tot(tenant: Tenant, end: date, doelen: dict[int, int]) -> dict[int, list[Telling]]:
    """Alle tellingen tot en met ``end`` per (doel)ingrediënt, oplopend op teldatum.

    Twee tellingen van hetzelfde ingrediënt op één dag: de laatst ingevoerde telt (een correctie).
    Een deel (eigeel) telt op dezelfde teldatum op bij zijn doel (eieren), zoals in de massabalans.
    """
    per_dag: dict[tuple[int, date], Decimal] = {}
    rijen = (
        Voorraadtelling.objects.filter(tenant=tenant, teldatum__lte=end)
        .order_by("teldatum", "created_at", "id")
        .values_list("ingredient_id", "teldatum", "getelde_hoeveelheid")
    )
    for ingredient_id, teldatum, gram in rijen:
        per_dag[(ingredient_id, teldatum)] = gram

    opgeteld: dict[tuple[int, date], Decimal] = {}
    for (ingredient_id, teldatum), gram in per_dag.items():
        sleutel = (doelen.get(ingredient_id, ingredient_id), teldatum)
        opgeteld[sleutel] = opgeteld.get(sleutel, NUL) + gram

    uit: dict[int, list[Telling]] = {}
    for (ingredient_id, teldatum), gram in sorted(opgeteld.items(), key=lambda kv: kv[0][1]):
        uit.setdefault(ingredient_id, []).append(Telling(teldatum, gram))
    return uit


def laatste_voor(tellingen: list[Telling], dag: date) -> Telling | None:
    """De laatste telling met teldatum vóór ``dag``."""
    eerder = [t for t in tellingen if t.datum < dag]
    return eerder[-1] if eerder else None


class Vensters:
    """De stroom tussen twee dagen, één bron-aanroep per verschillend venster (gecachet).

    Bewust geen opdeling op de teldatums van álle ingrediënten: één ingrediënt dat lang geleden
    één keer geteld is, zou dan elke latere teldatum als venster binnentrekken, en elk venster
    rekent alle recepten opnieuw door (koude blik 23 nov 2026). Nu kost elk verschillend anker
    precies één aanroep; een telronde voor alle ingrediënten deelt er één.
    """

    def __init__(self, bron: StroomBron) -> None:
        self._bron = bron
        self._cache: dict[tuple[date, date], Stroom] = {}

    def tussen(self, na: date, tot_en_met: date) -> Stroom:
        """De stroom van ``na + 1`` tot en met ``tot_en_met`` (leeg als dat niets is)."""
        sleutel = (na, tot_en_met)
        if sleutel not in self._cache:
            self._cache[sleutel] = self._bron(na + EEN_DAG, tot_en_met)
        return self._cache[sleutel]


def beginvoorraad(
    ingredient_id: int, tellingen: list[Telling], start: date, vensters: Vensters
) -> tuple[Decimal | None, date | None]:
    """(beginvoorraad op ``start``, teldatum waar die op rust), of (None, None) zonder telling."""
    anker = laatste_voor(tellingen, start)
    if anker is None:
        return None, None
    stroom = vensters.tussen(anker.datum, start - EEN_DAG)
    return anker.gram + stroom.netto(ingredient_id), anker.datum
