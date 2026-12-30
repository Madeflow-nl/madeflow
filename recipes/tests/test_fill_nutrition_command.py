"""Tests voor het management command ``fill_nutrition``.

Het command vult bestaande ingredienten met lege voedingswaarden uit de NEVO-tabel en synct
daarna de recepten die aan producten hangen. Deze tests pinnen het waarheids-contract:
alleen volledig lege ingredienten, nooit een andere tenant, en dry-run schrijft niets.
"""

from __future__ import annotations

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.constants import IngredientCategory
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.nutrition_data import NUTRITION_FIELDS


class FillNutritionCommandTests(MadeFlowTestCase):
    """Vullen, rapporteren en syncen binnen een tenant."""

    def setUp(self) -> None:
        super().setUp()
        # De seed levert al gevulde ingredienten; deze twee zijn nieuw en leeg.
        self.sesam = Ingredient.objects.create(
            tenant=self.tenant, name="Sesamzaad", category=IngredientCategory.OVERIG
        )
        self.kruiden = Ingredient.objects.create(
            tenant=self.tenant, name="Bloemen/kruiden", category=IngredientCategory.OVERIG
        )

    def _run(self, **opts: object) -> str:
        out = StringIO()
        call_command("fill_nutrition", tenant=self.tenant.slug, stdout=out, **opts)
        return out.getvalue()

    def test_vult_match_en_rapporteert_geen_match(self) -> None:
        output = self._run()

        self.sesam.refresh_from_db()
        self.kruiden.refresh_from_db()
        self.assertEqual(self.sesam.energy_kj, Decimal("2610"))
        for field in NUTRITION_FIELDS:
            self.assertIsNone(getattr(self.kruiden, field), field)
        self.assertIn("GEVULD Sesamzaad", output)
        self.assertIn("GEEN MATCH Bloemen/kruiden", output)

    def test_dry_run_schrijft_niets(self) -> None:
        output = self._run(dry_run=True)

        self.sesam.refresh_from_db()
        self.assertIsNone(self.sesam.energy_kj)
        self.assertIn("GEVULD Sesamzaad", output)
        self.assertIn("DRY-RUN", output)

    def test_tweede_run_vult_niets(self) -> None:
        self._run()

        output = self._run()

        self.assertNotIn("GEVULD", output)
        self.assertIn("0 gevuld", output)

    def test_deels_gevuld_wordt_overgeslagen(self) -> None:
        """Een bakker die zelf een veld invulde blijft leidend."""
        self.sesam.protein = Decimal("17.7")
        self.sesam.save(update_fields=["protein", "updated_at"])

        output = self._run()

        self.sesam.refresh_from_db()
        self.assertIsNone(self.sesam.energy_kj)
        self.assertIn("OVERGESLAGEN (deels gevuld) Sesamzaad", output)

    def test_oude_namen_worden_overgeslagen(self) -> None:
        Ingredient.objects.create(
            tenant=self.tenant, name="Walnoten (oud)", category=IngredientCategory.OVERIG
        )

        output = self._run()

        oud = Ingredient.objects.get(tenant=self.tenant, name="Walnoten (oud)")
        self.assertIsNone(oud.energy_kj)
        self.assertNotIn("Walnoten (oud)", output)

    def test_andere_tenant_blijft_onaangeraakt(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        hun_sesam = Ingredient.objects.create(
            tenant=andere, name="Sesamzaad", category=IngredientCategory.OVERIG
        )

        self._run()

        hun_sesam.refresh_from_db()
        self.assertIsNone(hun_sesam.energy_kj)

    def test_onbekende_tenant_geeft_commanderror(self) -> None:
        with self.assertRaises(CommandError):
            call_command("fill_nutrition", tenant="bestaat-niet", stdout=StringIO())

    def test_een_activity_log_per_echte_run_en_geen_bij_dry_run(self) -> None:
        self._run(dry_run=True)
        self.assertEqual(ActivityLog.objects.filter(action="nutrition_filled").count(), 0)

        self._run()

        logs = ActivityLog.objects.filter(tenant=self.tenant, action="nutrition_filled")
        self.assertEqual(logs.count(), 1)
        self.assertEqual(logs.first().changes["gevuld"], 1)  # type: ignore[union-attr]


class FillNutritionSyncTests(MadeFlowTestCase):
    """Na het vullen staat de tabel op het product, en alleen als het recept compleet is."""

    def setUp(self) -> None:
        super().setUp()
        self.sesam = Ingredient.objects.create(
            tenant=self.tenant, name="Sesamzaad", category=IngredientCategory.OVERIG
        )
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Sesambrood", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=self.sesam, percentage=Decimal("10")
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Sesambrood",
            recipe=self.recipe,
            recipe_synced_at=timezone.now(),
        )

    def test_compleet_recept_krijgt_tabel_op_het_product(self) -> None:
        call_command("fill_nutrition", tenant=self.tenant.slug, stdout=StringIO())

        self.product.refresh_from_db()
        self.assertIsNotNone(self.product.energy_kj)

    def test_ingredient_zonder_match_houdt_het_product_leeg(self) -> None:
        """Fail-closed in de keten: geen NEVO-match betekent geen tabel bij de klant."""
        kruiden = Ingredient.objects.create(
            tenant=self.tenant, name="Bloemen/kruiden", category=IngredientCategory.OVERIG
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=kruiden, percentage=Decimal("2")
        )

        call_command("fill_nutrition", tenant=self.tenant.slug, stdout=StringIO())

        self.product.refresh_from_db()
        for field in NUTRITION_FIELDS:
            self.assertIsNone(getattr(self.product, field), field)

    def test_nooit_gesynchroniseerd_product_blijft_ongemoeid(self) -> None:
        """De sync overschrijft ook ingrediententekst en allergenen; handwerk blijft staan."""
        handmatig = Product.objects.create(
            tenant=self.tenant,
            name="Handmatig Sesambrood",
            recipe=self.recipe,
            ingredients_text="Door de bakker zelf getypt",
            allergens=["gluten"],
        )

        out = StringIO()
        call_command("fill_nutrition", tenant=self.tenant.slug, stdout=out)

        handmatig.refresh_from_db()
        self.assertEqual(handmatig.ingredients_text, "Door de bakker zelf getypt")
        self.assertIsNone(handmatig.recipe_synced_at)
        self.assertNotIn("Handmatig Sesambrood", out.getvalue())

    def test_dry_run_noemt_de_producten_die_geraakt_worden(self) -> None:
        out = StringIO()
        call_command("fill_nutrition", tenant=self.tenant.slug, dry_run=True, stdout=out)

        self.assertIn("GESYNCT Sesambrood", out.getvalue())
