from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from products.models import PriceCategory, Product, ProductOption, ProductPrice


class PriceCategoryModelTests(MadeFlowTestCase):
    def test_verbose_name(self) -> None:
        self.assertEqual(PriceCategory._meta.verbose_name, "Prijscategorie")
        self.assertEqual(PriceCategory._meta.verbose_name_plural, "Prijscategorieen")

    def test_threshold_fields_nullable(self) -> None:
        cat = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
        )
        self.assertIsNone(cat.free_shipping_threshold)
        self.assertIsNone(cat.minimum_order_amount)

    def test_threshold_fields_accept_decimal(self) -> None:
        cat = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            free_shipping_threshold=Decimal("50.00"),
            minimum_order_amount=Decimal("25.00"),
        )
        cat.refresh_from_db()
        self.assertEqual(cat.free_shipping_threshold, Decimal("50.00"))
        self.assertEqual(cat.minimum_order_amount, Decimal("25.00"))

    def test_is_default_field(self) -> None:
        cat = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
        )
        self.assertFalse(cat.is_default)

    def test_retail_is_default_after_migration(self) -> None:
        self.price_category.refresh_from_db()
        self.assertTrue(self.price_category.is_default)


class PriceCategoryCRUDTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()
        self.url = reverse("core:settings_tab", kwargs={"tab": "prijscategorieen"})

    def test_list_shows_tenant_categories(self) -> None:
        horeca = PriceCategory.objects.create(tenant=self.tenant, name="Horeca", slug="horeca")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, horeca.name)

    def test_create_with_auto_slug(self) -> None:
        self.client.post(self.url, {"action": "create", "name": "Horeca", "display_order": "0"})
        cat = PriceCategory.objects.get(slug="horeca")
        self.assertEqual(cat.name, "Horeca")
        self.assertEqual(cat.tenant, self.tenant)

    def test_edit_slug_readonly(self) -> None:
        cat = PriceCategory.objects.create(tenant=self.tenant, name="Horeca", slug="horeca")
        self.client.post(
            self.url,
            {
                "action": "update",
                "category_id": str(cat.pk),
                "name": "Horeca Nieuw",
                "slug": "andere-slug",
                "display_order": "0",
            },
        )
        cat.refresh_from_db()
        self.assertEqual(cat.name, "Horeca Nieuw")
        self.assertEqual(cat.slug, "horeca")  # slug unchanged

    def test_delete_blocked_if_productprice_exists(self) -> None:
        cat = PriceCategory.objects.create(tenant=self.tenant, name="Horeca", slug="horeca")
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        ProductPrice.objects.create(product=product, category=cat, price=Decimal("3.00"))
        self.client.post(self.url, {"action": "delete", "category_id": str(cat.pk)})
        self.assertTrue(PriceCategory.objects.filter(pk=cat.pk).exists())

    def test_delete_blocked_if_customer_fk(self) -> None:
        cat = PriceCategory.objects.create(tenant=self.tenant, name="Horeca", slug="horeca")
        Customer.objects.create(
            tenant=self.tenant, name="Klant", email="klant@test.nl", price_category=cat
        )
        self.client.post(self.url, {"action": "delete", "category_id": str(cat.pk)})
        self.assertTrue(PriceCategory.objects.filter(pk=cat.pk).exists())

    def test_delete_blocked_if_is_default(self) -> None:
        self.price_category.refresh_from_db()
        self.client.post(self.url, {"action": "delete", "category_id": str(self.price_category.pk)})
        self.assertTrue(PriceCategory.objects.filter(pk=self.price_category.pk).exists())

    def test_delete_success(self) -> None:
        cat = PriceCategory.objects.create(tenant=self.tenant, name="Horeca", slug="horeca")
        self.client.post(self.url, {"action": "delete", "category_id": str(cat.pk)})
        self.assertFalse(PriceCategory.objects.filter(pk=cat.pk).exists())

    def test_tenant_scoped(self) -> None:
        from core.models import Tenant

        tenant_b = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere-bakkerij",
        )
        cat_b = PriceCategory.objects.create(tenant=tenant_b, name="B-cat", slug="b-cat")
        response = self.client.get(self.url)
        self.assertNotContains(response, cat_b.name)

    def test_staff_required(self) -> None:
        from core.models import TenantStaff

        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).delete()
        self.user.is_staff = False
        self.user.save()
        response = self.client.get(self.url)
        self.assertIn(response.status_code, (302, 403))

    def test_create_with_thresholds(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Wholesale",
                "display_order": "1",
                "free_shipping_threshold": "50.00",
                "minimum_order_amount": "25.00",
            },
        )
        cat = PriceCategory.objects.get(slug="wholesale")
        self.assertEqual(cat.free_shipping_threshold, Decimal("50.00"))
        self.assertEqual(cat.minimum_order_amount, Decimal("25.00"))

    def test_edit_thresholds(self) -> None:
        cat = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            free_shipping_threshold=Decimal("50.00"),
            minimum_order_amount=Decimal("25.00"),
        )
        self.client.post(
            self.url,
            {
                "action": "update",
                "category_id": str(cat.pk),
                "name": "Horeca",
                "display_order": "0",
                "free_shipping_threshold": "75.00",
                "minimum_order_amount": "30.00",
            },
        )
        cat.refresh_from_db()
        self.assertEqual(cat.free_shipping_threshold, Decimal("75.00"))
        self.assertEqual(cat.minimum_order_amount, Decimal("30.00"))


class DerivedPricingValidationTests(MadeFlowTestCase):
    """Tests for PriceCategory.clean() derived pricing validation."""

    def setUp(self) -> None:
        super().setUp()
        self.source = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Wholesale",
            slug="wholesale",
        )

    def test_source_category_self_reference_rejected(self) -> None:
        cat = PriceCategory.objects.create(tenant=self.tenant, name="Derived", slug="derived")
        cat.source_category = cat
        cat.discount_percentage = Decimal("10.00")
        with self.assertRaises(ValidationError):
            cat.clean()

    def test_chaining_rejected(self) -> None:
        """source_category pointing to a category that itself has a source_category."""
        derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Derived A",
            slug="derived-a",
            source_category=self.source,
            discount_percentage=Decimal("10.00"),
        )
        chained = PriceCategory(
            tenant=self.tenant,
            name="Chained",
            slug="chained",
            source_category=derived,
            discount_percentage=Decimal("5.00"),
        )
        with self.assertRaises(ValidationError):
            chained.clean()

    def test_source_category_both_filled_valid(self) -> None:
        cat = PriceCategory(
            tenant=self.tenant,
            name="Derived",
            slug="derived",
            source_category=self.source,
            discount_percentage=Decimal("15.00"),
        )
        cat.clean()  # should not raise

    def test_source_without_discount_rejected(self) -> None:
        cat = PriceCategory(
            tenant=self.tenant,
            name="Derived",
            slug="derived",
            source_category=self.source,
            discount_percentage=None,
        )
        with self.assertRaises(ValidationError):
            cat.clean()

    def test_discount_without_source_rejected(self) -> None:
        cat = PriceCategory(
            tenant=self.tenant,
            name="Derived",
            slug="derived",
            source_category=None,
            discount_percentage=Decimal("15.00"),
        )
        with self.assertRaises(ValidationError):
            cat.clean()


class DerivedPricingCrossTenantTests(TwoTenantTestCase):
    """Cross-tenant isolation for source_category FK."""

    def test_source_category_cross_tenant_rejected(self) -> None:
        other_cat = self.other_price_category
        cat = PriceCategory(
            tenant=self.tenant,
            name="Derived",
            slug="derived",
            source_category=other_cat,
            discount_percentage=Decimal("10.00"),
        )
        with self.assertRaises(ValidationError):
            cat.clean()


class ResetDerivedButtonTests(MadeFlowTestCase):
    """Tests for the reset_derived action in settings."""

    def setUp(self) -> None:
        super().setUp()
        self.user.is_staff = True
        self.user.save()
        self.url = reverse("core:settings_tab", kwargs={"tab": "prijscategorieen"})
        self.derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            slug="zakelijk",
            source_category=self.price_category,
            discount_percentage=Decimal("10.00"),
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("10.00"),
        )

    def test_reset_creates_derived_records(self) -> None:
        response = self.client.post(
            self.url,
            {"action": "reset_derived", "category_id": str(self.derived.pk)},
        )
        self.assertEqual(response.status_code, 302)
        pp = ProductPrice.objects.get(product=self.product, category=self.derived)
        self.assertEqual(pp.price, Decimal("9.00"))
        self.assertFalse(pp.is_manually_set)

    def test_reset_overwrites_manual(self) -> None:
        ProductPrice.objects.create(
            product=self.product,
            category=self.derived,
            price=Decimal("7.50"),
            is_manually_set=True,
        )
        self.client.post(
            self.url,
            {"action": "reset_derived", "category_id": str(self.derived.pk)},
        )
        pp = ProductPrice.objects.get(product=self.product, category=self.derived)
        self.assertEqual(pp.price, Decimal("9.00"))
        self.assertFalse(pp.is_manually_set)

    def test_reset_non_derived_rejected(self) -> None:
        self.client.post(
            self.url,
            {"action": "reset_derived", "category_id": str(self.price_category.pk)},
        )
        # Should show error, no crash
        self.assertFalse(
            ProductPrice.objects.filter(
                product=self.product,
                category=self.price_category,
                is_manually_set=False,
            )
            .exclude(price=Decimal("10.00"))
            .exists()
        )

    def test_reset_button_visible_for_derived(self) -> None:
        response = self.client.get(self.url)
        self.assertContains(response, "Reset prijzen")

    def test_reset_button_hidden_for_non_derived(self) -> None:
        # Retail (non-derived) should NOT have reset button
        self.derived.delete()
        response = self.client.get(self.url)
        self.assertNotContains(response, "Reset prijzen")


class ProductOptionPriceAdjustmentInclTests(MadeFlowTestCase):
    """Tests for ProductOption.price_adjustment_incl property."""

    def test_incl_with_9pct_vat(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        option = ProductOption.objects.create(
            product=product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        # 0.50 * 1.09 = 0.545 -> 0.55 (banker's rounding: .545 rounds to .54? check)
        expected = (Decimal("0.50") * (1 + self.vat_laag.rate)).quantize(Decimal("0.01"))
        self.assertEqual(option.price_adjustment_incl, expected)

    def test_incl_without_vat_category(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Diversen", vat_category=None)
        option = ProductOption.objects.create(
            product=product, name="Verpakt", price_adjustment=Decimal("1.00")
        )
        self.assertEqual(option.price_adjustment_incl, Decimal("1.00"))
