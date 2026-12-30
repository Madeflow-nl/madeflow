"""K-vormen voor de proefset van plan één rekenweg (R1a): elke koude-blik-vondst een recept.

Verzonnen namen en getallen in dezelfde vorm als het geval waar het om ging; nooit receptuur
van Korenschoof of Ruben. De bron van elke vorm staat in de commentaarregel erboven (de K-lijst in
``docs/plans/PLAN_RECEPT_EEN_REKENBRON.md``). Elk recept krijgt in de proefset een product met
een heel gewicht; K17 rekent per batch met een eigen aantal per batch.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from recipes.constants import ComponentRole
from recipes.models import Recipe, RecipeComposition
from recipes.tests.harnas.vormen import regels

D = Decimal


def _recept(t: Any, naam: str, rijen: list[tuple[Any, ...]], **velden: Any) -> Recipe:
    basis: dict[str, Any] = {
        "final_weight": D("125"),
        "default_quantity": 40,
        "production_loss": D("3"),
        "bake_loss": D("12"),
        "rekenwijze": "pct",
    }
    recept = Recipe.objects.create(tenant=t, name=naam, **{**basis, **velden})
    regels(recept, t, rijen)
    return recept


def _koppel(
    ouder: Recipe,
    kind: Recipe,
    rekenwijze: str,
    *,
    pct: str | None = None,
    gram: str | None = None,
    rol: str = ComponentRole.VOORBEREIDING,
    volgorde: int = 50,
) -> None:
    RecipeComposition.objects.create(
        parent_recipe=ouder,
        child_recipe=kind,
        role=rol,
        percentage=D(pct) if pct is not None else None,
        amount_grams=D(gram) if gram is not None else None,
        rekenwijze=rekenwijze,
        display_order=volgorde,
    )


def _basis(t: Any, naam: str, water: str = "50") -> Recipe:
    return _recept(
        t,
        naam,
        [
            ("Tarwebloem", "100", None),
            ("Water", water, None),
            ("Boter", "12", None, False),
            ("Zout", "2", None, False),
        ],
        final_weight=None,
        default_quantity=1,
    )


def _vulling(t: Any, naam: str) -> Recipe:
    return _recept(
        t,
        naam,
        [
            ("Suiker", None, "600", False),
            ("Kaneel", None, "40", False),
            ("Boter", None, "360", False),
        ],
        final_weight=None,
        default_quantity=1,
        rekenwijze="gram",
    )


def bouw_k_vormen(t: Any) -> dict[str, Recipe]:  # noqa: PLR0915
    k: dict[str, Recipe] = {}

    # K1 (koude blik a5198f58d, hoog): variant per stuk met een vaste vulling; 40/87/120 stuks
    # moeten meeschalen.
    r = _recept(t, "K1 rol met vaste vulling", [])
    _koppel(r, _basis(t, "K1 basisdeeg"), "rest", rol=ComponentRole.BASISDEEG, volgorde=1)
    _koppel(r, _vulling(t, "K1 vulling"), "gram", gram="1000", volgorde=2)
    k["K1"] = r

    # K2 (a5198f58d middel, hertest M6): variant op een basisdeeg zonder meel, 10 % + 50 g.
    beslag = _recept(
        t,
        "K2 beslag",
        [
            ("Ei", None, "400", False),
            ("Suiker", None, "300", False),
            ("Amandelmeel", None, "300", False),
        ],
        final_weight=None,
        default_quantity=1,
        rekenwijze="gram",
    )
    r = _recept(
        t,
        "K2 variant op beslag",
        [("Rozijnen", "10", None, False), ("Noten", None, "50", False)],
        final_weight=D("60"),
    )
    _koppel(r, beslag, "rest", rol=ComponentRole.BASISDEEG, volgorde=1)
    k["K2"] = r

    # K5 (36ee9f1f7 H1): glazuur 500 g getypt in een variant.
    r = _recept(t, "K5 variant met glazuur", [])
    _koppel(r, _basis(t, "K5 basisdeeg"), "rest", rol=ComponentRole.BASISDEEG, volgorde=1)
    glazuur = _recept(
        t,
        "K5 glazuur",
        [("Poedersuiker", None, "800", False), ("Water", None, "200", False)],
        final_weight=None,
        default_quantity=1,
        rekenwijze="gram",
    )
    _koppel(r, glazuur, "gram", gram="500", volgorde=2)
    k["K5"] = r

    # K6 (36ee9f1f7 H2): eigen meelregel in een variant plus 50 g.
    r = _recept(
        t,
        "K6 variant met eigen meel",
        [("Speltmeel", "20", None, True), ("Zaden", None, "50", False)],
    )
    _koppel(r, _basis(t, "K6 basisdeeg"), "rest", rol=ComponentRole.BASISDEEG, volgorde=1)
    k["K6"] = r

    # K9 (7a164534b H): basisdeeg met 56 % water onder een variant met een extra.
    r = _recept(t, "K9 variant op nat basisdeeg", [("Rozijnen", "15", None, False)])
    _koppel(r, _basis(t, "K9 basisdeeg", water="56"), "rest", rol=ComponentRole.BASISDEEG)
    k["K9"] = r

    # K11 (7a164534b L): basisdeeg zonder meel, alleen een procentregel in de variant.
    zonder = _recept(
        t,
        "K11 beslag",
        [("Ei", None, "500", False), ("Suiker", None, "500", False)],
        final_weight=None,
        default_quantity=1,
        rekenwijze="gram",
    )
    r = _recept(t, "K11 variant", [("Chocolade", "20", None, False)], final_weight=D("80"))
    _koppel(r, zonder, "rest", rol=ComponentRole.BASISDEEG)
    k["K11"] = r

    # K14 (ronde 5): stuk 125 g met vulling en glazuur getypt.
    r = _recept(t, "K14 rol gevuld en geglazuurd", [])
    _koppel(r, _basis(t, "K14 basisdeeg"), "rest", rol=ComponentRole.BASISDEEG, volgorde=1)
    _koppel(r, _vulling(t, "K14 vulling"), "gram", gram="1000", volgorde=2)
    _koppel(r, glazuur, "gram", gram="300", volgorde=3)
    k["K14"] = r

    # K15 (meting 8 dec): zakje in grammen met 15 % verlies.
    koek = _recept(
        t,
        "K15 koek",
        [("Boter", None, "500", False), ("Suiker", None, "500", False)],
        final_weight=None,
        default_quantity=1,
        rekenwijze="gram",
    )
    r = _recept(
        t,
        "K15 zakje",
        [("Zakje", None, "3", False)],
        final_weight=D("250"),
        default_quantity=1,
        production_loss=D("15"),
        bake_loss=D("0"),
        rekenwijze="gram",
    )
    _koppel(r, koek, "gram", gram="247")
    k["K15"] = r

    # K16 (meting 8 dec, Ruben-vorm): "1 stuk van 800 g" met de grammen van een grote batch.
    voordeeg = _recept(
        t,
        "K16 voordeeg",
        [("Tarwebloem", "100", "2000"), ("Water", "100", "2000")],
        final_weight=None,
        default_quantity=1,
    )
    r = _recept(
        t,
        "K16 groot brood",
        [("Tarwebloem", "100", "8000"), ("Water", "62", "4960"), ("Zout", "2", "160", False)],
        final_weight=D("800"),
        default_quantity=1,
    )
    _koppel(r, voordeeg, "gram", gram="4000")
    k["K16"] = r

    # K17 (plan, planning = werkvel): batchrecept met een eigen aantal per batch.
    r = _recept(
        t,
        "K17 plaatkoek",
        [
            ("Tarwebloem", "100", "1000"),
            ("Boter", "70", "700", False),
            ("Suiker", "60", "600", False),
        ],
        final_weight=D("49.84"),
        default_quantity=40,
        batch_invoer=True,
    )
    k["K17"] = r

    # K18 (deel 1): hetzelfde ingrediënt twee keer (water in twee delen).
    r = _recept(
        t,
        "K18 water in twee delen",
        [
            ("Tarwebloem", "100", None),
            ("Water", "55", None),
            ("Zout", "2", None, False),
            ("Water", "15", None),
        ],
        final_weight=D("600"),
        default_quantity=12,
    )
    k["K18"] = r
    return k
