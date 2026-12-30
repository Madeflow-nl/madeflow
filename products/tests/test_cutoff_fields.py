"""Modelveld-tests voor de besteltijd-override (COMMIT_2).

Dekt alleen de velden + caps. Resolutie-gedrag (cascade, floor-check) komt
in COMMIT_3/4 en wordt daar getest.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import PriceCategory, Product


class PriceCategoryCutoffFieldsTest(MadeFlowTestCase):
    def _category(self) -> PriceCategory:
        return PriceCategory.objects.create(tenant=self.tenant, name="Zakelijk")

    def test_defaults_are_none(self) -> None:
        cat = self._category()
        self.assertIsNone(cat.cutoff_time)
        self.assertIsNone(cat.order_cutoff_days)

    def test_valid_values_clean(self) -> None:
        cat = self._category()
        cat.order_cutoff_days = 7
        cat.full_clean()  # mag niet raisen

    def test_order_cutoff_days_above_cap_rejected(self) -> None:
        cat = self._category()
        cat.order_cutoff_days = 8
        with self.assertRaises(ValidationError):
            cat.full_clean()

    def test_order_cutoff_days_negative_rejected(self) -> None:
        cat = self._category()
        cat.order_cutoff_days = -1
        with self.assertRaises(ValidationError):
            cat.full_clean()


class ProductMinOrderCutoffFieldTest(MadeFlowTestCase):
    def _product(self) -> Product:
        return Product.objects.create(tenant=self.tenant, name="Bruidstaart")

    def test_default_is_none(self) -> None:
        product = self._product()
        self.assertIsNone(product.min_order_cutoff_days)

    def test_valid_value_cleans(self) -> None:
        product = self._product()
        product.min_order_cutoff_days = 7
        product.full_clean()

    def test_above_cap_rejected(self) -> None:
        product = self._product()
        product.min_order_cutoff_days = 31
        with self.assertRaises(ValidationError):
            product.full_clean()

    def test_negative_rejected(self) -> None:
        product = self._product()
        product.min_order_cutoff_days = -1
        with self.assertRaises(ValidationError):
            product.full_clean()


class EffectiveMinOrderCutoffDaysTest(MadeFlowTestCase):
    """Variant->parent-fallback voor de besteltijd-ondergrens (COMMIT_4)."""

    def test_standalone_own_value(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Taart", min_order_cutoff_days=5)
        self.assertEqual(product.effective_min_order_cutoff_days(), 5)

    def test_standalone_none(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        self.assertIsNone(product.effective_min_order_cutoff_days())

    def test_variant_inherits_from_parent(self) -> None:
        parent = Product.objects.create(
            tenant=self.tenant, name="Bruidstaart", min_order_cutoff_days=7
        )
        variant = Product.objects.create(tenant=self.tenant, name="Klein", parent=parent)
        self.assertEqual(variant.effective_min_order_cutoff_days(), 7)

    def test_variant_own_value_wins(self) -> None:
        parent = Product.objects.create(
            tenant=self.tenant, name="Bruidstaart", min_order_cutoff_days=7
        )
        variant = Product.objects.create(
            tenant=self.tenant, name="Klein", parent=parent, min_order_cutoff_days=3
        )
        self.assertEqual(variant.effective_min_order_cutoff_days(), 3)

    def test_variant_parent_also_none(self) -> None:
        parent = Product.objects.create(tenant=self.tenant, name="Brood")
        variant = Product.objects.create(tenant=self.tenant, name="Klein", parent=parent)
        self.assertIsNone(variant.effective_min_order_cutoff_days())


class PriceCategoryCutoffTenantIsolationTest(TwoTenantTestCase):
    def test_order_cutoff_days_is_tenant_scoped(self) -> None:
        """De nieuwe waarde leeft per tenant; de tenant-scoping van de bestaande
        manager neemt het veld mee zonder dat tenant B's categorie wijzigt."""
        self.price_category.order_cutoff_days = 5
        self.price_category.save(update_fields=["order_cutoff_days"])

        own = PriceCategory.objects.for_tenant(self.tenant).filter(pk=self.price_category.pk)
        self.assertEqual(own.get().order_cutoff_days, 5)

        # Tenant B ziet zijn eigen categorie niet beïnvloed en niet via zijn scope vermengd.
        self.assertIsNone(
            PriceCategory.objects.for_tenant(self.other_tenant)
            .get(pk=self.other_price_category.pk)
            .order_cutoff_days
        )
        self.assertFalse(
            PriceCategory.objects.for_tenant(self.other_tenant)
            .filter(pk=self.price_category.pk)
            .exists()
        )
