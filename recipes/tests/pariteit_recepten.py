"""Zes receptvormen voor de pariteit tussen het receptscherm en de rekenmotor.

Gedeeld door ``test_scherm_pariteit.py`` (bouwt ze in de testdatabase) en, via de fixture
``tests-browser/fixtures/recept-pariteit.json``, door ``recipe-pariteit.spec.js``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient


def _regels(
    recipe: Recipe, tenant: Any, regels: list[tuple[str, str | None, str | None, bool]]
) -> None:
    for volgorde, (naam, pct, gram, meel) in enumerate(regels):
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=Ingredient.objects.get_or_create(tenant=tenant, name=naam)[0],
            percentage=Decimal(pct) if pct else None,
            amount_grams=Decimal(gram) if gram else None,
            input_mode="pct" if pct and not gram else "gram",
            is_flour=meel,
            display_order=volgorde,
        )


def bouw_pariteitsrecepten(tenant: Any) -> dict[str, Recipe]:
    """Maak de zes vormen aan en geef ze terug op naam van het geval."""

    def recept(naam: str, **velden: Any) -> Recipe:
        basis: dict[str, Any] = {
            "final_weight": Decimal("800"),
            "default_quantity": 12,
            "production_loss": Decimal("10"),
            "bake_loss": Decimal("5"),
            "input_mode": "pct",
        }
        return Recipe.objects.create(tenant=tenant, name=naam, **{**basis, **velden})

    alleen_procenten = recept("Pariteit procenten")
    _regels(
        alleen_procenten,
        tenant,
        [
            ("Tarwebloem", "100", None, True),
            ("Water / H2O", "65", None, False),
            ("Zout", "2", None, False),
        ],
    )

    met_grammen = recept("Pariteit grammen", input_mode="gram")
    _regels(
        met_grammen,
        tenant,
        [
            ("Tarwebloem", "100", "500", True),
            ("Water / H2O", "68", "340", False),
            ("Zout", "2.2", "11", False),
        ],
    )

    voordeeg = Recipe.objects.create(tenant=tenant, name="Pariteit voordeeg", input_mode="pct")
    _regels(
        voordeeg, tenant, [("Tarwebloem", "100", None, True), ("Water / H2O", "100", None, False)]
    )
    met_voordeeg = recept("Pariteit met voordeeg")
    _regels(
        met_voordeeg,
        tenant,
        [
            ("Tarwebloem", "100", None, True),
            ("Water / H2O", "55", None, False),
            ("Zout", "2.5", None, False),
        ],
    )
    RecipeComposition.objects.create(
        parent_recipe=met_voordeeg,
        child_recipe=voordeeg,
        role="voorbereiding",
        is_main_dough_ingredient=True,
        percentage=Decimal("36"),
    )

    basisdeeg = recept("Pariteit basisdeeg")
    _regels(
        basisdeeg,
        tenant,
        [
            ("Tarwebloem", "100", None, True),
            ("Water / H2O", "62", None, False),
            ("Zout", "2", None, False),
        ],
    )
    variant = recept("Pariteit variant", final_weight=Decimal("600"))
    RecipeComposition.objects.create(
        parent_recipe=variant, child_recipe=basisdeeg, role="basisdeeg"
    )
    _regels(variant, tenant, [("Rozijnen", "25", None, False)])

    zonder_bloem = recept("Pariteit zonder bloem", input_mode="gram", final_weight=Decimal("250"))
    _regels(
        zonder_bloem,
        tenant,
        [("Rozijnen", None, "585", False), ("Water / H2O", None, "1000", False)],
    )

    # Variant met twee eigen regels (Rozijnen en Noten), als laatste: de ids van de andere
    # gevallen blijven gelijk. Het scherm krijgt zijn rekenblad van de server (6 dec 2026).
    variant_noten = recept("Pariteit variant met noten", final_weight=Decimal("600"))
    RecipeComposition.objects.create(
        parent_recipe=variant_noten, child_recipe=basisdeeg, role="basisdeeg"
    )
    _regels(variant_noten, tenant, [("Rozijnen", "25", None, False), ("Noten", "10", None, False)])

    return {
        "basisdeeg_variant_noten": variant_noten,
        "alleen_procenten": alleen_procenten,
        "met_grammen": met_grammen,
        "met_voordeeg": met_voordeeg,
        "basisdeeg_variant": variant,
        "zonder_bloem": zonder_bloem,
    }
