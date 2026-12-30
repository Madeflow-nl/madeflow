"""Data migration: seed example recipes for all tenants."""

from __future__ import annotations

from decimal import Decimal

from django.db import migrations


def seed_recipes(apps, schema_editor) -> None:
    """Create seed recipes for all existing tenants."""
    Tenant = apps.get_model("core", "Tenant")
    Ingredient = apps.get_model("recipes", "Ingredient")
    Recipe = apps.get_model("recipes", "Recipe")
    RecipeIngredient = apps.get_model("recipes", "RecipeIngredient")
    RecipeComposition = apps.get_model("recipes", "RecipeComposition")

    def guess_category(name: str) -> str:
        """Guess ingredient category based on name."""
        name_lower = name.lower()
        if any(word in name_lower for word in ["bloem", "meel", "volkoren"]):
            return "bloem"
        if any(word in name_lower for word in ["water", "melk", "h2o", "karnemelk"]):
            return "vloeistof"
        if any(word in name_lower for word in ["desem", "gist"]):
            return "gist_desem"
        if any(word in name_lower for word in ["boter", "olie", "margarine"]):
            return "vet"
        if "zout" in name_lower:
            return "zout"
        return "overig"

    def get_or_create_ingredient(tenant, name: str) -> object:
        """Get or create ingredient by name."""
        ing, _ = Ingredient.objects.get_or_create(
            tenant=tenant,
            name=name,
            defaults={"category": guess_category(name)},
        )
        return ing

    for tenant in Tenant.objects.all():
        # Recipe 1: Roggedesem (standalone, voorbereiding)
        roggedesem, _ = Recipe.objects.get_or_create(
            tenant=tenant,
            name="Roggedesem",
            defaults={
                "prep_time_hours": 16,
                "is_active": True,
            },
        )
        if not RecipeIngredient.objects.filter(recipe=roggedesem).exists():
            RecipeIngredient.objects.create(
                recipe=roggedesem,
                ingredient=get_or_create_ingredient(tenant, "Roggedesem-starter"),
                percentage=Decimal("3.3"),
                input_mode="pct",
                is_flour=False,
                display_order=0,
            )
            RecipeIngredient.objects.create(
                recipe=roggedesem,
                ingredient=get_or_create_ingredient(tenant, "Water / H2O"),
                percentage=Decimal("25.3"),
                input_mode="pct",
                is_flour=False,
                display_order=1,
            )
            RecipeIngredient.objects.create(
                recipe=roggedesem,
                ingredient=get_or_create_ingredient(tenant, "Roggemeel"),
                percentage=Decimal("25.3"),
                input_mode="pct",
                is_flour=True,
                display_order=2,
            )

        # Recipe 2: Liberté Hoofddeeg (standalone)
        liberte_hoofddeeg, _ = Recipe.objects.get_or_create(
            tenant=tenant,
            name="Liberté Hoofddeeg",
            defaults={
                "is_active": True,
            },
        )
        if not RecipeIngredient.objects.filter(recipe=liberte_hoofddeeg).exists():
            RecipeIngredient.objects.create(
                recipe=liberte_hoofddeeg,
                ingredient=get_or_create_ingredient(tenant, "Speltmeel"),
                percentage=Decimal("37.1"),
                input_mode="pct",
                is_flour=True,
                display_order=0,
            )
            RecipeIngredient.objects.create(
                recipe=liberte_hoofddeeg,
                ingredient=get_or_create_ingredient(tenant, "Speltbloem"),
                percentage=Decimal("51.7"),
                input_mode="pct",
                is_flour=True,
                display_order=1,
            )
            RecipeIngredient.objects.create(
                recipe=liberte_hoofddeeg,
                ingredient=get_or_create_ingredient(tenant, "Water / H2O"),
                percentage=Decimal("48.4"),
                input_mode="pct",
                is_flour=False,
                display_order=2,
            )
            RecipeIngredient.objects.create(
                recipe=liberte_hoofddeeg,
                ingredient=get_or_create_ingredient(tenant, "Zout"),
                percentage=Decimal("2.0"),
                input_mode="pct",
                is_flour=False,
                display_order=3,
            )

        # Recipe 3: Liberté (composed recipe)
        liberte, _ = Recipe.objects.get_or_create(
            tenant=tenant,
            name="Liberté",
            defaults={
                "portion_weight": Decimal("780"),
                "extra_margin": Decimal("15.0"),
                "is_active": True,
            },
        )
        # Create compositions (no own ingredients)
        if not RecipeComposition.objects.filter(parent_recipe=liberte).exists():
            RecipeComposition.objects.create(
                parent_recipe=liberte,
                child_recipe=roggedesem,
                role="voorbereiding",
                display_order=0,
            )
            RecipeComposition.objects.create(
                parent_recipe=liberte,
                child_recipe=liberte_hoofddeeg,
                role="hoofddeeg",
                display_order=1,
            )

        # Recipe 4: Focaccia (simple recipe, no composition)
        focaccia, _ = Recipe.objects.get_or_create(
            tenant=tenant,
            name="Focaccia",
            defaults={
                "is_active": True,
            },
        )
        if not RecipeIngredient.objects.filter(recipe=focaccia).exists():
            RecipeIngredient.objects.create(
                recipe=focaccia,
                ingredient=get_or_create_ingredient(tenant, "Tarwebloem"),
                percentage=Decimal("100"),
                input_mode="pct",
                is_flour=True,
                display_order=0,
            )
            RecipeIngredient.objects.create(
                recipe=focaccia,
                ingredient=get_or_create_ingredient(tenant, "Water / H2O"),
                percentage=Decimal("75"),
                input_mode="pct",
                is_flour=False,
                display_order=1,
            )
            RecipeIngredient.objects.create(
                recipe=focaccia,
                ingredient=get_or_create_ingredient(tenant, "Olijfolie"),
                percentage=Decimal("8"),
                input_mode="pct",
                is_flour=False,
                display_order=2,
            )
            RecipeIngredient.objects.create(
                recipe=focaccia,
                ingredient=get_or_create_ingredient(tenant, "Zout"),
                percentage=Decimal("2"),
                input_mode="pct",
                is_flour=False,
                display_order=3,
            )
            RecipeIngredient.objects.create(
                recipe=focaccia,
                ingredient=get_or_create_ingredient(tenant, "Bakkersgist"),
                percentage=Decimal("1.5"),
                input_mode="pct",
                is_flour=False,
                display_order=4,
            )


def reverse_seed_recipes(apps, schema_editor) -> None:
    """Remove seed recipes."""
    Recipe = apps.get_model("recipes", "Recipe")
    Ingredient = apps.get_model("recipes", "Ingredient")

    seed_recipe_names = ["Roggedesem", "Liberté Hoofddeeg", "Liberté", "Focaccia"]

    # Delete recipes (cascades to RecipeIngredient and RecipeComposition)
    Recipe.objects.filter(name__in=seed_recipe_names).delete()

    # Delete seed-specific ingredient that's not in the main seed list
    Ingredient.objects.filter(name="Roggedesem-starter").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0004_refactor_models"),
    ]

    operations = [
        migrations.RunPython(seed_recipes, reverse_seed_recipes),
    ]
