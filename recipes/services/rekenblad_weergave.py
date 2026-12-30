"""De weergave-keuze van het receptscherm, gerekend door de server (klikproef 9 dec 2026).

"Toon het recept voor 1x, 10x, ..." rekende in het scherm zelf (gewicht maal factor); daar kwamen
hoog a en b van de klikproef uit. Besluit productowner 9 dec (1a): de server rekent.

Besluit productowner 9 dec (alleen het recept): het receptscherm gaat alleen over het recept. 1x is het
recept zoals de bakker het invoerde (de batch); Nx is N keer dat recept, per batch en per stuk
gelijk. Geen product, geen afweeggewicht en geen stuks van een product: die horen bij werkvel en
product. Elke regel, elk koppel, het deeg, het meel en de kostprijs zijn N keer die van het
rekenblad, zodat wat Nx toont altijd N keer is wat 1x toont (ook na typen op Nx: de server deelt
het getypte getal door N, ``recipes/serializers/wijziging.py``).

Fixronde 9 dec (VOOR_PO 15, "1a"): de grammen bij Nx komen van de motor op N keer de batch
(``op_n``): eerst schalen, dan per regel op 0,01 g. N keer de afgeronde gram van 1x lag tot
N x 0,005 g naast het getypte (10,9 g zout bij 37x werd 10,7 g). Het recept bewaart een gram
die bij Nx getypt is op 0,0001 g. Een regel waarvoor de motor op Nx niet N keer 1x rekent (een
koppel zonder hoeveelheid, dat de motor ongeschaald bovenop weegt) valt terug op N keer 1x.

Bij 1x de grammen van het rekenblad zelf (``gelijk``). Alleen weergave: er wordt niets geschreven.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from recipes.services.getal_tonen import procent_tonen

if TYPE_CHECKING:
    from recipes.services.recipe_calc import CalculationResult

D01 = Decimal("0.01")

Regels = dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class Weergave:
    """De keuze van het scherm: *keer* keer het recept (1 = het recept zelf)."""

    keer: int = 1


_GEVRAAGD: ContextVar[Weergave | None] = ContextVar("rekenblad_weergave", default=None)


@contextmanager
def met_weergave(vraag: Weergave | None) -> Iterator[None]:
    """Elk rekenblad binnen dit blok geeft ook de weergave voor *vraag*: alle wegen van het
    voorbeeld eindigen in ``rekenblad()`` op hun eigen stand, dus de keuze hoeft er niet door heen.
    """
    token = _GEVRAAGD.set(vraag)
    try:
        yield
    finally:
        _GEVRAAGD.reset(token)


def gevraagd() -> Weergave | None:
    """De weergave die de view vroeg, of None."""
    return _GEVRAAGD.get()


def _procent(waarde: Decimal | None) -> float | None:
    getoond = procent_tonen(waarde)
    return None if getoond is None else float(getoond)


def regels_van(uitkomst: CalculationResult, met_gewicht: bool) -> Regels:
    """Per deeg in de boom (``<ouder>/<recept>``) de regels van *uitkomst*, zoals het rekenblad."""
    regels: Regels = {}
    for comp in uitkomst.components:
        sleutel = f"{comp.parent_recipe_id or 0}/{comp.recipe_id}"
        regels.setdefault(sleutel, []).extend(
            {
                "regel_id": ing.regel_id,
                "ingredient_id": ing.ingredient_id,
                "naam": ing.ingredient_name,
                # Eén getal per regel (P1): de gram van de motor; het scherm rondt af voor weergave.
                "gram": float(ing.grams) if met_gewicht else None,
                # Getoond op 4 decimalen; bewaard op 7 (VOOR_PO 15, ``getal_tonen``).
                "percentage": _procent(ing.percentage),
                "is_flour": ing.is_flour,
            }
            for ing in comp.ingredients
        )
    return regels


def takgewicht(regels: Regels, ouder: int, kind: int, *, alleen_meel: bool = False) -> float:
    """Het gewicht van de hele tak van *kind* onder *ouder*: zijn regels en die van alle
    subrecepten eronder, op elke diepte (koude blik ecee1cee7, L2: eerst maar twee niveaus).
    *alleen_meel*: alleen de meelregels van de tak (het meel van een deeg als subrecept, F3)."""
    totaal = 0.0
    open_ = [(ouder, kind)]
    gezien: set[tuple[int, int]] = set()
    while open_:
        paar = open_.pop()
        if paar in gezien:
            continue
        gezien.add(paar)
        totaal += sum(
            r["gram"] or 0
            for r in regels.get(f"{paar[0]}/{paar[1]}", [])
            if r.get("is_flour") or not alleen_meel
        )
        open_ += [
            (paar[1], int(sleutel.split("/")[1]))
            for sleutel in regels
            if sleutel.split("/")[0] == str(paar[1])
        ]
    return totaal


def _maal(waarde: float | None, n: int) -> float | None:
    """*n* keer een gram van het rekenblad, exact in decimalen en dan op 0,01 g."""
    if waarde is None:
        return None
    return float((Decimal(str(waarde)) * n).quantize(D01, rounding=ROUND_HALF_UP))


def _op_n(regels: Regels, op_n: Regels | None, n: int) -> Regels:
    """De regels bij Nx: per regel de gram van de motor op Nx (*op_n*), als die regel daar op
    dezelfde plek staat en hooguit de afronding van 1x (0,01 g) maal N afwijkt; anders N keer 1x."""
    uit: Regels = {}
    for sleutel, rs in regels.items():
        andere = (op_n or {}).get(sleutel, [])
        uit[sleutel] = []
        for i, r in enumerate(rs):
            maal = _maal(r["gram"], n)
            gram = andere[i]["gram"] if i < len(andere) else None
            if (
                gram is None
                or maal is None
                or andere[i]["regel_id"] != r["regel_id"]
                # Een regel van 1x kan tot 0,01 g afwijken (afronding plus de sluitpost die de som
                # op de batch houdt); bij 0,005 viel Pain de campagne op 37x terug op 37 x 404,30
                # in plaats van de motor (14.959,33), en schoof hij bij typen (10 dec 2026).
                or abs(gram - maal) > 0.01 * (n + 1)
            ):
                gram = maal
            uit[sleutel].append({**r, "gram": gram})
    return uit


def weergave_van(
    vraag: Weergave,
    *,
    basis: tuple[CalculationResult, Regels],
    op_n: Regels | None = None,
) -> dict[str, Any]:
    """De weergave voor *vraag*: per regel-sleutel de grammen (in de volgorde van het rekenblad),
    per koppel het gewicht van zijn tak, het deeg, het meel en de kostprijs; alles N keer het
    recept. *basis*: de uitkomst en regels van het rekenblad; *op_n*: de regels van de motor op
    N keer de batch (zonder: N keer de grammen van 1x)."""
    uitkomst, een = basis
    n = vraag.keer
    regels = _op_n(een, op_n, n) if n != 1 else een
    deeg = sum(r["gram"] or 0 for rs in regels.values() for r in rs)
    meel = sum(r["gram"] or 0 for rs in regels.values() for r in rs if r["is_flour"])
    kost = uitkomst.total_cost
    return {
        "aantal": n,
        "gelijk": n == 1,
        "regels": {sleutel: [r["gram"] for r in rs] for sleutel, rs in regels.items()},
        "koppel_regels": {
            f"{comp.parent_recipe_id}/{comp.recipe_id}": round(
                takgewicht(regels, comp.parent_recipe_id, comp.recipe_id), 2
            )
            for comp in uitkomst.components
            if comp.parent_recipe_id
        },
        "deeg": round(deeg, 2),
        "meel": round(meel, 2),
        "kostprijs": str(kost * n) if kost is not None else None,
    }
