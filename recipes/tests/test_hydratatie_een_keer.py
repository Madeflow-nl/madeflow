"""Hydratatie één keer, in de motor (R7b, PLAN_RECEPT_EEN_REKENBRON).

Het weekwatervinkje reist mee in de payload; de motor rekent de werkende hydratatie (water zonder
weekwater, gedeeld door meel, over de hele boom) en het zijpaneel toont die uitkomst zonder eigen
som of query. De grammen veranderen niet: weekwater blijft in het deeg.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.bereken import Standaardbatch, bereken
from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.payload_io import build_payload_from_recipe
from recipes.services.calc.types import IngredientPayload
from recipes.services.recipe_detail_context import recipe_detail_context
from recipes.tests.calc_helpers import make_component as _comp
from recipes.tests.calc_helpers import make_ingredient as _ing
from recipes.tests.calc_helpers import make_payload as _payload


def _soakerdeeg(*, weekwater: bool) -> tuple[IngredientPayload, ...]:
    return (
        _ing("Bloem", ingredient_id=1, grams="1000", is_flour=True, category="meel"),
        _ing("Water", ingredient_id=2, grams="600", category="vloeistof"),
        replace(
            _ing("Water", ingredient_id=2, grams="200", category="vloeistof"),
            is_weekwater=weekwater,
        ),
    )


class HydratatieInDeMotorTests(SimpleTestCase):
    def test_weekwater_telt_niet_mee_in_de_hydratatie(self) -> None:
        met = compute_full_result(
            _payload(piece_weight="1800", ingredients=_soakerdeeg(weekwater=True))
        )
        zonder = compute_full_result(
            _payload(piece_weight="1800", ingredients=_soakerdeeg(weekwater=False))
        )
        self.assertEqual(met.hydration, Decimal("60.0"))
        self.assertEqual(zonder.hydration, Decimal("80.0"))

    def test_weekwater_blijft_in_de_grammen(self) -> None:
        met = compute_full_result(
            _payload(piece_weight="1800", ingredients=_soakerdeeg(weekwater=True))
        )
        self.assertEqual(met.total_dough_weight, Decimal("1800.00"))
        gram = sum(ing.grams for ing in met.components[0].ingredients)
        self.assertEqual(gram, Decimal("1800.00"))
        self.assertEqual(
            [i.is_weekwater for i in met.components[0].ingredients], [False, False, True]
        )

    def test_genest_subrecept_met_water_telt_mee(self) -> None:
        starter = _comp(
            "Starter",
            "voorbereiding",
            recipe_id=50,
            grams="400",
            ingredients=(
                _ing("Bloem", ingredient_id=1, grams="200", is_flour=True, category="meel"),
                _ing("Water", ingredient_id=2, grams="200", category="vloeistof"),
            ),
        )
        payload = _payload(
            piece_weight="2200",
            ingredients=_soakerdeeg(weekwater=True),
            components=(starter,),
        )
        resultaat = compute_full_result(payload)
        # (600 + 200) / (1000 + 200) = 66,7 %; de 200 g weekwater niet.
        self.assertEqual(resultaat.hydration, Decimal("66.7"))

    def test_deeg_zonder_meel_heeft_geen_hydratatie(self) -> None:
        payload = _payload(
            piece_weight="500",
            ingredients=(_ing("Water", ingredient_id=2, grams="500", category="vloeistof"),),
        )
        self.assertIsNone(compute_full_result(payload).hydration)


class HydratatieZijpaneelTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem H", category="meel")
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="Water H", category="vloeistof"
        )

    def _row(self, recipe: Recipe, ing: Ingredient, grams: str, order: int, **kw: bool) -> None:
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ing,
            amount_grams=Decimal(grams),
            input_mode="gram",
            display_order=order,
            **kw,
        )

    def _brood(self) -> Recipe:
        starter = Recipe.objects.create(tenant=self.tenant, name="H Starter", input_mode="gram")
        self._row(starter, self.bloem, "1000", 0, is_flour=True)
        self._row(starter, self.water, "1000", 1)
        root = Recipe.objects.create(
            tenant=self.tenant,
            name="H Soakerbrood",
            input_mode="gram",
            final_weight=Decimal("19000"),
            default_quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self._row(root, self.bloem, "10000", 0, is_flour=True)
        self._row(root, self.water, "6000", 1)
        self._row(root, self.water, "1000", 2, is_weekwater=True)
        RecipeComposition.objects.create(
            parent_recipe=root,
            child_recipe=starter,
            role="voorbereiding",
            amount_grams=Decimal("2000"),
            display_order=0,
        )
        return root

    def test_payload_draagt_het_weekwatervinkje(self) -> None:
        payload = build_payload_from_recipe(self._brood(), 1, Decimal("19000"))
        self.assertEqual([i.is_weekwater for i in payload.ingredients], [False, False, True])

    def test_zijpaneel_toont_de_hydratatie_van_de_motor(self) -> None:
        root = self._brood()
        motor = bereken(root, Standaardbatch())
        paneel = recipe_detail_context(root, self.tenant)["hydration_summary"]

        # (6.000 + 1.000 starter) / 11.000 = 63,6 %; 1.000 g weekwater niet.
        self.assertEqual(motor.total_hydration, Decimal("63.6"))
        self.assertEqual(paneel["percentage"], str(motor.total_hydration))
        self.assertTrue(paneel["has_weekwater"])
        self.assertEqual(paneel["weekwater_grams"], "1000")

    def test_grammen_veranderen_niet(self) -> None:
        motor = bereken(self._brood(), Standaardbatch())
        self.assertEqual(motor.total_dough_weight, Decimal("19000.00"))
        water = sum(
            ing.grams
            for comp in motor.components
            for ing in comp.ingredients
            if ing.ingredient_name == "Water H"
        )
        # 6.000 werkend + 1.000 weekwater + 1.000 uit de starter: het weekwater blijft in het deeg.
        self.assertEqual(water, Decimal("8000.00"))
