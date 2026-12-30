"""Recipe duplication service."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from recipes.models import (
    PreparationStep,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast

if TYPE_CHECKING:
    from core.models import Tenant


def clone_recipe_base(source: Recipe, tenant: Tenant, name: str) -> Recipe:
    """Create a new Recipe with all scalar fields copied from source."""
    return Recipe.objects.create(
        tenant=tenant,
        name=name,
        category=source.category,
        prep_time_hours=source.prep_time_hours,
        final_weight=source.final_weight,
        production_loss=source.production_loss,
        bake_loss=source.bake_loss,
        default_quantity=source.default_quantity,
        notes=source.notes,
        input_mode=source.input_mode,
        # Fase B7 (PLAN_RECEPT_VERSIES): ook batch- en voorraadvelden, anders rekent de kopie anders.
        batch_invoer=source.batch_invoer,
        houd_voorraad=source.houd_voorraad,
        uitgang=source.uitgang,
        voorraad_eenheid=source.voorraad_eenheid,
        # R13b: de batch en de rekenwijze horen bij de vorm; zonder rekent de kopie anders.
        rekenwijze=source.rekenwijze,
        batch_g=source.batch_g,
    )


def clone_ingredients(source: Recipe, target: Recipe, offset: int | None = None) -> None:
    """Copy all RecipeIngredient rows from source to target.

    If offset is None, preserves original display_order values.
    If offset is given, uses sequential display_order starting at offset.
    """
    for i, ri in enumerate(source.recipe_ingredients.order_by("display_order")):
        RecipeIngredient.objects.create(
            recipe=target,
            ingredient=ri.ingredient,
            percentage=ri.percentage,
            amount_grams=ri.amount_grams,
            input_mode=ri.input_mode,
            is_flour=ri.is_flour,
            is_weekwater=ri.is_weekwater,
            display_order=ri.display_order if offset is None else offset + i,
        )


def clone_preparation_steps(source: Recipe, target: Recipe) -> None:
    """Copy all PreparationStep rows from source to target."""
    for step in source.preparation_steps.all():
        PreparationStep.objects.create(
            recipe=target,
            instruction=step.instruction,
            duration_minutes=step.duration_minutes,
            temperature=step.temperature,
            display_order=step.display_order,
        )


def kopie_naam(recipe: Recipe, tenant: Tenant) -> str:
    """Een vrije naam voor de kopie: "Kopie van X", anders "Kopie van X (2)", "(3)", ...

    De naam is uniek per bakkerij (ook gearchiveerd). Een tweede kopie gaf een databasefout
    en dupliceren mislukte, bijvoorbeeld bij een basisdeeg waarvan de eerste kopie een variant
    werd (sessie variantregel, 7 dec 2026).
    """
    basis = f"Kopie van {recipe.name}"
    bezet = set(
        Recipe.objects.filter(tenant=tenant, name__startswith=basis).values_list("name", flat=True)
    )
    naam, n = basis, 1
    while naam in bezet:
        n += 1
        naam = f"{basis} ({n})"
    return naam


def duplicate_recipe(recipe: Recipe, tenant: Tenant) -> Recipe:
    """Een volledige kopie: regels, koppelingen, stappen, batch en rekenwijze (R13b).

    Een eenduidig deeg (procent, gram of variant) gaat als vorm over (``vorm_van`` van de bron,
    nieuwe sleutels, ``schrijf_vorm``): per regel één getal, het weekwatervinkje mee. Een deeg
    dat niet eenduidig is, wordt letterlijk gekopieerd (tot R7c; zijn getallen zijn geen vorm).
    Draait in een transactie.
    """
    with transaction.atomic():
        new_recipe = clone_recipe_base(recipe, tenant, kopie_naam(recipe, tenant))
        if not _kopie_via_vorm(recipe, new_recipe):
            clone_ingredients(recipe, new_recipe)
            for comp in recipe.components.all():
                RecipeComposition.objects.create(
                    parent_recipe=new_recipe,
                    child_recipe=comp.child_recipe,
                    role=comp.role,
                    is_main_dough_ingredient=comp.is_main_dough_ingredient,
                    amount_grams=comp.amount_grams,
                    percentage=comp.percentage,
                    display_order=comp.display_order,
                )
            leg_rekenwijze_vast(new_recipe)
        clone_preparation_steps(recipe, new_recipe)
    return new_recipe


def _kopie_via_vorm(bron: Recipe, kopie: Recipe) -> bool:
    """Zet de vorm van *bron* op *kopie*; False als het deeg niet eenduidig is."""
    from dataclasses import replace

    from recipes.constants import Rekenwijze
    from recipes.services.calc.pas_toe.lezen import vorm_van
    from recipes.services.calc.schrijf import schrijf_vorm

    vorm = vorm_van(bron)
    if vorm.basisdeeg is None and vorm.rekenwijze not in (Rekenwijze.PCT, Rekenwijze.GRAM):
        return False
    nieuw = replace(
        vorm,
        recept_id=kopie.pk,
        regels=tuple(replace(r, sleutel=("nieuw", i)) for i, r in enumerate(vorm.regels)),
        koppels=tuple(replace(k, sleutel=("nieuw", i)) for i, k in enumerate(vorm.koppels)),
        kinderen=(),
    )
    schrijf_vorm(kopie, nieuw)
    return True
