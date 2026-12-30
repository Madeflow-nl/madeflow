"""Gedeelde hulpfuncties voor het rekenharnas: wat productie afweegt en de staat van een recept."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from recipes.models import Recipe, RecipeComposition
from recipes.services.batch_yield import stuksgewicht_per_batch
from recipes.services.calc.bereken import PROEFGEWICHT, standaardbatch_g
from recipes.services.recipe_calc import calculate, resolve_recipe_loss
from recipes.tests.stuk_van_het_recept import per_stuk
from recipes.views.recipe_calculate import _serialize_calculation_result

ZONDER_STUKSGEWICHT = PROEFGEWICHT
VERWACHT_ROOD = Path(__file__).with_name("verwacht_rood.txt")


def eenduidig(vormen: dict[str, Recipe]) -> dict[str, Recipe]:
    """De proefset zoals de bakkerij hem na ``recept_rekenweg omzetten`` heeft (R7c): elk recept
    van de bakkerij omgezet met de regel van zijn vorm; *vormen* vers uit de database."""
    from recipes.services.omzetting_bakkerij import zet_recepten_om

    eerste = next(iter(vormen.values()))
    zet_recepten_om(list(Recipe.objects.filter(tenant_id=eerste.tenant_id)))
    return {naam: Recipe.objects.get(pk=r.pk) for naam, r in vormen.items()}


def verwacht_rood(proef: str) -> set[str]:
    """De vormen die voor deze proef op de lijst staan (regels `<proef> <vorm>`)."""
    uit: set[str] = set()
    for regel in VERWACHT_ROOD.read_text().splitlines():
        regel = regel.strip()
        if regel and not regel.startswith("#") and regel.split(" ", 1)[0] == proef:
            uit.add(regel.split(" ", 1)[1])
    return uit


def productie(recept: Recipe, doel: Decimal | None = None) -> dict[str, float]:
    """Grammen per ingrediënt zoals productie ze afweegt, op de eigen batch of op `doel`."""
    aantal = recept.default_quantity or 1
    doel_deeg = doel
    if recept.batch_invoer and standaardbatch_g(recept):
        # Per batch: het stuk volgt exact uit de batch (R16f, zoals het werkvel in hele batches).
        productieverlies, bakverlies = resolve_recipe_loss(recept)
        stuk = stuksgewicht_per_batch(recept, None, exact=True)
        uitkomst = calculate(recept, aantal, stuk, productieverlies, bakverlies, doel_deeg=doel)
    elif recept.final_weight:
        uitkomst = per_stuk(recept, aantal, doel_deeg=doel_deeg)
    else:
        # Zonder stuksgewicht: op de batch van het recept (``batch_g``, R5); zonder batch op het
        # proefgewicht (het rekenblad toont dan geen grammen). De vergelijking met het rekenblad
        # gebeurt op diens doel (test_harnas_rekenblad).
        doel_deeg = doel if doel is not None else standaardbatch_g(recept)
        productieverlies, bakverlies = resolve_recipe_loss(recept)
        uitkomst = calculate(
            recept, aantal, ZONDER_STUKSGEWICHT, productieverlies, bakverlies, doel_deeg=doel_deeg
        )
    per: dict[str, float] = {}
    for comp in _serialize_calculation_result(uitkomst)["components"]:
        for ing in comp["ingredients"]:
            naam = str(ing["ingredient_name"])
            per[naam] = round(per.get(naam, 0.0) + float(ing["grams"] or 0), 2)
    return per


def staat(recept: Recipe, diepte: int = 0) -> dict[str, Any]:
    """Alles wat een opslag kan veranderen, als vergelijkbare structuur."""
    recept.refresh_from_db()
    velden = (
        "final_weight",
        "default_quantity",
        "batch_invoer",
        "input_mode",
        "production_loss",
        "bake_loss",
    )
    uit: dict[str, Any] = {
        "velden": {k: str(getattr(recept, k)) for k in velden},
        "regels": [
            [
                ri.pk,
                ri.ingredient.name,
                str(ri.percentage),
                str(ri.amount_grams),
                ri.is_flour,
                ri.input_mode,
            ]
            for ri in recept.recipe_ingredients.select_related("ingredient").order_by(
                "display_order", "pk"
            )
        ],
        "koppels": [],
    }
    if diepte < 4:
        for c in RecipeComposition.objects.filter(parent_recipe=recept).order_by(
            "display_order", "pk"
        ):
            uit["koppels"].append(
                {
                    "pk": c.pk,
                    "kind": c.child_recipe.name,
                    "rol": c.role,
                    "pct": str(c.percentage),
                    "gram": str(c.amount_grams),
                    "hoofd": c.is_main_dough_ingredient,
                    "inhoud": staat(c.child_recipe, diepte + 1),
                }
            )
    return uit
