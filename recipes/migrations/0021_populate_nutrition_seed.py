"""Data migration: populate seed ingredients with NEVO nutrition values (NEVO-online 2025/9.0)."""

from __future__ import annotations

from decimal import Decimal

from django.db import migrations

# Inline kopie van recipes/nutrition_data.py, zodat de migratie zelfstandig blijft.
# Bron: NEVO-online versie 2025/9.0, RIVM, Bilthoven (ongewijzigd; zout = natrium x 2,5).
# Ingrediënten zonder NEVO-code zijn aanvullingen: eigen benadering, geen NEVO-gegeven.
NUTRITION_SEED: dict[str, dict[str, Decimal]] = {
    # NEVO 220
    "Tarwebloem": {
        "energy_kj": Decimal("1463"),
        "fat": Decimal("1.2"),
        "saturated_fat": Decimal("0.2"),
        "carbohydrates": Decimal("71.3"),
        "sugars": Decimal("0.6"),
        "protein": Decimal("10.2"),
        "salt": Decimal("0.00"),
    },
    # NEVO 220
    "Tarwebloem Type 550": {
        "energy_kj": Decimal("1463"),
        "fat": Decimal("1.2"),
        "saturated_fat": Decimal("0.2"),
        "carbohydrates": Decimal("71.3"),
        "sugars": Decimal("0.6"),
        "protein": Decimal("10.2"),
        "salt": Decimal("0.00"),
    },
    # NEVO 220
    "Patentbloem": {
        "energy_kj": Decimal("1463"),
        "fat": Decimal("1.2"),
        "saturated_fat": Decimal("0.2"),
        "carbohydrates": Decimal("71.3"),
        "sugars": Decimal("0.6"),
        "protein": Decimal("10.2"),
        "salt": Decimal("0.00"),
    },
    # NEVO 5577
    "Speltmeel": {
        "energy_kj": Decimal("1402"),
        "fat": Decimal("2.3"),
        "saturated_fat": Decimal("0.3"),
        "carbohydrates": Decimal("56"),
        "sugars": Decimal("1.4"),
        "protein": Decimal("14.4"),
        "salt": Decimal("0.00"),
    },
    # NEVO 5576
    "Speltbloem": {
        "energy_kj": Decimal("1474"),
        "fat": Decimal("1.7"),
        "saturated_fat": Decimal("0.3"),
        "carbohydrates": Decimal("67.4"),
        "sugars": Decimal("0.9"),
        "protein": Decimal("13.2"),
        "salt": Decimal("0.00"),
    },
    # NEVO 218
    "Roggemeel": {
        "energy_kj": Decimal("1324"),
        "fat": Decimal("1.5"),
        "saturated_fat": Decimal("0.2"),
        "carbohydrates": Decimal("56.6"),
        "sugars": Decimal("1.2"),
        "protein": Decimal("9.1"),
        "salt": Decimal("0.00"),
    },
    # NEVO 222
    "Volkorenmeel": {
        "energy_kj": Decimal("1453"),
        "fat": Decimal("1.7"),
        "saturated_fat": Decimal("0.3"),
        "carbohydrates": Decimal("65.3"),
        "sugars": Decimal("1.1"),
        "protein": Decimal("11.6"),
        "salt": Decimal("0.00"),
    },
    # NEVO 598
    "Water / H2O": {
        "energy_kj": Decimal("0"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 279
    "Melk": {
        "energy_kj": Decimal("257"),
        "fat": Decimal("3.4"),
        "saturated_fat": Decimal("2.2"),
        "carbohydrates": Decimal("4.5"),
        "sugars": Decimal("4.5"),
        "protein": Decimal("3.3"),
        "salt": Decimal("0.10"),
    },
    # NEVO 310
    "Boter": {
        "energy_kj": Decimal("3033"),
        "fat": Decimal("81.2"),
        "saturated_fat": Decimal("53.6"),
        "carbohydrates": Decimal("1.1"),
        "sugars": Decimal("1.1"),
        "protein": Decimal("0.7"),
        "salt": Decimal("0.01"),
    },
    # NEVO 601
    "Olijfolie": {
        "energy_kj": Decimal("3700"),
        "fat": Decimal("100"),
        "saturated_fat": Decimal("14.9"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 5286
    "Zout": {
        "energy_kj": Decimal("0"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0"),
        "salt": Decimal("97.50"),
    },
    # Aanvulling, geen NEVO-gegeven.
    "Speltdesem": {
        "energy_kj": Decimal("590"),
        "fat": Decimal("1.0"),
        "saturated_fat": Decimal("0.15"),
        "carbohydrates": Decimal("26.0"),
        "sugars": Decimal("0.5"),
        "protein": Decimal("5.5"),
        "salt": Decimal("0.80"),
    },
    # Aanvulling, geen NEVO-gegeven.
    "Tarwedesem": {
        "energy_kj": Decimal("590"),
        "fat": Decimal("1.0"),
        "saturated_fat": Decimal("0.15"),
        "carbohydrates": Decimal("26.0"),
        "sugars": Decimal("0.5"),
        "protein": Decimal("5.5"),
        "salt": Decimal("0.80"),
    },
    # Aanvulling, geen NEVO-gegeven.
    "Roggedesem": {
        "energy_kj": Decimal("560"),
        "fat": Decimal("0.8"),
        "saturated_fat": Decimal("0.10"),
        "carbohydrates": Decimal("25.0"),
        "sugars": Decimal("0.5"),
        "protein": Decimal("4.5"),
        "salt": Decimal("0.80"),
    },
    # NEVO 950
    "Bakkersgist": {
        "energy_kj": Decimal("275"),
        "fat": Decimal("0.4"),
        "saturated_fat": Decimal("0.1"),
        "carbohydrates": Decimal("1"),
        "sugars": Decimal("0"),
        "protein": Decimal("11.4"),
        "salt": Decimal("0.04"),
    },
    # NEVO 1025
    "Droge gist": {
        "energy_kj": Decimal("1650"),
        "fat": Decimal("6"),
        "saturated_fat": Decimal("0.8"),
        "carbohydrates": Decimal("36"),
        "sugars": Decimal("0"),
        "protein": Decimal("48"),
        "salt": Decimal("0.12"),
    },
    # NEVO 377
    "Suiker": {
        "energy_kj": Decimal("1700"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("100"),
        "sugars": Decimal("100"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 83
    "Eieren": {
        "energy_kj": Decimal("549"),
        "fat": Decimal("9.1"),
        "saturated_fat": Decimal("3.1"),
        "carbohydrates": Decimal("0.2"),
        "sugars": Decimal("0.2"),
        "protein": Decimal("12.3"),
        "salt": Decimal("0.38"),
    },
}


def populate_nutrition(apps, schema_editor):
    """Fill existing seed ingredients with NEVO nutrition values."""
    Tenant = apps.get_model("core", "Tenant")
    Ingredient = apps.get_model("recipes", "Ingredient")

    fields = ["energy_kj", "fat", "saturated_fat", "carbohydrates", "sugars", "protein", "salt"]

    for tenant in Tenant.objects.all():
        for name, values in NUTRITION_SEED.items():
            # Case-insensitive match per tenant
            ingredient = Ingredient.objects.filter(tenant=tenant, name__iexact=name).first()
            if ingredient is None:
                continue
            for field in fields:
                setattr(ingredient, field, values[field])
            ingredient.save(update_fields=fields)


def reverse_populate(apps, schema_editor):
    """Clear nutrition fields back to NULL."""
    Ingredient = apps.get_model("recipes", "Ingredient")
    Ingredient.objects.all().update(
        energy_kj=None,
        fat=None,
        saturated_fat=None,
        carbohydrates=None,
        sugars=None,
        protein=None,
        salt=None,
    )


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0020_add_nutrition_fields"),
    ]

    operations = [
        migrations.RunPython(populate_nutrition, reverse_populate),
    ]
