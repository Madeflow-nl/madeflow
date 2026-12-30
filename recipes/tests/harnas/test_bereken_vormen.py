"""``bereken`` over alle vormen van het harnas: Standaardbatch = het receptscherm op ``batch_g``
(R5), Batch = de motor op het doel, en de proefset-stelling naar rato (COMMIT_R2a). Alleen
verzonnen recepten."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.batch_vullen import heeft_gewicht, opgeslagen_uitkomst, vul_batch_g
from recipes.services.calc.bereken import (
    Batch,
    GeenBatch,
    Standaardbatch,
    batch_som,
    bereken,
    stuks_van_de_batch,
)
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.recipe_calc import CalculationResult
from recipes.tests.harnas.hulp import productie
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen


def grammen(uitkomst: CalculationResult) -> list[tuple[int, int | None, Decimal]]:
    return [
        (comp.recipe_id, ing.regel_id, ing.grams)
        for comp in uitkomst.components
        for ing in comp.ingredients
    ]


def naar_rato(
    standaard: CalculationResult, bestelling: CalculationResult, tolerantie: float = 0.5
) -> bool:
    """De proefset-stelling (P3): elke regel van de bestelling is de standaardbatch naar rato."""
    if standaard.total_dough_weight <= 0:
        return False
    factor = bestelling.total_dough_weight / standaard.total_dough_weight
    a, b = grammen(standaard), grammen(bestelling)
    if [(r, i) for r, i, _ in a] != [(r, i) for r, i, _ in b]:
        return False
    return all(
        abs(float(ga * factor - gb)) <= tolerantie
        for (_, _, ga), (_, _, gb) in zip(a, b, strict=False)
    )


def rato(tenant: Any) -> Recipe:
    recept = Recipe.objects.create(
        tenant=tenant, name="Rato", final_weight=Decimal("100"), default_quantity=42
    )
    RecipeIngredient.objects.create(
        recipe=recept,
        ingredient=Ingredient.objects.get(tenant=tenant, name="Tarwebloem"),
        percentage=100,
        amount_grams=Decimal("4200"),
        input_mode="gram",
        is_flour=True,
    )
    return recept


class BerekenVormenTests(MadeFlowTestCase):
    def test_standaardbatch_op_batch_g_is_het_scherm_van_voor_r5(self) -> None:
        """R5: het scherm rekent op ``batch_g``. Gevuld zoals R3 het vulde, is dat per regel op
        0,01 g wat het scherm vóór R5 toonde (de batch van de opgeslagen getallen); zonder enig
        gewicht is er geen batch."""
        recepten = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        for recept in recepten.values():
            leg_rekenwijze_vast(recept)
        for naam, recept in recepten.items():
            with self.subTest(vorm=naam):
                if not heeft_gewicht(recept):
                    with self.assertRaises(GeenBatch):
                        bereken(recept, Standaardbatch())
                    continue
                oud = grammen(opgeslagen_uitkomst(recept))
                self.assertTrue(vul_batch_g(recept))
                nieuw = grammen(bereken(recept, Standaardbatch()))
                self.assertEqual([(r, i) for r, i, _ in nieuw], [(r, i) for r, i, _ in oud])
                for (_, regel, a), (_, _, b) in zip(nieuw, oud, strict=True):
                    self.assertLessEqual(abs(a - b), Decimal("0.01"), regel)
                # De som is de batch (zonder een koppel zonder hoeveelheid, zoals pas_toe).
                uitkomst = bereken(recept, Standaardbatch())
                leeg = frozenset(
                    RecipeComposition.objects.filter(percentage=None, amount_grams=None)
                    .exclude(role=ComponentRole.BASISDEEG)
                    .values_list("parent_recipe_id", "child_recipe_id")
                )
                som = batch_som(uitkomst, leeg)
                self.assertLessEqual(abs(som - Decimal(recept.batch_g or 0)), Decimal("0.01"))

    def test_batch_is_de_motor_op_het_doel(self) -> None:
        for naam, recept in bouw_vormen(self.tenant).items():
            with self.subTest(vorm=naam):
                uitkomst = bereken(recept, Batch(Decimal("2500")))
                per: dict[str, float] = {}
                for comp in uitkomst.components:
                    for ing in comp.ingredients:
                        per[ing.ingredient_name] = round(
                            per.get(ing.ingredient_name, 0.0) + float(ing.grams), 2
                        )
                self.assertEqual(per, productie(recept, Decimal("2500")))

    def test_naar_rato_herkent_een_geschaalde_bestelling(self) -> None:
        recept = rato(self.tenant)
        standaard = bereken(recept, Standaardbatch())
        self.assertTrue(naar_rato(standaard, bereken(recept, Batch(Decimal("8400")))))
        self.assertTrue(naar_rato(standaard, stuks_van_de_batch(recept, 7)))

    def test_ongeldige_vragen_falen_aan_de_buitendeur(self) -> None:
        recept = rato(self.tenant)
        for stuks in (0, -1):
            with self.assertRaises(ValidationError):
                stuks_van_de_batch(recept, stuks)
        for doel in (Decimal("0"), Decimal("-5")):
            with self.assertRaises(ValidationError):
                Batch(doel)
        with self.assertRaises(TypeError):
            bereken(recept, {"stuks": 3})  # type: ignore[arg-type]
