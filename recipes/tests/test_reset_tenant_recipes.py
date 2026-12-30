"""Tests voor reset_tenant_recipes management command.

Veiligheidseisen: --confirm moet exact matchen, geblokkeerde slugs
afgewezen, andere tenants onaangeroerd, dry-run wijzigt niks.
"""

from __future__ import annotations

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from core.models import Tenant
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeCategory,
    RecipeIngredient,
)


class ResetTenantRecipesTests(TestCase):
    """Veiligheidsgedrag + happy path van reset_tenant_recipes."""

    def setUp(self) -> None:
        self.target_tenant = Tenant.objects.create(
            name="Doel Tenant",
            slug="doel",
            domain="doel.example.com",
        )
        self.other_tenant = Tenant.objects.create(
            name="Andere Tenant",
            slug="andere",
            domain="andere.example.com",
        )

        # Doel-tenant: 2 ingrediënten, 1 categorie, 1 recept
        self.doel_ing = Ingredient.objects.create(
            tenant=self.target_tenant,
            name="Tarwebloem",
            category="bloem",
        )
        self.doel_cat = RecipeCategory.objects.create(
            tenant=self.target_tenant,
            name="Brood",
        )
        self.doel_recipe = Recipe.objects.create(
            tenant=self.target_tenant,
            name="Te Wipen Recept",
            category=self.doel_cat,
        )
        RecipeIngredient.objects.create(
            recipe=self.doel_recipe,
            ingredient=self.doel_ing,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )

        # Andere tenant: onaangeroerd
        self.other_ing = Ingredient.objects.create(
            tenant=self.other_tenant,
            name="Roggemeel",
            category="bloem",
        )
        self.other_recipe = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Onschuldig Recept",
        )

    def test_wipe_without_confirm_fails(self) -> None:
        """Zonder --confirm raist CommandError (verplicht argument)."""
        with self.assertRaises(CommandError):
            call_command("reset_tenant_recipes", f"--tenant-id={self.target_tenant.id}")

    def test_wipe_wrong_confirm_fails(self) -> None:
        """Verkeerde --confirm raist CommandError zonder te wipen."""
        with self.assertRaises(CommandError) as cm:
            call_command(
                "reset_tenant_recipes",
                f"--tenant-id={self.target_tenant.id}",
                "--confirm=Foutive Naam",
                "--skip-seed",
            )
        self.assertIn("match niet", str(cm.exception))
        # Data onaangeroerd
        self.assertEqual(Recipe.objects.filter(tenant=self.target_tenant).count(), 1)

    @override_settings(RECIPE_RESET_PROTECTED_SLUGS=["beschermd"])
    def test_blocked_slug_fails(self) -> None:
        """Tenants met slug in RECIPE_RESET_PROTECTED_SLUGS mogen niet gewiped worden."""
        prod_tenant = Tenant.objects.create(
            name="Productie",
            slug="beschermd",
            domain="beschermd.example.com",
        )
        Recipe.objects.create(tenant=prod_tenant, name="Blijft")
        with self.assertRaises(CommandError) as cm:
            call_command(
                "reset_tenant_recipes",
                f"--tenant-id={prod_tenant.id}",
                "--confirm=Productie",
                "--skip-seed",
            )
        self.assertIn("blokkade-lijst", str(cm.exception))
        self.assertEqual(Recipe.objects.filter(tenant=prod_tenant).count(), 1)

    @override_settings(RECIPE_RESET_PROTECTED_SLUGS=[])
    def test_geen_ingebakken_slugs_in_blokkade(self) -> None:
        """De blokkade komt uit de instelling, niet uit vaste slugs in de code."""
        tenant = Tenant.objects.create(
            name="Gewone bakker", slug="korenschoof", domain="b.example.com"
        )
        call_command(
            "reset_tenant_recipes",
            f"--tenant-id={tenant.id}",
            "--confirm=Gewone bakker",
            "--skip-seed",
            "--dry-run",
            stdout=StringIO(),
        )

    def test_dry_run_does_not_touch_data(self) -> None:
        """--dry-run toont counts maar wipe niet."""
        call_command(
            "reset_tenant_recipes",
            f"--tenant-id={self.target_tenant.id}",
            f"--confirm={self.target_tenant.name}",
            "--dry-run",
            stdout=StringIO(),
        )
        self.assertEqual(Recipe.objects.filter(tenant=self.target_tenant).count(), 1)
        self.assertEqual(Ingredient.objects.filter(tenant=self.target_tenant).count(), 1)

    def test_wipe_skip_seed(self) -> None:
        """Wipe zonder seed laat tenant-recipes leeg maar andere tenant intact."""
        call_command(
            "reset_tenant_recipes",
            f"--tenant-id={self.target_tenant.id}",
            f"--confirm={self.target_tenant.name}",
            "--skip-seed",
            stdout=StringIO(),
        )
        # Doel-tenant leeg
        self.assertEqual(Recipe.objects.filter(tenant=self.target_tenant).count(), 0)
        self.assertEqual(
            RecipeIngredient.objects.filter(recipe__tenant=self.target_tenant).count(), 0
        )
        self.assertEqual(Ingredient.objects.filter(tenant=self.target_tenant).count(), 0)
        self.assertEqual(RecipeCategory.objects.filter(tenant=self.target_tenant).count(), 0)
        # Andere tenant onaangeroerd
        self.assertEqual(Recipe.objects.filter(tenant=self.other_tenant).count(), 1)
        self.assertEqual(Ingredient.objects.filter(tenant=self.other_tenant).count(), 1)

    def test_wipe_and_seed_happy_path(self) -> None:
        """Wipe + seed vervangt doel-tenant data met golden recipes."""
        call_command(
            "reset_tenant_recipes",
            f"--tenant-id={self.target_tenant.id}",
            f"--confirm={self.target_tenant.name}",
            stdout=StringIO(),
        )
        # Oude recept is weg
        self.assertFalse(
            Recipe.objects.filter(tenant=self.target_tenant, name="Te Wipen Recept").exists()
        )
        # Golden recepten geladen (minimaal 1 bekend recept)
        self.assertTrue(
            Recipe.objects.filter(tenant=self.target_tenant, name="Liberte").exists(),
            "Golden Liberte zou aanwezig moeten zijn na seed",
        )
        # Ingrediënten van golden zijn er
        self.assertGreater(
            Ingredient.objects.filter(tenant=self.target_tenant).count(),
            1,
            "Meerdere ingrediënten uit golden-export verwacht",
        )
        # Andere tenant niet geraakt
        self.assertEqual(Recipe.objects.filter(tenant=self.other_tenant).count(), 1)

    def test_transaction_rollback_on_error(self) -> None:
        """Als seed faalt, blijft doel-tenant in pre-wipe staat (atomic transaction)."""
        # Force een fout door de golden path te breken via monkeypatch
        from unittest.mock import patch

        with (
            patch(
                "recipes.management.commands.reset_tenant_recipes.load_golden_recipes",
                side_effect=RuntimeError("seed gefaald"),
            ),
            self.assertRaises(RuntimeError),
        ):
            call_command(
                "reset_tenant_recipes",
                f"--tenant-id={self.target_tenant.id}",
                f"--confirm={self.target_tenant.name}",
                stdout=StringIO(),
            )
        # Pre-wipe state intact door transaction rollback
        self.assertEqual(Recipe.objects.filter(tenant=self.target_tenant).count(), 1)
        self.assertEqual(Ingredient.objects.filter(tenant=self.target_tenant).count(), 1)
