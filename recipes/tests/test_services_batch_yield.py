"""
Tests voor de batch-afleiding (COMMIT_2): stuksgewicht uit batch-grammen.

Golden cases uit het UI-anker (PLAN_BATCH_OPBRENGST_MOCKUP.html): boterkoek
4.389 g / 2%+10% verlies / 42 stuks, en amandelspijs 3.500 g als 1 "stuk".
Fail-closed: pct-only of grammen-loos weigert, nooit een stil stuksgewicht 0.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.batch_yield import derive_final_weight, stuksgewicht_uit


class DeriveFinalWeightGoldenCaseTests(MadeFlowTestCase):
    """De formule: batch-grammen / verliesfactor / default_quantity."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Batch-bloem", category="meel"
        )
        self.boter = Ingredient.objects.create(
            tenant=self.tenant, name="Batch-boter", category="vet"
        )

    def _gram_regel(self, recipe: Recipe, ingredient: Ingredient, grams: str) -> RecipeIngredient:
        return RecipeIngredient.objects.create(
            recipe=recipe, ingredient=ingredient, amount_grams=Decimal(grams)
        )

    def test_boterkoek_plaat_van_42_stuks(self) -> None:
        """4.389 g deeg, 2% + 10% verlies, 42 stuks -> 92,17 g per stuk."""
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Boterkoek",
            batch_invoer=True,
            default_quantity=42,
            production_loss=Decimal("2"),
            bake_loss=Decimal("10"),
        )
        self._gram_regel(recept, self.bloem, "3000")
        self._gram_regel(recept, self.boter, "1389")
        # 4389 x (0,98 x 0,90) / 42 = 92,169... -> 92,17
        self.assertEqual(derive_final_weight(recept), Decimal("92.17"))

    def test_amandelspijs_batch_is_1_stuk_van_batchgewicht(self) -> None:
        """Verbruik-artikel: 3.500 g, default_quantity=1, geen verlies -> 3.500 g."""
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Amandelspijs",
            batch_invoer=True,
            default_quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self._gram_regel(recept, self.boter, "3500")
        self.assertEqual(derive_final_weight(recept), Decimal("3500.00"))

    def test_component_grammen_tellen_mee_in_de_batch(self) -> None:
        """Gekoppeld subrecept-gewicht hoort bij de batch (zelfde som als de structuur)."""
        spijs = Recipe.objects.create(tenant=self.tenant, name="Spijs")
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Gevulde koek",
            batch_invoer=True,
            default_quantity=42,
            production_loss=Decimal("2"),
            bake_loss=Decimal("10"),
        )
        self._gram_regel(recept, self.bloem, "3000")
        RecipeComposition.objects.create(
            parent_recipe=recept, child_recipe=spijs, amount_grams=Decimal("1389")
        )
        self.assertEqual(derive_final_weight(recept), Decimal("92.17"))

    def test_tenant_default_verlies_cascade_geldt_ook_hier(self) -> None:
        """Zonder recept-override volgt de afleiding de tenant-defaults (resolve_recipe_loss)."""
        self.tenant.default_production_loss = Decimal("2")
        self.tenant.default_bake_loss = Decimal("10")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Boterkoek", batch_invoer=True, default_quantity=42
        )
        self._gram_regel(recept, self.bloem, "3000")
        self._gram_regel(recept, self.boter, "1389")
        self.assertEqual(derive_final_weight(recept), Decimal("92.17"))


class DeriveFinalWeightFailClosedTests(MadeFlowTestCase):
    """Geen grammen = geen batchgewicht = weigeren, nooit stil 0."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Batch-bloem", category="meel"
        )

    def test_pct_only_recept_wordt_geweigerd(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Pct-deeg", batch_invoer=True, default_quantity=10
        )
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=self.bloem, percentage=Decimal("100")
        )
        with self.assertRaises(ValidationError):
            derive_final_weight(recept)

    def test_recept_zonder_regels_wordt_geweigerd(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Leeg", batch_invoer=True, default_quantity=10
        )
        with self.assertRaises(ValidationError):
            derive_final_weight(recept)

    def test_opbrengst_kleiner_dan_1_wordt_geweigerd(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Boterkoek", batch_invoer=True, default_quantity=1
        )
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=self.bloem, amount_grams=Decimal("1000")
        )
        recept.default_quantity = 0  # niet opgeslagen; vangnet moet dit toch weigeren
        with self.assertRaises(ValidationError):
            derive_final_weight(recept)

    def test_absurd_grote_opbrengst_wordt_geweigerd(self) -> None:
        """COMMIT_6-misbruikscenario: afronding naar 0,00 mag nooit landen."""
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Onzin", batch_invoer=True, default_quantity=1_000_000
        )
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=self.bloem, amount_grams=Decimal("1000")
        )
        with self.assertRaises(ValidationError):
            derive_final_weight(recept)

    def test_onderdeel_zonder_koppel_gewicht_wordt_geweigerd(self) -> None:
        """Een gewichtloos onderdeel telt als 0 en zou de batch stil halveren."""
        voordeeg = Recipe.objects.create(tenant=self.tenant, name="Voordeeg")
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Zondagsbrood", batch_invoer=True, default_quantity=10
        )
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=self.bloem, amount_grams=Decimal("1000")
        )
        RecipeComposition.objects.create(
            parent_recipe=recept,
            child_recipe=voordeeg,
            percentage=Decimal("36"),
            amount_grams=None,
        )
        with self.assertRaises(ValidationError) as ctx:
            derive_final_weight(recept)
        self.assertIn("Voordeeg", str(ctx.exception))

    def test_onderdeel_met_koppel_gewicht_telt_gewoon_mee(self) -> None:
        """Het vangnet raakt de normale weg niet: gewicht aanwezig = afleiden."""
        voordeeg = Recipe.objects.create(tenant=self.tenant, name="Voordeeg")
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Zondagsbrood",
            batch_invoer=True,
            default_quantity=10,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=self.bloem, amount_grams=Decimal("1000")
        )
        RecipeComposition.objects.create(
            parent_recipe=recept,
            child_recipe=voordeeg,
            percentage=Decimal("36"),
            amount_grams=Decimal("360"),
        )
        self.assertEqual(derive_final_weight(recept), Decimal("136.00"))


class StuksgewichtUitTests(MadeFlowTestCase):
    """De enige formule, ook voor pas_toe zonder database (COMMIT_R6b)."""

    def test_formule_en_fail_closed(self) -> None:
        self.assertEqual(stuksgewicht_uit(Decimal("1820"), Decimal("1.1"), 11), Decimal("150.41"))
        with self.assertRaises(ValidationError):
            stuksgewicht_uit(Decimal("1820"), Decimal("1"), 0)
        with self.assertRaises(ValidationError):
            stuksgewicht_uit(Decimal("0.001"), Decimal("1"), 1)
