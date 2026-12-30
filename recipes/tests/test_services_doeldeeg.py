"""Eén doeldeeg voor alles wat "de batch" van een recept nodig heeft (COMMIT_6).

Kostprijs per batch, de versiemeting en de rekencontrole rekenen met aantal x stuksgewicht x
verlies. De kuip (een los batchgewicht bij per stuk) bestaat niet meer (PLAN_RECEPT_STUK_OF_BATCH,
besluit 1c): een nieuw gramrecept zonder stuksgewicht wordt per batch (besluit sessie-manager
5 dec 2026, 1a).
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.doeldeeg import doeldeeg, variant_met_eigen_regels
from recipes.services.recept_versie_grammen import meet_recept_grammen
from recipes.services.recipe_detail_context import recipe_detail_context
from recipes.services.rekencontrole import _meet_recept


class DoeldeegTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Recipe.objects.create(
            tenant=self.tenant,
            name="Testbrood",
            final_weight=Decimal("800"),
            default_quantity=12,
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
            input_mode="pct",
        )
        self.regels = {}
        for volgorde, (naam, pct, meel) in enumerate(
            (("Tarwebloem", "100", True), ("Water / H2O", "65", False), ("Zout", "2", False))
        ):
            ingredient = Ingredient.objects.get(tenant=self.tenant, name=naam)
            ingredient.cost_per_kg = Decimal("1.00")
            ingredient.save(update_fields=["cost_per_kg"])
            self.regels[naam] = RecipeIngredient.objects.create(
                recipe=self.brood,
                ingredient=ingredient,
                percentage=Decimal(pct),
                is_flour=meel,
                display_order=volgorde,
            )

    def test_doeldeeg_is_het_aantal_keer_stuksgewicht_keer_verlies(self) -> None:
        # 12 x 800 / 0,85 = 11.294,12 g (verlies is een percentage van het deeg).
        self.assertEqual(doeldeeg(self.brood), Decimal("11294.12"))

    def test_zonder_stuksgewicht_is_er_geen_doeldeeg(self) -> None:
        voordeeg = Recipe.objects.create(tenant=self.tenant, name="Testvoordeeg")
        self.assertIsNone(doeldeeg(voordeeg))

    def test_kostprijs_versiemeting_en_rekencontrole_meten_dezelfde_batch(self) -> None:
        kosten = recipe_detail_context(self.brood, self.tenant)["cost_summary"]
        self.assertEqual(kosten["batch_cost"], "11.29")
        # Sinds R5 rekenen kostprijs en versiemeting op de batch (de som van de regels, 11.294,11 g
        # na afronding per regel); de rekencontrole (meetinstrument, R99) rekent de motor vooruit
        # op aantal x stuk x verlies. Ze liggen op 0,01 g bij elkaar.
        doel = kosten["doel_deeg"]
        self.assertEqual(meet_recept_grammen(self.brood)["totaal_deeg"], doel)
        for meting in (doel, _meet_recept(self.brood)["totaal_deeg"]):
            self.assertAlmostEqual(Decimal(meting), Decimal("11294.12"), delta=Decimal("0.01"))
        self.assertNotIn("kuip", meet_recept_grammen(self.brood))


class VariantMetEigenRegelsTests(MadeFlowTestCase):
    """Welke recepten bij aanmaken niet stil per batch worden (plan "Recepten: één rekenbron")."""

    def setUp(self) -> None:
        super().setUp()
        from recipes.models import RecipeComposition

        self.basis = Recipe.objects.create(tenant=self.tenant, name="Slot-basisdeeg")
        self.soaker = Recipe.objects.create(tenant=self.tenant, name="Slot-soaker")
        self.variant = Recipe.objects.create(tenant=self.tenant, name="Slot-variant")
        RecipeComposition.objects.create(
            parent_recipe=self.variant, child_recipe=self.basis, role="basisdeeg"
        )

    def test_alleen_een_basisdeeg_of_geen_basisdeeg_is_open(self) -> None:

        self.assertFalse(variant_met_eigen_regels(self.variant))
        self.assertFalse(variant_met_eigen_regels(self.basis))

    def test_eigen_regel_of_ander_koppel_naast_het_basisdeeg_zet_hem_op_slot(self) -> None:
        from recipes.models import RecipeComposition

        koppel = RecipeComposition.objects.create(
            parent_recipe=self.variant, child_recipe=self.soaker, role="voorbereiding"
        )
        self.assertTrue(variant_met_eigen_regels(self.variant))
        koppel.delete()
        zout = Ingredient.objects.create(tenant=self.tenant, name="Slot-zout")
        RecipeIngredient.objects.create(
            recipe=self.variant, ingredient=zout, percentage=Decimal("2")
        )
        self.assertTrue(variant_met_eigen_regels(self.variant))
        # Een gewoon recept met een voordeeg (geen basisdeeg) blijft open.
        RecipeComposition.objects.create(
            parent_recipe=self.basis, child_recipe=self.soaker, role="voorbereiding"
        )
        self.assertFalse(variant_met_eigen_regels(self.basis))
