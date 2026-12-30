"""Van een afhaaldatum naar het deeg-venster: welke bak bedient deze dag.

Een deegpot bakt niet elke dag. De bakker legt per bakdag vast hoeveel kilo hij
maakt en welke afhaaldagen daaruit bediend worden ("woensdag bak ik voor
donderdag en vrijdag"). Deze module beantwoordt de omgekeerde vraag, die de
webshop stelt: een klant kiest vrijdag, uit welke bak komt dat en hoeveel kilo
zit daarin.

**De uitzondering hangt aan de bakdag, niet aan de afhaaldag.** Kilo's zijn een
eigenschap van de bak. Eén bak bedient meerdere afhaaldagen, dus een uitzondering
per afhaaldag zou voor dezelfde bak twee tegenstrijdige getallen kunnen opleveren
(donderdag 40 kg, vrijdag 60 kg, terwijl het één deeg is). Een uitzondering op de
bakdag is eenduidig: die ene bak wordt kleiner, en alle afhaaldagen die eruit
komen merken dat samen.

**Geen venster betekent geen plafond, niet een plafond van nul.** Een pot zonder
weekschema, een pot die uit staat, of een afhaaldag die door geen enkele bakdag
bediend wordt: in al die gevallen komt er geen venster terug en doet de pot
gewoon niet mee. De bestaande plafond-lagen blijven dan wat ze waren. Nul
teruggeven zou een niet-ingerichte pot de hele webshop laten dichtzetten.

**Niet te verwarren met `Tenant.production_lead_days`.** Die verschuift de
`production_date` van een order en vertaalt in de productieplanning een bakdag
terug naar een ophaaldag; hij begrenst nergens welke datum een klant mag kiezen.
Het weekschema van een pot is een losse afbeelding en laat de voorlooptijd met
rust.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

from products.models import DoughPoolOverride
from products.services import leescache

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from products.models import DoughPool

_GRAMS_PER_KILO = Decimal("1000")


class Bak(NamedTuple):
    """Een bak deeg: wanneer hij gemaakt wordt, hoeveel, en voor welke dagen.

    ``schedule_kilos`` staat gevuld zodra een dag-uitzondering de kilo's
    overschreef, en bevat dan wat het weekschema zei. De modal laat daarmee zien
    dat een getal met de hand gezet is en wat het anders geweest zou zijn; None
    betekent dat de kilo's gewoon uit het weekschema komen.
    """

    date: datetime.date
    kilos: Decimal
    pickup_dates: tuple[datetime.date, ...]
    schedule_kilos: Decimal | None = None

    @property
    def is_override(self) -> bool:
        """Of de kilo's van deze bak met de hand gezet zijn."""
        return self.schedule_kilos is not None

    @property
    def grams(self) -> Decimal:
        return self.kilos * _GRAMS_PER_KILO


class DoughWindow(NamedTuple):
    """Het deeg dat op een afhaaldatum beschikbaar is, en waar het vandaan komt.

    ``bake_dates`` zijn ALLE bakken die deze afhaaldag voeden, oplopend. Meestal
    is dat er een, maar een bakker kan vrijdag voor zaterdag en zondag bakken en
    zaterdag nog bijmaken voor zondag; zondag krijgt dan deeg uit twee bakken en
    ``kilos`` is hun som. Zaterdag ziet in dat voorbeeld alleen de vrijdagbak,
    want de zaterdagbak bestaat op dat moment nog niet. Een bak ligt altijd op of
    voor de dag die hij bedient, dus dat volgt vanzelf uit de weekdag-rekening.

    ``pickup_dates`` zijn alle afhaaldagen die uit diezelfde bakken komen,
    oplopend. Ze delen de kilo's: wat op zaterdag verkocht wordt, gaat af van wat
    er zondag nog is. ``start`` en ``end`` zijn de eerste en laatste daarvan,
    inclusief, in dezelfde vorm als de bestaande cap-lagen.
    """

    pool_id: int
    # Alle bakken die met deze afhaaldag samenhangen, oplopend op datum. Elke bak
    # apart, want een order gaat naar EEN bak: welke, dat bepaalt hoeveel er op
    # de andere dagen overblijft. Een dag-uitzondering geldt ook per bak.
    bakken: tuple[Bak, ...]
    kilos: Decimal
    pickup_dates: tuple[datetime.date, ...]
    start: datetime.date
    end: datetime.date

    @property
    def grams(self) -> Decimal:
        """De kilo's in gram, de eenheid waarin de pot telt."""
        return self.kilos * _GRAMS_PER_KILO

    @property
    def bake_dates(self) -> tuple[datetime.date, ...]:
        """De data van alle bakken, oplopend."""
        return tuple(bak.date for bak in self.bakken)

    @property
    def bake_date(self) -> datetime.date:
        """De eerste bak van dit venster; de sleutel waaronder het bekend staat.

        Vastgehouden deeg en de bewaarde verdeling hangen hieraan. Bewust de
        vroegste en niet de laatste: die verandert niet als de bakker er later
        een bijbak aan toevoegt.
        """
        return self.bake_dates[0]


def _bake_weekdays_for(schedule: dict[str, object], pickup_weekday: int) -> list[str]:
    """De bakdagen (isoweekday als string) die deze afhaaldag voeden.

    Meestal een, maar meer mag: vrijdag voor zaterdag en zondag, en zaterdag nog
    een bijbak voor zondag. Zondag krijgt dan uit twee bakken en die kilo's
    tellen op.
    """
    gevonden: list[str] = []
    for day, day_data in schedule.items():
        if not isinstance(day_data, dict) or not day_data.get("bakes"):
            continue
        serves = day_data.get("serves")
        if isinstance(serves, list) and pickup_weekday in serves:
            gevonden.append(day)
    return sorted(gevonden)


def _kilos_from(day_data: object) -> Decimal | None:
    """De kilo's van een bakdag, of None als het veld onbruikbaar is."""
    if not isinstance(day_data, dict):
        return None
    raw = day_data.get("kilos")
    if not isinstance(raw, str):
        return None
    try:
        kilos = Decimal(raw)
    except ArithmeticError:
        return None
    return kilos if kilos >= 0 else None


def _dates_in_window(
    bake_date: datetime.date, bake_weekday: int, serves: Sequence[int]
) -> tuple[datetime.date, ...]:
    """De afhaaldata die bij deze bak horen, oplopend."""
    dates = sorted(
        bake_date + datetime.timedelta(days=(day - bake_weekday) % 7) for day in set(serves)
    )
    return tuple(dates)


def _bak_op(schedule: dict[str, object], bake_key: str, pickup_date: datetime.date) -> Bak | None:
    """De bak van weekdag *bake_key* die *pickup_date* zou kunnen bedienen."""
    day_data = schedule.get(bake_key)
    kilos = _kilos_from(day_data)
    serves = day_data.get("serves") if isinstance(day_data, dict) else None
    if kilos is None or not isinstance(serves, list) or not serves:
        return None

    bake_weekday = int(bake_key)
    # De bak ligt op of voor de afhaaldag, binnen zeven dagen: zaterdag die voor
    # maandag bakt is twee dagen eerder, niet vijf dagen later. Daardoor telt een
    # bijbak vanzelf pas mee vanaf zijn eigen bakdag.
    bake_date = pickup_date - datetime.timedelta(days=(pickup_date.isoweekday() - bake_weekday) % 7)
    return Bak(
        date=bake_date,
        kilos=kilos,
        pickup_dates=_dates_in_window(bake_date, bake_weekday, serves),
    )


def _window_from_schedule(pool: DoughPool, pickup_date: datetime.date) -> DoughWindow | None:
    """Het venster zonder de dag-uitzondering erin verwerkt.

    Verzamelt niet alleen de bakken die *pickup_date* voeden, maar de hele
    samenhangende groep: de bakken die deze dag voeden, de andere dagen die
    diezelfde bakken bedienen, en de bakken die op hun beurt weer die dagen
    voeden. Zonder die sluiting zou de rekening een bak missen die een van de
    dagen mede draagt, en zou een order op zo'n dag ten onrechte de hele last op
    een andere bak leggen.
    """
    if not pool.is_active:
        return None

    schedule = pool.bake_schedule or {}
    if not isinstance(schedule, dict) or not schedule:
        return None

    # Vangnet: een groep past binnen zeven dagen, dus alles ligt hoogstens zes
    # dagen van de gevraagde dag af. `validate_bake_schedule` weigert schema's
    # die daarbuiten treden, maar een schema dat er al stond kan dat wel; zonder
    # deze grens zou de sluiting elke ronde een week opschuiven en nooit stoppen.
    vroegst = pickup_date - datetime.timedelta(days=6)
    laatst = pickup_date + datetime.timedelta(days=6)

    bakken: dict[datetime.date, Bak] = {}
    te_doen = [pickup_date]
    gezien: set[datetime.date] = set()

    while te_doen:
        dag = te_doen.pop()
        if dag in gezien or not vroegst <= dag <= laatst:
            continue
        gezien.add(dag)
        for bake_key in _bake_weekdays_for(schedule, dag.isoweekday()):
            bak = _bak_op(schedule, bake_key, dag)
            if bak is None or bak.date in bakken or not vroegst <= bak.date <= laatst:
                continue
            bakken[bak.date] = bak
            te_doen.extend(bak.pickup_dates)

    if not bakken:
        return None

    afhaaldagen = {dag for bak in bakken.values() for dag in bak.pickup_dates}
    pickup_dates = tuple(sorted(afhaaldagen))
    return DoughWindow(
        pool_id=pool.pk,
        bakken=tuple(sorted(bakken.values())),
        kilos=sum((bak.kilos for bak in bakken.values()), Decimal(0)),
        pickup_dates=pickup_dates,
        start=pickup_dates[0],
        end=pickup_dates[-1],
    )


def _met_overrides(window: DoughWindow, overrides: dict[datetime.date, Decimal]) -> DoughWindow:
    """Vervang de kilo's van de bakken waarvoor een uitzondering geldt.

    Per bak: raakt een bakker zaterdag zijn bijbak kwijt, dan blijft de
    vrijdagbak staan en zakt alleen het totaal met dat deel.
    """
    bakken = tuple(
        (
            bak._replace(kilos=overrides[bak.date], schedule_kilos=bak.kilos)
            if bak.date in overrides
            else bak
        )
        for bak in window.bakken
    )
    return window._replace(
        bakken=bakken,
        kilos=sum((bak.kilos for bak in bakken), Decimal(0)),
    )


def window_for(pool: DoughPool, pickup_date: datetime.date) -> DoughWindow | None:
    """Het deeg-venster waarin *pickup_date* valt, of None als de pot niet meedoet.

    De dag-uitzondering op de bakdag wint van het weekschema; nul kilo daarin
    betekent dat er die bak niets gemaakt wordt. In de voorspelling een keer per
    pot en dag (``leescache``): elk lid van de pot vraagt hetzelfde venster.
    """
    return leescache.onthouden(
        ("venster", pool.pk, pickup_date), lambda: _window_for(pool, pickup_date)
    )


def _window_for(pool: DoughPool, pickup_date: datetime.date) -> DoughWindow | None:
    window = _window_from_schedule(pool, pickup_date)
    if window is None:
        return None

    cache = leescache.actief()
    if cache is not None and all(cache.van <= dag <= cache.tot for dag in window.bake_dates):
        # De voorspelling: de uitzonderingen van deze pot een keer voor het hele venster.
        alle = leescache.onthouden(
            ("pot_uitzonderingen", pool.pk),
            lambda: dict(
                DoughPoolOverride.objects.filter(
                    tenant=pool.tenant_id, pool=pool, date__range=(cache.van, cache.tot)
                ).values_list("date", "kilos")
            ),
        )
        overrides = {dag: kilos for dag, kilos in alle.items() if dag in window.bake_dates}
    else:
        overrides = dict(
            DoughPoolOverride.objects.filter(
                tenant=pool.tenant_id, pool=pool, date__in=window.bake_dates
            ).values_list("date", "kilos")
        )
    if not overrides:
        return window
    return _met_overrides(window, overrides)


def windows_for(pools: Iterable[DoughPool], pickup_date: datetime.date) -> dict[int, DoughWindow]:
    """Vensters voor meerdere potten op dezelfde afhaaldatum, in twee queries.

    De webshop-lijst vraagt dit een keer voor de hele pagina. Potten zonder
    venster ontbreken in de uitkomst; dat betekent geen plafond uit die pot.
    """
    pools = list(pools)  # twee keer doorlopen; een generator zou de tweede keer leeg zijn
    basis = {
        pool.pk: window
        for pool in pools
        if (window := _window_from_schedule(pool, pickup_date)) is not None
    }
    if not basis:
        return {}

    # Expliciet op tenant scopen, niet leunen op het feit dat pool_id__in al
    # binnen de tenant valt: de guardrail eist de scope op de query zelf.
    overrides = DoughPoolOverride.objects.filter(
        tenant__in={pool.tenant_id for pool in pools},
        pool_id__in=basis.keys(),
        date__in={dag for window in basis.values() for dag in window.bake_dates},
    ).values_list("pool_id", "date", "kilos")

    per_pot: dict[int, dict[datetime.date, Decimal]] = {}
    for pool_id, dag, kilos in overrides:
        per_pot.setdefault(pool_id, {})[dag] = kilos

    return {
        pool_id: window if pool_id not in per_pot else _met_overrides(window, per_pot[pool_id])
        for pool_id, window in basis.items()
    }
