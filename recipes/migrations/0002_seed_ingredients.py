"""Data migration: seed default ingredients for all tenants."""

from __future__ import annotations

from django.db import migrations


def seed_ingredients(apps, schema_editor):
    """Create seed ingredients for all existing tenants."""
    Tenant = apps.get_model("core", "Tenant")
    Ingredient = apps.get_model("recipes", "Ingredient")

    # Seed ingredients: (name, category) tuples
    seed_data = [
        ("Tarwebloem", "bloem"),
        ("Tarwebloem Type 550", "bloem"),
        ("Speltmeel", "bloem"),
        ("Speltbloem", "bloem"),
        ("Roggemeel", "bloem"),
        ("Patentbloem", "bloem"),
        ("Volkorenmeel", "bloem"),
        ("Water / H2O", "vloeistof"),
        ("Melk", "vloeistof"),
        ("Boter", "vet"),
        ("Olijfolie", "vet"),
        ("Zout", "zout"),
        ("Speltdesem", "gist_desem"),
        ("Tarwedesem", "gist_desem"),
        ("Roggedesem", "gist_desem"),
        ("Bakkersgist", "gist_desem"),
        ("Droge gist", "gist_desem"),
        ("Suiker", "overig"),
        ("Eieren", "overig"),
    ]

    for tenant in Tenant.objects.all():
        for name, category in seed_data:
            Ingredient.objects.get_or_create(
                tenant=tenant,
                name=name,
                defaults={"category": category},
            )


def reverse_seed_ingredients(apps, schema_editor):
    """Remove seed ingredients that are not used in any recipe."""
    Ingredient = apps.get_model("recipes", "Ingredient")
    RecipeBlockIngredient = apps.get_model("recipes", "RecipeBlockIngredient")

    seed_names = [
        "Tarwebloem",
        "Tarwebloem Type 550",
        "Speltmeel",
        "Speltbloem",
        "Roggemeel",
        "Patentbloem",
        "Volkorenmeel",
        "Water / H2O",
        "Melk",
        "Boter",
        "Olijfolie",
        "Zout",
        "Speltdesem",
        "Tarwedesem",
        "Roggedesem",
        "Bakkersgist",
        "Droge gist",
        "Suiker",
        "Eieren",
    ]

    # Only delete ingredients that are not used in any recipe
    for ingredient in Ingredient.objects.filter(name__in=seed_names):
        if not RecipeBlockIngredient.objects.filter(ingredient=ingredient).exists():
            ingredient.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0001_initial"),
        ("core", "0002_create_default_tenant"),
    ]

    operations = [
        migrations.RunPython(seed_ingredients, reverse_seed_ingredients),
    ]
