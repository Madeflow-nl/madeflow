"""Een variant met een eigen subrecept, zoals F87 Rozijnenbrood op test (1558: basisdeeg 1543 plus
rozijnenweek 1559), en dezelfde variant zonder subrecept.

Gedeeld door ``test_variant_basisdeeg_schermlijst.py`` (bouwt ze en schrijft met
``UPDATE_SCHERMLIJST=1`` het detail-antwoord en het rekenblad naar
``tests-browser/fixtures/schermlijst-variant-basisdeeg.json``) en door
``tests-browser/unit/recipe-variant-basisdeeg-schermlijst.spec.js`` (neemt de lijst van het scherm op).

Ronde getallen: het basisdeeg 1.670 g (meel 1.000 g op 167 %), de week 360 g = 36 % van dat meel.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from recipes.constants import Rekenwijze
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient

D = Decimal


def _regel(
    recept: Recipe, tenant: Any, naam: str, getal: str, volgorde: int, **velden: Any
) -> None:
    RecipeIngredient.objects.create(
        recipe=recept,
        ingredient=Ingredient.objects.get_or_create(tenant=tenant, name=naam)[0],
        display_order=volgorde,
        **{("amount_grams" if recept.rekenwijze == Rekenwijze.GRAM else "percentage"): D(getal)},
        **velden,
    )


def bouw(tenant: Any, achter: str = "") -> dict[str, Recipe]:
    """Basisdeeg, rozijnenweek en twee varianten: ``met_week`` (2.030 g) en ``zonder_week``."""
    basis = Recipe.objects.create(
        tenant=tenant, name=f"VB basisdeeg{achter}", rekenwijze=Rekenwijze.PCT, batch_g=D("1670")
    )
    _regel(basis, tenant, "Tarwebloem", "100", 0, is_flour=True)
    _regel(basis, tenant, "Water", "65", 1)
    _regel(basis, tenant, "Zout", "2", 2)

    week = Recipe.objects.create(
        tenant=tenant, name=f"VB rozijnenweek{achter}", rekenwijze=Rekenwijze.GRAM, batch_g=D("360")
    )
    _regel(week, tenant, "Rozijnen", "300", 0)
    _regel(week, tenant, "Water", "60", 1)

    def variant(naam: str, batch: str) -> Recipe:
        r = Recipe.objects.create(
            tenant=tenant, name=naam, rekenwijze=Rekenwijze.PCT, batch_g=D(batch)
        )
        RecipeComposition.objects.create(
            parent_recipe=r, child_recipe=basis, role="basisdeeg", rekenwijze=Rekenwijze.REST
        )
        return r

    met_week = variant(f"VB variant met week{achter}", "2030")
    RecipeComposition.objects.create(
        parent_recipe=met_week,
        child_recipe=week,
        role="voorbereiding",
        rekenwijze=Rekenwijze.PCT,
        percentage=D("36"),
        display_order=1,
    )
    zonder_week = variant(f"VB variant zonder week{achter}", "1670")
    return {"met_week": met_week, "zonder_week": zonder_week}
