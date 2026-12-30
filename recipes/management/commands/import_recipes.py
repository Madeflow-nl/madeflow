"""Import recipes, ingredients, and categories into a tenant from JSON.

Usage:
    python manage.py import_recipes --tenant-id 7 --path /tmp/recipes.json
    python manage.py import_recipes --tenant-id 7 --path /tmp/recipes.json --clear
    python manage.py import_recipes --tenant-id 7 --path /tmp/recipes.json --dry-run
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import Tenant
from recipes.models import (
    Ingredient,
    PreparationStep,
    Recipe,
    RecipeCategory,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.ingredient_voorstel import zekere_aanvulling
from recipes.services.recipe_create import ComponentInput, IngredientInput, _vul_nieuw_recept


def _stuk_ongeldig(r_data: dict[str, Any]) -> bool:
    """Een recept met een stuksgewicht van 0 of minder en zonder batch (oud exportbestand)."""
    stuk = _dec(r_data.get("final_weight"))
    return stuk is not None and stuk <= 0 and _dec(r_data.get("batch_g")) is None


def _zet_batch(recipe: Recipe, batch: Decimal) -> None:
    """Een export van na R16g draagt de batch (``batch_g``), geen stuk: de schrijver zet hem
    (``ZetBatch``), zoals aanmaken met een stuk (R16c). Een deeg dat niet eenduidig is (tot R7c)
    krijgt de batch letterlijk."""
    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.lezen import vorm_van
    from recipes.services.calc.pas_toe.opslag import NietEenduidig
    from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetBatch
    from recipes.services.calc.schrijf import schrijf_vorm

    try:
        nieuw = pas_toe(vorm_van(recipe), ZetBatch(batch))
    except NietEenduidig:
        Recipe.objects.filter(pk=recipe.pk).update(batch_g=batch)
        return
    if isinstance(nieuw, Geweigerd):
        raise CommandError(f"'{recipe.name}': {nieuw.melding}")
    schrijf_vorm(recipe, nieuw)
    recipe.refresh_from_db()


def _dec(value: object) -> Decimal | None:
    """Convert a value to Decimal or None."""
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        return None


def _koppels(
    recipe: Recipe, r_data: dict[str, Any], recipe_map: dict[str, Recipe]
) -> list[ComponentInput]:
    """De koppels van een recept; een subrecept dat niet in deze bakkerij staat is een weigering
    (de transactie rolt terug, ook een ``--clear``)."""
    koppels: list[ComponentInput] = []
    for comp_data in r_data.get("components", []):
        child = recipe_map.get(comp_data["child_recipe_name"])
        if child is None:
            raise CommandError(
                f"Sub-recept '{comp_data['child_recipe_name']}' van '{recipe.name}' "
                "staat niet in deze bakkerij; niets geimporteerd."
            )
        koppels.append(
            ComponentInput(
                child_recipe_id=child.pk,
                role=comp_data.get("role", "voorbereiding"),
                percentage=_dec(comp_data.get("percentage")),
                amount_grams=_dec(comp_data.get("amount_grams")),
                display_order=comp_data.get("display_order", 0),
                is_main_dough_ingredient=comp_data.get("is_main_dough_ingredient", False),
            )
        )
    return koppels


def _kinderen_eerst(nieuw: dict[str, dict[str, Any]]) -> list[str]:
    """De nieuwe recepten met hun nieuwe subrecepten ervóór (het kind moet zijn regels hebben
    voordat de ouder zijn meel meetelt)."""
    volgorde: list[str] = []
    gezien: set[str] = set()

    def bezoek(naam: str) -> None:
        if naam in gezien:
            return
        gezien.add(naam)
        for comp in nieuw[naam].get("components", []):
            if comp["child_recipe_name"] in nieuw:
                bezoek(comp["child_recipe_name"])
        volgorde.append(naam)

    for naam in nieuw:
        bezoek(naam)
    return volgorde


def _voorstel_allergenen(ing_data: dict[str, Any]) -> list[str]:
    """De allergenen uit het bestand, plus een zeker allergeen dat de naam draagt (notenmix ->
    noten), zoals de pakbon-, agent- en receptpaden (koude blik 9453906d4, buiten de diff)."""
    eigen = list(ing_data.get("allergens") or [])
    return eigen + [c for c in zekere_aanvulling(ing_data["name"]) if c not in eigen]


class Command(BaseCommand):
    help = "Import recipes, ingredients, and categories into a tenant from JSON."

    def add_arguments(self, parser):  # type: ignore[no-untyped-def]
        parser.add_argument("--tenant-id", type=int, required=True)
        parser.add_argument("--path", type=str, required=True, help="Path to recipes JSON")
        parser.add_argument(
            "--clear", action="store_true", help="Remove existing recipe data first"
        )
        parser.add_argument("--dry-run", action="store_true", help="Preview without importing")

    def _regels(
        self, recipe: Recipe, r_data: dict[str, Any], ing_map: dict[str, Ingredient]
    ) -> list[IngredientInput]:
        regels: list[IngredientInput] = []
        for ri_data in r_data.get("ingredients", []):
            if ri_data["ingredient_name"] not in ing_map:
                self.stderr.write(
                    f"  Ingrediënt '{ri_data['ingredient_name']}' "
                    f"niet gevonden voor recept '{recipe.name}', overgeslagen."
                )
                continue
            regels.append(
                IngredientInput(
                    ingredient_name=ri_data["ingredient_name"],
                    percentage=_dec(ri_data.get("percentage")),
                    amount_grams=_dec(ri_data.get("amount_grams")),
                    input_mode=ri_data.get("input_mode", "pct"),
                    is_flour=ri_data.get("is_flour", False),
                    display_order=ri_data.get("display_order", 0),
                )
            )
        return regels

    def handle(self, *args, **options):  # type: ignore[no-untyped-def]
        tenant = Tenant.objects.get(pk=options["tenant_id"])
        path = Path(options["path"])

        with open(path) as f:
            data = json.load(f)

        if options["dry_run"]:
            meta = data.get("_meta", {})
            self.stdout.write(
                f"DRY RUN — {meta.get('recipe_count', '?')} recepten, "
                f"{meta.get('ingredient_count', '?')} ingredienten, "
                f"{meta.get('category_count', '?')} categorieen"
            )
            return

        with transaction.atomic():
            if options["clear"]:
                RecipeComposition.objects.filter(parent_recipe__tenant=tenant).delete()
                RecipeIngredient.objects.filter(recipe__tenant=tenant).delete()
                PreparationStep.objects.filter(recipe__tenant=tenant).delete()
                Recipe.objects.filter(tenant=tenant).delete()
                Ingredient.objects.filter(tenant=tenant).delete()
                RecipeCategory.objects.filter(tenant=tenant).delete()
                self.stdout.write("Bestaande receptdata verwijderd.")

            # 1. Categories
            cat_map: dict[str, RecipeCategory] = {}
            for cat_data in data.get("categories", []):
                cat, _ = RecipeCategory.objects.get_or_create(
                    tenant=tenant,
                    name=cat_data["name"],
                    defaults={
                        "color": cat_data.get("color", "#9a8d7e"),
                        "display_order": cat_data.get("display_order", 0),
                    },
                )
                cat_map[cat.name] = cat

            # 2. Ingredients
            ing_map: dict[str, Ingredient] = {}
            for ing_data in data.get("ingredients", []):
                allergenen = _voorstel_allergenen(ing_data)
                ing, _ = Ingredient.objects.get_or_create(
                    tenant=tenant,
                    name=ing_data["name"],
                    defaults={
                        "category": ing_data.get("category", "overig"),
                        "unit": ing_data.get("unit", "g"),
                        "cost_per_kg": _dec(ing_data.get("cost_per_kg")),
                        "allergens": allergenen,
                        "allergen_free": bool(ing_data.get("allergen_free")) and not allergenen,
                        # Een import is een voorstel: de bakker bevestigt (koude blik 9453906d4).
                        "allergenen_onbevestigd": True,
                        "energy_kj": _dec(ing_data.get("energy_kj")),
                        "fat": _dec(ing_data.get("fat")),
                        "saturated_fat": _dec(ing_data.get("saturated_fat")),
                        "carbohydrates": _dec(ing_data.get("carbohydrates")),
                        "sugars": _dec(ing_data.get("sugars")),
                        "protein": _dec(ing_data.get("protein")),
                        "salt": _dec(ing_data.get("salt")),
                        "sort_order": ing_data.get("sort_order", 0),
                    },
                )
                ing_map[ing.name] = ing

            # Also map existing ingredients (in case --clear was not used)
            for ing in Ingredient.objects.filter(tenant=tenant):
                ing_map[ing.name] = ing

            # 3. Recipes (first pass: de rijen, nog zonder regels en koppels)
            recipe_map: dict[str, Recipe] = {}
            nieuw: dict[str, dict[str, Any]] = {}
            recipes_data = data.get("recipes", [])

            for r_data in recipes_data:
                if _stuk_ongeldig(r_data):
                    # Een oud bestand zonder batch: het stuksgewicht wordt de batch (R16c); bij 0 of
                    # minder zou dat een batch van 0 geven. Dit recept slaat de import over.
                    self.stderr.write(
                        f"Overgeslagen: '{r_data.get('name')}' heeft een stuksgewicht van 0 of "
                        "minder en geen batch."
                    )
                    continue
                category = (
                    cat_map.get(r_data.get("category") or "") if r_data.get("category") else None
                )
                recipe, created = Recipe.objects.get_or_create(
                    tenant=tenant,
                    name=r_data["name"],
                    defaults={
                        "category": category,
                        "prep_time_hours": r_data.get("prep_time_hours"),
                        "final_weight": _dec(r_data.get("final_weight")),
                        "default_quantity": r_data.get("default_quantity") or 1,
                        "production_loss": _dec(r_data.get("production_loss")),
                        "bake_loss": _dec(r_data.get("bake_loss")),
                        "notes": r_data.get("notes", ""),
                        "input_mode": r_data.get("input_mode", "gram"),
                        "is_active": r_data.get("is_active", True),
                    },
                )
                recipe_map[recipe.name] = recipe
                if created:
                    nieuw[recipe.name] = r_data

            # 4. Regels en koppels via de vorm (R11b), kinderen eerst: dezelfde schrijfweg als
            # het scherm; een procentregel bewaart alleen zijn percentage.
            comps_created = 0
            for naam in _kinderen_eerst(nieuw):
                recipe = recipe_map[naam]
                r_data = nieuw[naam]
                ingredients = self._regels(recipe, r_data, ing_map)
                components = _koppels(recipe, r_data, recipe_map)
                _vul_nieuw_recept(
                    recipe, tenant, ingredients, components, recipe.final_weight, False
                )
                batch = _dec(r_data.get("batch_g"))
                if batch and batch > 0 and not recipe.final_weight:
                    _zet_batch(recipe, batch)
                comps_created += len(components)
                for step_data in r_data.get("steps", []):
                    PreparationStep.objects.create(
                        recipe=recipe,
                        instruction=step_data["instruction"],
                        duration_minutes=step_data.get("duration_minutes"),
                        temperature=step_data.get("temperature"),
                        display_order=step_data.get("display_order", 0),
                    )

        self.stdout.write(
            f"Geimporteerd in '{tenant.name}': "
            f"{len([r for r in recipes_data if r['name'] in recipe_map])} recepten, "
            f"{len(data.get('ingredients', []))} ingredienten, "
            f"{len(data.get('categories', []))} categorieen, "
            f"{comps_created} composities"
        )
