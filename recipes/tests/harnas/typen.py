"""Testadapter voor de proefset "typen" (plan één rekenweg, R1b).

Eén functie per wijziging uit P4 van het plan. Elke functie bouwt vandaag de invoer die het
receptscherm bij opslaan stuurt (``save.js`` ``buildStructurePayload`` en ``io.js``
``ingredientValues``): een regel die de bakker niet aanraakte gaat terug zoals hij opgeslagen
stond; de getypte regel met het getypte gewicht en het percentage dat het scherm eruit afleidt
(gram / meel van het scherm), of met het getypte percentage en de gram die het scherm toont.

R6 vervangt de binnenkant door ``pas_toe``; de scenario's in de proefset blijven.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from recipes.models import Recipe, RecipeComposition
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.recipe_update import update_recipe_production
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_voorbeeld import voorbeeld

D = Decimal
_Q4 = D("0.0001")


def structuur(recept: Recipe) -> dict[str, Any]:
    """De opgeslagen stand als invoer van de structuur-opslag (niets aangeraakt)."""
    regels = [
        IngredientInput(
            ingredient_name=ri.ingredient.name,
            percentage=ri.percentage,
            amount_grams=ri.amount_grams,
            input_mode=ri.input_mode,
            is_flour=ri.is_flour,
            is_weekwater=ri.is_weekwater,
            display_order=ri.display_order,
        )
        for ri in recept.recipe_ingredients.select_related("ingredient").order_by(
            "display_order", "pk"
        )
    ]
    koppels = [
        ComponentInput(
            child_recipe_id=c.child_recipe_id,
            role=c.role,
            is_main_dough_ingredient=c.is_main_dough_ingredient,
            display_order=c.display_order,
            amount_grams=c.amount_grams,
            percentage=c.percentage,
        )
        for c in RecipeComposition.objects.filter(parent_recipe=recept).order_by(
            "display_order", "pk"
        )
    ]
    return {
        "name": recept.name,
        "input_mode": recept.input_mode,
        "ingredient_inputs": regels,
        "component_inputs": koppels,
    }


def eigen_regels(blad: dict[str, Any], recept: Recipe) -> list[dict[str, Any]]:
    """De eigen regels van het recept zoals het rekenblad ze toont (sleutel ``0/<recept>``)."""
    regels: list[dict[str, Any]] = blad["regels"].get(f"0/{recept.pk}", [])
    return regels


def _meel(blad: dict[str, Any], recept: Recipe) -> Decimal:
    return sum((D(str(r["gram"] or 0)) for r in eigen_regels(blad, recept) if r["is_flour"]), D(0))


def zet_regel(recept: Recipe, index: int, eenheid: str, waarde: Decimal) -> dict[str, Any]:
    """De bakker typt op de eigen regel op plaats *index* een gewicht of een percentage."""
    blad = rekenblad(recept)
    invoer = structuur(recept)
    regel = invoer["ingredient_inputs"][index]
    meel = _meel(blad, recept)
    if eenheid == "gram":
        pct = (
            (waarde / meel * 100).quantize(_Q4, ROUND_HALF_UP)
            if meel and regel.percentage
            else None
        )
        nieuw = replace(regel, amount_grams=waarde, percentage=pct, input_mode="gram")
    else:
        gram = (waarde * meel / 100).quantize(D("0.01"), ROUND_HALF_UP) if meel else None
        nieuw = replace(regel, percentage=waarde, amount_grams=gram, input_mode="pct")
    invoer["ingredient_inputs"][index] = nieuw
    return invoer


def nieuwe_regel(recept: Recipe, naam: str, gram: Decimal) -> dict[str, Any]:
    """De bakker voegt een extra toe met een gewicht."""
    blad = rekenblad(recept)
    invoer = structuur(recept)
    meel = _meel(blad, recept)
    pct = (gram / meel * 100).quantize(_Q4, ROUND_HALF_UP) if meel else None
    invoer["ingredient_inputs"].append(
        IngredientInput(
            ingredient_name=naam,
            percentage=pct,
            amount_grams=gram,
            input_mode="gram",
            is_flour=False,
            display_order=len(invoer["ingredient_inputs"]),
        )
    )
    return invoer


def verwijder_regel(recept: Recipe, index: int) -> dict[str, Any]:
    invoer = structuur(recept)
    del invoer["ingredient_inputs"][index]
    return invoer


def zet_batch(recept: Recipe, batch: Decimal) -> dict[str, Any]:
    """Productievelden: het batchgewicht typen (R16e: het stuksgewicht is geen invoer meer)."""
    return {"batch_g": batch}


def zet_aantal(recept: Recipe, aantal: int) -> dict[str, Any]:
    return {"default_quantity": aantal}


def zet_verlies(recept: Recipe, productieverlies: Decimal) -> dict[str, Any]:
    return {"production_loss": productieverlies}


def voorbeeld_en_opslaan(
    recept: Recipe,
    tenant: Any,
    *,
    structuur_invoer: dict[str, Any] | None = None,
    productie_invoer: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Het voorbeeld vóór opslaan en het rekenblad na de echte opslag."""
    vooraf = voorbeeld(recept, tenant, structuur_invoer, productie_invoer)
    if structuur_invoer is not None:
        update_recipe_structure(
            recipe=recept,
            tenant=tenant,
            loaded_updated_at=recept.updated_at,
            **structuur_invoer,
        )
    if productie_invoer is not None:
        recept.refresh_from_db()
        update_recipe_production(recipe=recept, **productie_invoer)
    vers = Recipe.objects.get(pk=recept.pk)
    return vooraf, rekenblad(vers)
