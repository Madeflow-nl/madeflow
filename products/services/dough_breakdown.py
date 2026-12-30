"""Het pot-detail achter de teller: welke bak, hoeveel kilo, en wat erin zit.

De limieten-modal toont per cap-laag een rij. Voor de pot is "nog 3" niet genoeg
om iets aan te doen: de bakker wil zien welke bak dit is, hoeveel kilo erin gaat,
of dat getal uit het weekschema komt of met de hand gezet is, en wat er al aan
besteld en aan extra in zit. Deze module zet de berekening die de laag toch al
doet om naar die rij; hij rekent zelf niets opnieuw en doet geen enkele query.

Kilo's, niet grammen: de pot rekent intern in gram, maar de bakker denkt en typt
in kilo's, en het schrijfpad (``set_day_kilos``) leest ze ook zo.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    import datetime

    from products.services.dough_window import DoughWindow

_GRAMS_PER_KILO = Decimal("1000")


class PoolBakDetail(NamedTuple):
    """Een bak in de pot-rij: datum, kilo's, en waar dat getal vandaan komt.

    ``schedule_kilos`` is gevuld zodra ``is_override`` waar is, en bevat dan wat
    het weekschema zei. Zo kan de modal "uitzondering (weekschema 95)" tonen
    zonder zelf een tweede bron te raadplegen.
    """

    date: datetime.date
    kilos: Decimal
    is_override: bool
    schedule_kilos: Decimal | None


class PoolDetail(NamedTuple):
    """Wat er in deze bak(ken) zit, in kilo's.

    ``ordered_kilos`` plus ``extra_kilos`` is het totale verbruik van ALLE leden
    van de pot in dit venster, niet alleen van het product waarvan de modal open
    staat: de kilo's zijn van de bak, niet van een product. ``free_kilos`` is wat
    er op de gevraagde afhaaldag nog uit die bakken kan, nooit negatief.

    ``kilos_per_piece`` is het deeg van één stuk van HET product waarvan de modal
    open staat. Daarmee rekent de modal vrije kilo's om naar stuks; het verbruik
    van de hele pot delen door de stuks van één product gaf bij een pot met
    lichte en zware broden veel te weinig stuks. None als het product geen
    gewicht heeft: dan valt de modal terug op het aantal van de server.
    """

    pool_id: int
    pool_name: str
    bakken: tuple[PoolBakDetail, ...]
    ordered_kilos: Decimal
    extra_kilos: Decimal
    free_kilos: Decimal
    kilos_per_piece: Decimal | None


def _kilos(grams: Decimal) -> Decimal:
    """Grammen naar kilo's, op drie decimalen zoals het pot-scherm ze stuurt."""
    return (grams / _GRAMS_PER_KILO).quantize(Decimal("0.001"))


def pool_detail_from(
    window: DoughWindow,
    pool_name: str,
    verbruikte_grammen: Decimal,
    extra_grammen: Decimal,
    vrije_grammen: Decimal,
    *,
    gram_per_stuk: Decimal | None,
) -> PoolDetail:
    """Zet de al berekende pot-stand om naar de rij van de modal.

    Waarheids-contract: *verbruikte_grammen* is het TOTALE verbruik in dit
    venster (bestellingen plus extra), zoals de laag het telt; deze functie
    splitst het met *extra_grammen* en verzint dus geen tweede telling. Een
    negatief besteld-deel kan niet ontstaan, want de extra zit per definitie in
    het totaal. *gram_per_stuk* komt uit dezelfde ``grams_per_piece`` als de
    teller, zodat vrije kilo's gedeeld door kilo's per stuk het aantal van de
    teller geeft.
    """
    besteld = max(Decimal(0), verbruikte_grammen - extra_grammen)
    return PoolDetail(
        pool_id=window.pool_id,
        pool_name=pool_name,
        bakken=tuple(
            PoolBakDetail(
                date=bak.date,
                kilos=bak.kilos,
                is_override=bak.is_override,
                schedule_kilos=bak.schedule_kilos,
            )
            for bak in window.bakken
        ),
        ordered_kilos=_kilos(besteld),
        extra_kilos=_kilos(extra_grammen),
        free_kilos=_kilos(max(Decimal(0), vrije_grammen)),
        kilos_per_piece=_kilos(gram_per_stuk) if gram_per_stuk else None,
    )
