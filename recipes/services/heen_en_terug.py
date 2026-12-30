"""Heen en terug: openen -> opslaan -> openen -> proef -> proef opslaan -> heropenen.

De bakkersregels 1 en 6 (productowner, 6 dec 2026, PLAN_RECEPT_AANNAMES_WEG): wat de bakker typt
staat er exact, en een proef is een kopie: openen, opslaan of heropenen verandert geen getal.
``ronde`` meet dat voor één recept en draait alles terug (de database blijft onaangeroerd), zodat
de bewijspagina (``manage.py recept_bewijs``) hem ook op een echte omgeving kan draaien.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction

from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_create import ComponentInput, IngredientInput


class _Terugdraaien(Exception):
    """Interne vlag om de transactie van de ronde terug te draaien."""


def getallen(blad: dict[str, Any]) -> dict[str, Any]:
    """Wat de bakker van een rekenblad ziet: per deeg de regels (naam, gram, %), en de batch."""
    return {
        "batch": blad["batch"],
        "heeft_gewicht": blad["heeft_gewicht"],
        "regels": {
            sleutel: [(r["naam"], r["gram"], r["percentage"]) for r in regels]
            for sleutel, regels in sorted(blad["regels"].items())
        },
    }


def rijen(recipe: Recipe) -> list[tuple[Any, ...]]:
    """De opgeslagen regels en koppels van *recipe*, zoals de database ze bewaart."""
    regels = list(
        RecipeIngredient.objects.filter(recipe=recipe)
        .order_by("display_order", "pk")
        .values_list("pk", "ingredient_id", "percentage", "amount_grams", "input_mode", "is_flour")
    )
    koppels = list(
        RecipeComposition.objects.filter(parent_recipe=recipe)
        .order_by("display_order", "pk")
        .values_list("pk", "child_recipe_id", "percentage", "amount_grams", "role")
    )
    return regels + koppels


def invoer_zoals_opgeslagen(recipe: Recipe) -> dict[str, Any]:
    """De structuur-invoer die precies de opgeslagen stand beschrijft (opslaan zonder wijziging)."""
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
        for ri in recipe.recipe_ingredients.select_related("ingredient").order_by(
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
        for c in RecipeComposition.objects.filter(parent_recipe=recipe).order_by(
            "display_order", "pk"
        )
    ]
    return {"ingredient_inputs": regels, "component_inputs": koppels}


def _gelijk(typ: float | None, toon: float | None, op_gram: bool) -> bool:
    if typ is None or toon is None or not op_gram:
        return typ == toon
    return abs(typ - toon) <= 0.0101


def getoond_is_getypt(recipe: Recipe, blad: dict[str, Any]) -> list[dict[str, Any]]:
    """Per eigen regel: wat getypt is (gram bij invoer gram, anders %) naast wat het rekenblad
    toont. ``gelijk`` is waar als het getypte getal er staat: een percentage exact, een gewicht op
    0,01 g (R5, P1: één getal per regel uit de motor; het scherm rondt af op hele grammen)."""
    getoond = {r["regel_id"]: r for r in blad["regels"].get(f"0/{recipe.pk}", [])}
    uit: list[dict[str, Any]] = []
    for ri in recipe.recipe_ingredients.select_related("ingredient").order_by(
        "display_order", "pk"
    ):
        r = getoond.get(ri.pk)
        gram = ri.amount_grams
        op_gram = ri.input_mode != "pct" and gram is not None and gram > 0
        typ: float | None
        if op_gram and gram is not None:
            typ = float(gram)
        else:
            typ = float(ri.percentage) if ri.percentage is not None else None
        toon = None if r is None else (r["gram"] if op_gram else r["percentage"])
        uit.append(
            {
                "naam": ri.ingredient.name,
                "soort": "gram" if op_gram else "%",
                "getypt": typ,
                "getoond": toon,
                "gelijk": r is not None and _gelijk(typ, toon, op_gram),
            }
        )
    return uit


def ronde(recipe: Recipe, actor: Any) -> list[str]:
    """Draai de ronde voor *recipe* en draai alles terug; geeft wat er veranderde (leeg = groen)."""
    from recipes.services.recept_proef import bewaar_proef, maak_proef
    from recipes.services.recipe_structure_update import update_recipe_structure
    from recipes.services.rekenblad import rekenblad
    from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie

    fouten: list[str] = []
    try:
        with transaction.atomic():
            blad = rekenblad(recipe)
            open1 = getallen(blad)
            fouten += [
                f"{r['naam']}: getypt {r['getypt']}, getoond {r['getoond']}"
                for r in getoond_is_getypt(recipe, blad)
                if not r["gelijk"]
            ]
            voor = rijen(recipe)
            update_recipe_structure(
                recipe=recipe,
                tenant=recipe.tenant,
                name=recipe.name,
                input_mode=recipe.input_mode,
                loaded_updated_at=recipe.updated_at,
                actor=actor,
                **invoer_zoals_opgeslagen(recipe),
            )
            recipe.refresh_from_db()
            if rijen(recipe) != voor:
                fouten.append("opslaan zonder wijziging veranderde de database")
            if getallen(rekenblad(recipe)) != open1:
                fouten.append("heropenen na opslaan")
            proef = maak_proef(recipe, "heen en terug", actor=actor)
            if getallen(rekenblad_van_versie(proef)) != open1:
                fouten.append("proef openen")
            bewaar_proef(
                proef,
                {
                    "name": recipe.name,
                    "input_mode": recipe.input_mode,
                    "preparation_steps": [],
                    **invoer_zoals_opgeslagen(recipe),
                },
                actor=actor,
            )
            proef.refresh_from_db()
            if getallen(rekenblad_van_versie(proef)) != open1:
                fouten.append("proef heropenen na opslaan")
            recipe.refresh_from_db()
            if rijen(recipe) != voor or getallen(rekenblad(recipe)) != open1:
                fouten.append("de proef veranderde het recept zelf")
            raise _Terugdraaien
    except _Terugdraaien:
        pass
    except (ValidationError, ValueError, ArithmeticError) as exc:
        # Opslaan weigert (een recept dat de validatie niet haalt): dat is ook een bevinding.
        fouten.append(f"opslaan geweigerd: {exc}")
    recipe.refresh_from_db()
    return fouten


def exporteer(tenant: Any) -> dict[str, Any]:
    """De actieve recepten van *tenant* in de vorm van ``internet.json`` (alleen lezen).

    Voor de heen-en-terugtest op echte recepten buiten de repo (publicatieregel: echte
    receptuur komt niet in git). Dubbele namen krijgen het recept-id erbij, zodat koppels eenduidig
    blijven.
    """
    # audit: geen gebruikersactie - alleen lezen
    recepten = list(
        Recipe.objects.filter(tenant=tenant, is_active=True).order_by("pk").select_related()
    )
    kind_ids = set(
        RecipeComposition.objects.filter(parent_recipe__in=recepten).values_list(
            "child_recipe_id", flat=True
        )
    )
    extra = Recipe.objects.filter(tenant=tenant, pk__in=kind_ids - {r.pk for r in recepten})
    recepten += list(extra)
    tel: dict[str, int] = {}
    for r in recepten:
        tel[r.name] = tel.get(r.name, 0) + 1
    naam = {r.pk: r.name if tel[r.name] == 1 else f"{r.name} (#{r.pk})" for r in recepten}

    def tekst(waarde: Any) -> str | None:
        return None if waarde is None else str(waarde)

    uit: list[dict[str, Any]] = []
    for r in recepten:
        uit.append(
            {
                "naam": naam[r.pk],
                "velden": {
                    "batch_g": tekst(r.batch_g),
                    "default_quantity": r.default_quantity,
                    "batch_invoer": r.batch_invoer,
                    "input_mode": r.input_mode,
                    "production_loss": tekst(r.production_loss),
                    "bake_loss": tekst(r.bake_loss),
                },
                "regels": [
                    {
                        "ingredient": ri.ingredient.name,
                        "categorie": ri.ingredient.category,
                        "pct": tekst(ri.percentage),
                        "gram": tekst(ri.amount_grams),
                        "is_flour": ri.is_flour,
                        "input_mode": ri.input_mode,
                    }
                    for ri in r.recipe_ingredients.select_related("ingredient").order_by(
                        "display_order", "pk"
                    )
                ],
                "koppels": [
                    {
                        "kind": naam[k.child_recipe_id],
                        "rol": k.role,
                        "pct": tekst(k.percentage),
                        "gram": tekst(k.amount_grams),
                        "hoofd": k.is_main_dough_ingredient,
                    }
                    for k in RecipeComposition.objects.filter(parent_recipe=r).order_by(
                        "display_order", "pk"
                    )
                    if k.child_recipe_id in naam
                ],
            }
        )
    return {
        "verlies": {
            "productie": str(tenant.default_production_loss),
            "bak": str(tenant.default_bake_loss),
        },
        "recepten": uit,
    }
