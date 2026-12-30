"""Tests voor het Supplier-model + de Ingredient.is_organic-vlag (sourcing C1)."""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Supplier


class SupplierModelTests(MadeFlowTestCase):
    def test_supplier_is_tenant_scoped(self) -> None:
        """Een Supplier hoort bij een tenant en is via for_tenant vindbaar."""
        supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba")

        scoped = Supplier.objects.for_tenant(self.tenant)

        self.assertIn(supplier, scoped)
        self.assertEqual(supplier.tenant, self.tenant)

    def test_supplier_name_unique_per_tenant(self) -> None:
        """Twee leveranciers met dezelfde naam binnen een tenant mag niet."""
        Supplier.objects.create(tenant=self.tenant, name="Meneba")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Supplier.objects.create(tenant=self.tenant, name="Meneba")

    def test_skal_number_is_optional(self) -> None:
        """Skal-nummer is optioneel (alleen noteren)."""
        supplier = Supplier.objects.create(tenant=self.tenant, name="Zeelandia")

        self.assertEqual(supplier.skal_number, "")


class IngredientIsOrganicTests(MadeFlowTestCase):
    def test_is_organic_defaults_to_false(self) -> None:
        """Nieuwe ingredienten zijn standaard niet-biologisch."""
        ingredient = Ingredient.objects.create(tenant=self.tenant, name="C1-testbloem")

        self.assertFalse(ingredient.is_organic)

    def test_is_organic_can_be_set(self) -> None:
        """is_organic kan op True worden gezet (bio-ingredient)."""
        ingredient = Ingredient.objects.create(
            tenant=self.tenant, name="C1-bio-testbloem", is_organic=True
        )

        ingredient.refresh_from_db()
        self.assertTrue(ingredient.is_organic)
