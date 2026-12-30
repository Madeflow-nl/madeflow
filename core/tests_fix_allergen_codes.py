"""Tests voor de fix_allergen_codes management-command (core).

Dekt zowel Ingredient (drop_unknown=False, bestaand gedrag, geport uit
recipes) als Product (drop_unknown=True, niet-allergenen droppen).
"""

from __future__ import annotations

from io import StringIO

from django.core.management import call_command

from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.constants import IngredientCategory
from recipes.models import Ingredient


class FixAllergenCodesIngredientTests(MadeFlowTestCase):
    """Ingredient-gedrag ongewijzigd na verplaatsing naar de gedeelde helper."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem_with_subtype = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestBloemSubtype",
            category=IngredientCategory.BLOEM,
            allergens=["gluten (tarwe)"],
        )
        self.bloem_with_multiple = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestMix",
            category=IngredientCategory.BLOEM,
            allergens=["gluten (tarwe)", "gluten (haver)", "ei"],
        )
        self.melk_label = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestMelk",
            category=IngredientCategory.OVERIG,
            allergens=["melk"],
        )
        self.already_correct = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestCleaneTarwe",
            category=IngredientCategory.BLOEM,
            allergens=["gluten"],
        )
        self.no_allergens = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestWater",
            category=IngredientCategory.OVERIG,
            allergens=[],
        )

    def test_dry_run_does_not_modify(self) -> None:
        out = StringIO()
        call_command("fix_allergen_codes", "--dry-run", stdout=out)
        self.bloem_with_subtype.refresh_from_db()
        self.assertEqual(self.bloem_with_subtype.allergens, ["gluten (tarwe)"])
        self.assertIn("Dry-run klaar", out.getvalue())

    def test_apply_maps_subtype_to_root(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        self.bloem_with_subtype.refresh_from_db()
        self.assertEqual(self.bloem_with_subtype.allergens, ["gluten"])

    def test_apply_dedups_multiple_subtypes(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        self.bloem_with_multiple.refresh_from_db()
        self.assertEqual(self.bloem_with_multiple.allergens, ["eggs", "gluten"])

    def test_apply_maps_dutch_label(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        self.melk_label.refresh_from_db()
        self.assertEqual(self.melk_label.allergens, ["milk"])

    def test_apply_leaves_correct_codes_untouched(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        self.already_correct.refresh_from_db()
        self.assertEqual(self.already_correct.allergens, ["gluten"])

    def test_apply_skips_empty_allergens(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        self.no_allergens.refresh_from_db()
        self.assertEqual(self.no_allergens.allergens, [])

    def test_unmapped_codes_are_warned_and_kept(self) -> None:
        # drop_unknown=False voor Ingredient: onbekende term blijft staan
        mystery = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestMystery",
            category=IngredientCategory.OVERIG,
            allergens=["onbekend (mystery)"],
        )
        out = StringIO()
        call_command("fix_allergen_codes", "--dry-run", stdout=out)
        self.assertIn("Onbekende codes", out.getvalue())
        self.assertIn("onbekend (mystery)", out.getvalue())
        # geen wijziging na echte run: blijft staan
        call_command("fix_allergen_codes", stdout=StringIO())
        mystery.refresh_from_db()
        self.assertEqual(mystery.allergens, ["onbekend (mystery)"])


class FixAllergenCodesProductTests(MadeFlowTestCase):
    """Product-allergenen normaliseren met drop_unknown=True."""

    def setUp(self) -> None:
        super().setUp()
        # Product.save() normaliseert allergenen sinds COMMIT_3, dus vieze
        # data kan niet meer via de ORM-create binnenkomen. We schrijven de
        # ongeldige codes daarom met .update() (bypass save), exact zoals de
        # tenant-kopie-import dat deed vóór het vangnet bestond - dit zijn
        # precies de bestaande prod-rijen die de command moet opschonen.
        self.dutch_term = Product.objects.create(tenant=self.tenant, name="Springrol")
        self.with_non_allergen = Product.objects.create(tenant=self.tenant, name="Kaneelbroodje")
        self.already_correct = Product.objects.create(tenant=self.tenant, name="Volkoren")
        self.no_allergens = Product.objects.create(tenant=self.tenant, name="Water")
        Product.objects.filter(pk=self.dutch_term.pk).update(allergens=["tarwe"])
        Product.objects.filter(pk=self.with_non_allergen.pk).update(allergens=["kaneel", "gluten"])
        Product.objects.filter(pk=self.already_correct.pk).update(allergens=["gluten", "milk"])
        for p in (self.dutch_term, self.with_non_allergen, self.already_correct):
            p.refresh_from_db()

    def test_dutch_term_maps_to_code(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        self.dutch_term.refresh_from_db()
        self.assertEqual(self.dutch_term.allergens, ["gluten"])

    def test_non_allergen_dropped(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        self.with_non_allergen.refresh_from_db()
        self.assertEqual(self.with_non_allergen.allergens, ["gluten"])

    def test_valid_product_byte_identical(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        self.already_correct.refresh_from_db()
        self.assertEqual(self.already_correct.allergens, ["gluten", "milk"])

    def test_empty_allergens_untouched(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        self.no_allergens.refresh_from_db()
        self.assertEqual(self.no_allergens.allergens, [])

    def test_dry_run_does_not_modify(self) -> None:
        out = StringIO()
        call_command("fix_allergen_codes", "--dry-run", stdout=out)
        self.dutch_term.refresh_from_db()
        self.assertEqual(self.dutch_term.allergens, ["tarwe"])
        self.assertIn("Dry-run klaar", out.getvalue())

    def test_idempotent(self) -> None:
        call_command("fix_allergen_codes", stdout=StringIO())
        out = StringIO()
        call_command("fix_allergen_codes", stdout=out)
        self.assertIn("Niets te wijzigen", out.getvalue())
        self.dutch_term.refresh_from_db()
        self.assertEqual(self.dutch_term.allergens, ["gluten"])
