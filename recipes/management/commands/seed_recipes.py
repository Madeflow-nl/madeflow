"""Management command to seed recipe demo data.

Recipes are based on the production recipes from a real bakery:
- 3 broden: Pain Germé, Spelt Volkoren, Tarwewit
- 4 voordeeg: Spelt-Desem, Spelt-Voordeeg, Rogge Voordeeg, Tarwe Voordeeg
- 2 afwerking: Germé Soaker, Kiemen
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import Tenant
from recipes.constants import (
    SEED_INGREDIENTS,
    InputMode,
    seed_recipe_categories,
)
from recipes.models import Ingredient, Recipe, RecipeCategory, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe.herstel import zet_rijen_als_vorm
from recipes.services.calc.schrijf import GewensteRegel, GewenstKoppel
from recipes.services.omzetting_bakkerij import zet_recepten_om

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


# ---------------------------------------------------------------------------
# Recipe definitions (from VPS tenant 1 production data)
# ---------------------------------------------------------------------------

_VOORDEEG_RECIPES: list[dict[str, Any]] = [
    {
        "name": "Spelt-Desem",
        "category": "Voordeeg",
        "prep_time_hours": 8,
        "ingredients": [
            ("Speltdesem", Decimal("5.38"), Decimal("10.00"), False),
            ("Speltmeel", Decimal("53.81"), Decimal("100.00"), True),
            ("Water", Decimal("53.81"), Decimal("100.00"), False),
        ],
    },
    {
        "name": "Rogge Voordeeg",
        "category": "Voordeeg",
        "prep_time_hours": 8,
        "ingredients": [
            ("Roggedesem", Decimal("34.00"), Decimal("48.57"), False),
            ("Water", Decimal("70.00"), Decimal("100.00"), False),
            ("Roggemeel", Decimal("70.00"), Decimal("100.00"), True),
        ],
    },
    {
        "name": "Spelt-Voordeeg",
        "category": "Voordeeg",
        "prep_time_hours": 8,
        "ingredients": [
            ("Speltmeel", Decimal("612.00"), Decimal("100.00"), True),
            ("Water", Decimal("612.00"), Decimal("100.00"), False),
        ],
        "child": ("Spelt-Desem", "voorbereiding", True),
    },
    {
        "name": "Tarwe Voordeeg",
        "category": "Voordeeg",
        "prep_time_hours": 7,
        "ingredients": [
            ("Tarwebloem", Decimal("1331.00"), Decimal("100.00"), True),
            ("Water", Decimal("1331.00"), Decimal("100.00"), False),
        ],
        "child": ("Rogge Voordeeg", "voorbereiding", True),
    },
]

_AFWERKING_RECIPES: list[dict[str, Any]] = [
    {
        "name": "Germé Soaker",
        "category": "Afwerking",
        "ingredients": [
            ("Zonnebloempitten", Decimal("240.00"), None, False),
            ("Lijnzaad", Decimal("240.00"), None, False),
            ("Water", Decimal("480.00"), None, False),
        ],
    },
    {
        "name": "Kiemen",
        "category": "Afwerking",
        "ingredients": [
            ("Zonnebloempitten", Decimal("200.00"), None, False),
            ("Speltzaad", Decimal("200.00"), None, False),
        ],
    },
]

_BROOD_RECIPES: list[dict[str, Any]] = [
    {
        "name": "Pain Germé",
        "category": "Brood",
        "final_weight": Decimal("850"),
        "production_loss": Decimal("5"),
        "bake_loss": Decimal("10"),
        "ingredients": [
            ("Speltbloem", Decimal("2686.00"), Decimal("58.20"), True),
            ("Speltmeel", Decimal("1929.00"), Decimal("41.80"), True),
            ("Water", Decimal("2514.00"), Decimal("54.47"), False),
            ("Zout", Decimal("106.00"), Decimal("2.30"), False),
        ],
        "children": [
            ("Spelt-Voordeeg", "voorbereiding", True, 0),
            ("Kiemen", "afwerking", False, 1),
            ("Germé Soaker", "afwerking", False, 2),
        ],
    },
    {
        "name": "Spelt Volkoren",
        "category": "Brood",
        "final_weight": Decimal("750"),
        "production_loss": Decimal("5"),
        "bake_loss": Decimal("10"),
        "ingredients": [
            ("Speltbloem", Decimal("2833.00"), Decimal("58.20"), True),
            ("Speltmeel", Decimal("2035.00"), Decimal("41.80"), True),
            ("Water", Decimal("2652.00"), Decimal("54.48"), False),
            ("Zout", Decimal("112.00"), Decimal("2.30"), False),
        ],
        "children": [
            ("Spelt-Voordeeg", "voorbereiding", True, 0),
        ],
    },
    {
        "name": "Tarwewit",
        "category": "Brood",
        "final_weight": Decimal("750"),
        "production_loss": Decimal("5"),
        "bake_loss": Decimal("10"),
        "ingredients": [
            ("Tarwebloem", Decimal("3935.00"), Decimal("100.00"), True),
            ("Water", Decimal("2083.00"), Decimal("52.94"), False),
            ("Zout", Decimal("116.00"), Decimal("2.95"), False),
        ],
        "children": [
            ("Tarwe Voordeeg", "voorbereiding", True, 0),
        ],
    },
]


# Namen van alle seed-recepten, in afhankelijkheidsvolgorde (brood gebruikt voordeeg en
# afwerking). Gebruikt om bij het opruimen van een demo alleen deze recepten te raken.
SEED_RECEPTNAMEN: tuple[str, ...] = tuple(
    r["name"] for r in (*_BROOD_RECIPES, *_AFWERKING_RECIPES, *_VOORDEEG_RECIPES)
)


class Command(BaseCommand):
    """Seed recipe demo data with gram-based input mode."""

    help = "Seed recipe demo data for development."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Remove all recipe data before seeding",
        )
        parser.add_argument(
            "--tenant",
            type=str,
            default=None,
            help="Tenant slug to seed data for (defaults to first tenant)",
        )

    def _log(self, msg: str, style: Any = None) -> None:
        """Write to stdout only when verbosity > 0."""
        if self._verbosity > 0:
            self.stdout.write(style(msg) if style else msg)

    def handle(self, *args: object, **options: Any) -> None:
        self._verbosity: int = int(options.get("verbosity", 1))
        clear = options.get("clear", False)
        tenant_slug = options.get("tenant")

        # Get tenant
        tenant: Tenant | None = None
        if tenant_slug:
            try:
                tenant = Tenant.objects.get(slug=tenant_slug)
            except Tenant.DoesNotExist:
                self.stderr.write(f"Tenant '{tenant_slug}' not found")
                return
        else:
            tenant = Tenant.objects.first()

        if tenant is None:
            self.stderr.write("No tenant found. Create a tenant first.")
            return

        self._log(f"Using tenant: {tenant.name}")

        with transaction.atomic():
            if clear:
                self._clear_data(tenant)
                return

            self._seed_ingredients(tenant)
            self._seed_recipe_categories(tenant)
            # Via de vorm (R11c): de rekenwijze komt mee; een recept met een koppeling zonder
            # hoeveelheid krijgt die via de omzetting per vorm (R7c, vorm 1). De drie broden met
            # een genest voordeeg wachten daar op de productowner en blijven zolang letterlijk.
            self._nieuw: list[Recipe] = []
            self._seed_recipes(tenant)
            zet_recepten_om(self._nieuw)

            self._log("Recipe data seeded successfully!", self.style.SUCCESS)

    def _clear_data(self, tenant: Tenant) -> None:
        """Remove all recipe data for tenant."""
        self._log("Clearing recipe data...")

        # Delete in order to respect foreign keys
        RecipeComposition.objects.filter(parent_recipe__tenant=tenant).delete()
        RecipeIngredient.objects.filter(recipe__tenant=tenant).delete()
        Recipe.objects.filter(tenant=tenant).delete()
        Ingredient.objects.filter(tenant=tenant).delete()

        self._log("Recipe data cleared!", self.style.SUCCESS)

    def _seed_ingredients(self, tenant: Tenant) -> dict[str, Ingredient]:
        """Seed ingredients from constants."""
        self._log("Seeding ingredients...")

        from recipes.nutrition_data import NUTRITION_FIELDS, suggest_nutrition_for_name

        ingredients: dict[str, Ingredient] = {}
        for name, category, allergens in SEED_INGREDIENTS:
            defaults: dict[str, object] = {"category": category, "allergens": allergens}
            nutrition = suggest_nutrition_for_name(name)
            if nutrition:
                defaults.update(nutrition)

            ing, created = Ingredient.objects.get_or_create(
                tenant=tenant,
                name=name,
                defaults=defaults,
            )
            # Backfill nutrition on existing ingredients that have no data yet
            if not created and ing.energy_kj is None and nutrition:
                for field in NUTRITION_FIELDS:
                    setattr(ing, field, nutrition[field])
                ing.save(update_fields=NUTRITION_FIELDS)

            ingredients[name] = ing
            status = "created" if created else "exists"
            self._log(f"  - {name}: {status}")

        return ingredients

    def _seed_recipe_categories(self, tenant: Tenant) -> None:
        """Seed default recipe categories."""
        self._log("Seeding recipe categories...")
        categories = seed_recipe_categories(tenant)
        for name in categories:
            self._log(f"  - {name}: ok")

    def _seed_recipes(self, tenant: Tenant) -> None:
        """Seed recipes: voordeeg, afwerking, then brood (dependency order)."""
        self._log("Seeding recipes...")

        ingredients = {i.name: i for i in Ingredient.objects.filter(tenant=tenant)}
        categories = {c.name: c for c in RecipeCategory.objects.filter(tenant=tenant)}
        recipes: dict[str, Recipe] = {r.name: r for r in Recipe.objects.filter(tenant=tenant)}

        # Phase 1: Voordeeg (may reference each other)
        for recipe_def in _VOORDEEG_RECIPES:
            self._create_recipe(tenant, recipe_def, ingredients, categories, recipes)

        # Phase 2: Afwerking
        for recipe_def in _AFWERKING_RECIPES:
            self._create_recipe(tenant, recipe_def, ingredients, categories, recipes)

        # Phase 3: Brood (references voordeeg + afwerking)
        for recipe_def in _BROOD_RECIPES:
            self._create_recipe(tenant, recipe_def, ingredients, categories, recipes)

    def _create_recipe(
        self,
        tenant: Tenant,
        recipe_def: dict[str, Any],
        ingredients: dict[str, Ingredient],
        categories: dict[str, RecipeCategory],
        recipes: dict[str, Recipe],
    ) -> None:
        """Create a single recipe with ingredients and compositions."""
        name = recipe_def["name"]
        category = categories.get(recipe_def["category"])

        defaults: dict[str, object] = {
            "input_mode": InputMode.GRAM,
            "category": category,
        }
        if "final_weight" in recipe_def:
            defaults["final_weight"] = recipe_def["final_weight"]
        if "production_loss" in recipe_def:
            defaults["production_loss"] = recipe_def["production_loss"]
        if "bake_loss" in recipe_def:
            defaults["bake_loss"] = recipe_def["bake_loss"]
        if "prep_time_hours" in recipe_def:
            defaults["prep_time_hours"] = recipe_def["prep_time_hours"]

        recipe, created = Recipe.objects.get_or_create(
            tenant=tenant,
            name=name,
            defaults=defaults,
        )
        recipes[name] = recipe

        if not created:
            self._log(f"  - {name}: exists")
            return

        # Regels en koppels via de vorm (R11c): per regel één getal, de batch van het scherm.
        regels: list[GewensteRegel] = []
        for idx, (ing_name, grams, pct, is_flour) in enumerate(recipe_def["ingredients"]):
            ing = ingredients.get(ing_name)
            if not ing:
                self.stderr.write(f"    Warning: ingredient '{ing_name}' not found")
                continue
            regels.append(
                GewensteRegel(
                    ingredient_id=ing.pk,
                    amount_grams=grams,
                    percentage=pct,
                    input_mode=InputMode.GRAM,
                    is_flour=is_flour,
                    display_order=idx,
                )
            )
        # Eén kind (voordeeg) of meerdere (brood).
        kinderen = [(*recipe_def["child"], 0)] if recipe_def.get("child") else []
        kinderen += recipe_def.get("children", [])
        koppels = [
            GewenstKoppel(
                child_recipe_id=recipes[child_name].pk,
                role=role,
                is_main_dough_ingredient=is_main,
                display_order=order,
            )
            for child_name, role, is_main, order in kinderen
            if child_name in recipes
        ]
        zet_rijen_als_vorm(recipe, regels, koppels)
        self._nieuw.append(recipe)

        self._log(f"  - {name}: created")
