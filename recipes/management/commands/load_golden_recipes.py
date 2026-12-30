"""Load golden test recipes from JSON into Django models.

Reads recipes/tests/goldens/golden-export.json and creates all model instances
needed for golden recipe tests. Designed to be called both as management command
and as a function from test setUp().

Usage:
    python manage.py load_golden_recipes --tenant-id 1
    python manage.py load_golden_recipes --tenant-id 1 --dry-run

From tests:
    from recipes.management.commands.load_golden_recipes import load_golden_recipes
    result = load_golden_recipes(tenant)
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import Tenant
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeCategory,
    RecipeComposition,
)
from recipes.services.calc.pas_toe.herstel import zet_rijen_als_vorm
from recipes.services.calc.schrijf import GewensteRegel, GewenstKoppel

GOLDEN_PATH = Path(__file__).resolve().parents[2] / "tests" / "goldens" / "golden-export.json"


def _dec(value: object) -> Decimal | None:
    """Convert a value to Decimal or None."""
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        return None


def _kcal_to_kj(kcal: float | int | None) -> Decimal | None:
    """Convert kcal to kJ, rounded to whole number."""
    if kcal is None:
        return None
    return Decimal(str(math.ceil(float(kcal) * 4.184)))


def _build_category_lookup(recipes: list[dict[str, Any]]) -> dict[str, str]:
    """Scan all recipe rows to build ingredient name -> category mapping."""
    lookup: dict[str, str] = {}
    for recipe in recipes:
        for row in recipe.get("hoofddeeg_rows", []):
            if row.get("kind") == "ing" and "category" in row:
                lookup[row["name"]] = row["category"]
        for vb in recipe.get("voorbereidingen", []):
            for row in vb.get("rows", []):
                if row.get("kind") == "ing" and "category" in row:
                    lookup[row["name"]] = row["category"]
        for afw in recipe.get("afwerkingen", []):
            for row in afw.get("rows", []):
                if row.get("kind") == "ing" and "category" in row:
                    lookup[row["name"]] = row["category"]
    return lookup


def _sub_recipe_name(parent_name: str, child_name: str) -> str:
    """Generate a unique name for a sub-recipe (voorbereiding/afwerking)."""
    return f"{parent_name} — {child_name}"


def _create_ingredients(
    tenant: Tenant,
    db: dict[str, dict[str, Any]],
    cat_lookup: dict[str, str],
) -> dict[str, Ingredient]:
    """Create Ingredient records from ingredients_database."""
    ing_map: dict[str, Ingredient] = {}
    for name, entry in db.items():
        nutrition = entry.get("n", {})
        ing, _ = Ingredient.objects.update_or_create(
            tenant=tenant,
            name=name,
            defaults={
                "category": cat_lookup.get(name, "overig"),
                "allergens": entry.get("a", []),
                "energy_kj": _kcal_to_kj(nutrition.get("kcal")),
                "fat": _dec(nutrition.get("vet")),
                "saturated_fat": _dec(nutrition.get("verz")),
                "carbohydrates": _dec(nutrition.get("koolh")),
                "sugars": _dec(nutrition.get("suiker")),
                "fibre": _dec(nutrition.get("vezel")),
                "protein": _dec(nutrition.get("eiwit")),
                "salt": _dec(nutrition.get("zout")),
            },
        )
        ing_map[name] = ing
    return ing_map


def _create_categories(
    tenant: Tenant,
    recipes: list[dict[str, Any]],
) -> dict[str, RecipeCategory]:
    """Create RecipeCategory records from unique category names."""
    cat_map: dict[str, RecipeCategory] = {}
    for recipe_data in recipes:
        cat_name = recipe_data.get("category")
        if not cat_name or cat_name in cat_map:
            continue
        cat, _ = RecipeCategory.objects.get_or_create(
            tenant=tenant,
            name=cat_name,
            defaults={"color": "#9a8d7e"},
        )
        cat_map[cat_name] = cat
    return cat_map


def _regels(rows: list[dict[str, Any]], ing_map: dict[str, Ingredient]) -> list[GewensteRegel]:
    """De ingrediëntregels (kind=ing) zoals de golden ze geeft; een onbekend ingrediënt valt weg."""
    return [
        GewensteRegel(
            ingredient_id=ing_map[row["name"]].pk,
            percentage=_dec(row.get("percentage")),
            amount_grams=_dec(row.get("grams")),
            input_mode="gram",
            is_flour=row.get("is_flour", False),
            display_order=idx,
        )
        for idx, row in enumerate(rows)
        if row.get("kind") == "ing" and row["name"] in ing_map
    ]


def _ref_koppels(rows: list[dict[str, Any]], kinderen: dict[str, Recipe]) -> list[GewenstKoppel]:
    """Een ref in een regellijst is een voorbereiding in het deeg (productiekaartregel)."""
    return [
        GewenstKoppel(
            child_recipe_id=kinderen[row["name"]].pk,
            role="voorbereiding",
            is_main_dough_ingredient=True,
            amount_grams=_dec(row.get("grams")),
            display_order=idx,
        )
        for idx, row in enumerate(rows)
        if row.get("kind") == "ref" and row["name"] in kinderen
    ]


def _sub_recipe(tenant: Tenant, parent_name: str, item: dict[str, Any]) -> Recipe:
    sub_recipe, _ = Recipe.objects.update_or_create(
        tenant=tenant,
        name=_sub_recipe_name(parent_name, item["name"]),
        defaults={
            "prep_time_hours": item.get("prep_time_hours"),
            "input_mode": "gram",
            "is_active": True,
        },
    )
    return sub_recipe


def _voorbereidingen(
    tenant: Tenant, parent_name: str, items: list[dict[str, Any]], ing_map: dict[str, Ingredient]
) -> dict[str, Recipe]:
    """Voorbereidingen als subrecepten, via de vorm; een voorbereiding die naar een andere
    verwijst (desem in het voordeeg) komt na die andere."""
    vb_map = {item["name"]: _sub_recipe(tenant, parent_name, item) for item in items}
    klaar: set[str] = set()

    def zet(item: dict[str, Any]) -> None:
        if item["name"] in klaar:
            return
        klaar.add(item["name"])
        rows = item.get("rows", [])
        for row in rows:
            kind = next((i for i in items if i["name"] == row["name"]), None)
            if row.get("kind") == "ref" and kind is not None:
                zet(kind)
        koppels = [replace(k, is_main_dough_ingredient=False) for k in _ref_koppels(rows, vb_map)]
        zet_rijen_als_vorm(vb_map[item["name"]], _regels(rows, ing_map), koppels)

    for item in items:
        zet(item)
    return vb_map


def _afwerkingen(
    tenant: Tenant, parent_name: str, items: list[dict[str, Any]], ing_map: dict[str, Ingredient]
) -> list[GewenstKoppel]:
    """Afwerkingen als subrecepten (via de vorm), gekoppeld met de som van hun grammen."""
    koppels: list[GewenstKoppel] = []
    for idx, item in enumerate(items):
        sub_recipe = _sub_recipe(tenant, parent_name, item)
        rows = item.get("rows", [])
        zet_rijen_als_vorm(sub_recipe, _regels(rows, ing_map), [])
        total = sum(row.get("grams", 0) or 0 for row in rows if row.get("kind") == "ing")
        koppels.append(
            GewenstKoppel(
                child_recipe_id=sub_recipe.pk,
                role="afwerking",
                amount_grams=_dec(total) if total > 0 else None,
                display_order=idx,
            )
        )
    return koppels


def _load_recipe(
    tenant: Tenant,
    recipe_data: dict[str, Any],
    ing_map: dict[str, Ingredient],
    cat_map: dict[str, RecipeCategory],
    recipe_map: dict[str, Recipe],
) -> Recipe:
    """Eén golden recept met zijn subrecepten, via de vorm (R11c). Per batch: de batch is de som
    van de golden-tabel (die het scherm toont), het stuk volgt uit batch en aantal. Vóór R11c
    stond de hele batch (aantal x stuk) in ``final_weight``."""
    name = recipe_data["name"]
    settings = recipe_data.get("settings", {})
    stuksgewicht = settings.get("stuksgewicht_g", 0)
    recipe, _ = Recipe.objects.update_or_create(
        tenant=tenant,
        name=name,
        defaults={
            "category": cat_map.get(recipe_data.get("category") or ""),
            "final_weight": _dec(stuksgewicht) if stuksgewicht else None,
            "default_quantity": settings.get("aantal_stuks", 1),
            # Leeg: de batch wordt die het scherm op de rijen toont (zet_rijen_als_vorm).
            "batch_g": None,
            "batch_invoer": True,
            "production_loss": _dec(settings.get("productieverlies_pct")),
            "bake_loss": _dec(settings.get("bakverlies_pct")),
            "input_mode": settings.get("input_mode", "gram"),
            "is_active": True,
        },
    )
    rows = recipe_data.get("hoofddeeg_rows", [])
    vb_map = _voorbereidingen(tenant, name, recipe_data.get("voorbereidingen", []), ing_map)
    koppels = _afwerkingen(tenant, name, recipe_data.get("afwerkingen", []), ing_map)
    koppels += _ref_koppels(rows, vb_map)
    basis = recipe_map.get(recipe_data.get("basisdeeg_name", ""))
    if recipe_data.get("vorm") == "wrapper" and basis is not None:
        koppels.append(
            GewenstKoppel(
                child_recipe_id=basis.pk,
                role="basisdeeg",
                is_main_dough_ingredient=True,
                display_order=0,
            )
        )
    zet_rijen_als_vorm(recipe, _regels(rows, ing_map), koppels)
    return recipe


def load_golden_recipes(tenant: Tenant, path: Path | None = None) -> dict[str, Any]:
    """Load golden test recipes into the database for the given tenant.

    Regels en koppels gaan via de vorm (``zet_rijen_als_vorm``, R11c): per regel één getal.

    Args:
        tenant: The tenant to create recipes for.
        path: Path to the golden JSON file. Defaults to the bundled file.

    Returns:
        Dict with counts: ingredients, categories, recipes, compositions.
    """
    json_path = path or GOLDEN_PATH
    with open(json_path) as f:
        data = json.load(f)

    recipes_data: list[dict[str, Any]] = data["recipes"]
    ingredients_db: dict[str, dict[str, Any]] = data.get("ingredients_database", {})

    with transaction.atomic():
        cat_lookup = _build_category_lookup(recipes_data)
        ing_map = _create_ingredients(tenant, ingredients_db, cat_lookup)
        cat_map = _create_categories(tenant, recipes_data)

        # Eigen recepten eerst: een wrapper koppelt er een als basisdeeg.
        eigen = [r for r in recipes_data if r.get("vorm") != "wrapper"]
        wrappers = [r for r in recipes_data if r.get("vorm") == "wrapper"]
        recipe_map: dict[str, Recipe] = {}
        for recipe_data in eigen + wrappers:
            recipe_map[recipe_data["name"]] = _load_recipe(
                tenant, recipe_data, ing_map, cat_map, recipe_map
            )

    return {
        "ingredients": len(ing_map),
        "categories": len(cat_map),
        "recipes": len(recipe_map),
        "compositions": RecipeComposition.objects.filter(parent_recipe__tenant=tenant).count(),
    }


class Command(BaseCommand):
    help = "Load golden test recipes from JSON into the database."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--tenant-id", type=int, required=True)
        parser.add_argument("--path", type=str, help="Path to golden JSON (default: bundled)")
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.get(pk=options["tenant_id"])
        path = Path(options["path"]) if options.get("path") else None

        if options["dry_run"]:
            json_path = path or GOLDEN_PATH
            with open(json_path) as f:
                data = json.load(f)
            self.stdout.write(
                f"DRY RUN — {len(data['recipes'])} recepten, "
                f"{len(data.get('ingredients_database', {}))} ingrediënten"
            )
            return

        result = load_golden_recipes(tenant, path)
        self.stdout.write(
            f"Geladen in '{tenant.name}': "
            f"{result['ingredients']} ingrediënten, "
            f"{result['categories']} categorieën, "
            f"{result['recipes']} recepten, "
            f"{result['compositions']} composities"
        )
