"""Tests for derived price materialization."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from pricing.materialization import materialize_derived_prices, reset_derived_prices
from products.models import PriceCategory, Product, ProductPrice


class MaterializeDerivedPricesTests(MadeFlowTestCase):
    """Tests for materialize_derived_prices()."""

    def setUp(self) -> None:
        super().setUp()
        self.derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            slug="zakelijk",
            source_category=self.price_category,
            discount_percentage=Decimal("10.00"),
        )
        # Create 5 products with retail prices
        self.products = []
        for i in range(5):
            p = Product.objects.create(
                tenant=self.tenant,
                name=f"Product {i}",
                vat_category=self.vat_laag,
            )
            ProductPrice.objects.create(
                product=p,
                category=self.price_category,
                price=Decimal("10.00"),
            )
            self.products.append(p)

    def test_creates_records_for_all_products(self) -> None:
        result = materialize_derived_prices(self.derived)
        self.assertEqual(result["created"], 5)
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(ProductPrice.objects.filter(category=self.derived).count(), 5)

    def test_correct_discount_calculation(self) -> None:
        materialize_derived_prices(self.derived)
        pp = ProductPrice.objects.get(product=self.products[0], category=self.derived)
        # 10.00 * (1 - 10/100) = 9.00
        self.assertEqual(pp.price, Decimal("9.00"))
        self.assertFalse(pp.is_manually_set)
        self.assertTrue(pp.is_available)

    def test_zero_discount(self) -> None:
        self.derived.discount_percentage = Decimal("0.00")
        self.derived.save(update_fields=["discount_percentage"])
        materialize_derived_prices(self.derived)
        pp = ProductPrice.objects.get(product=self.products[0], category=self.derived)
        self.assertEqual(pp.price, Decimal("10.00"))

    def test_zero_discount_keeps_six_decimal_source_price(self) -> None:
        """Bron 1,834862 (2,00 incl) wordt niet naar 1,83 (1,99 incl) afgerond."""
        ProductPrice.objects.filter(product=self.products[0], category=self.price_category).update(
            price=Decimal("1.834862")
        )
        self.derived.discount_percentage = Decimal("0.00")
        self.derived.save(update_fields=["discount_percentage"])
        materialize_derived_prices(self.derived)
        pp = ProductPrice.objects.get(product=self.products[0], category=self.derived)
        self.assertEqual(pp.price, Decimal("1.834862"))

    def test_skips_product_without_source_price(self) -> None:
        no_price = Product.objects.create(
            tenant=self.tenant,
            name="No Price Product",
            vat_category=self.vat_laag,
        )
        result = materialize_derived_prices(self.derived)
        self.assertEqual(result["skipped"], 1)  # no_price skipped
        self.assertEqual(result["created"], 5)
        self.assertFalse(
            ProductPrice.objects.filter(product=no_price, category=self.derived).exists()
        )

    def test_does_not_overwrite_manual_price(self) -> None:
        # Pre-create a manual override
        ProductPrice.objects.create(
            product=self.products[0],
            category=self.derived,
            price=Decimal("7.50"),
            is_manually_set=True,
        )
        result = materialize_derived_prices(self.derived)
        self.assertEqual(result["created"], 4)
        self.assertEqual(result["skipped"], 1)
        pp = ProductPrice.objects.get(product=self.products[0], category=self.derived)
        self.assertEqual(pp.price, Decimal("7.50"))
        self.assertTrue(pp.is_manually_set)

    def test_updates_non_manual_existing_price(self) -> None:
        # Pre-create an auto-calculated record with old price
        ProductPrice.objects.create(
            product=self.products[0],
            category=self.derived,
            price=Decimal("8.00"),
            is_manually_set=False,
        )
        result = materialize_derived_prices(self.derived)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["created"], 4)
        pp = ProductPrice.objects.get(product=self.products[0], category=self.derived)
        self.assertEqual(pp.price, Decimal("9.00"))

    def test_non_derived_category_raises(self) -> None:
        with self.assertRaises(ValueError):
            materialize_derived_prices(self.price_category)

    def test_product_subset(self) -> None:
        subset = Product.objects.filter(pk=self.products[0].pk)
        result = materialize_derived_prices(self.derived, products=subset)
        self.assertEqual(result["created"], 1)
        self.assertEqual(ProductPrice.objects.filter(category=self.derived).count(), 1)

    def test_tenant_scoped(self) -> None:
        """Only processes products for the category's tenant."""
        from core.models import Tenant

        other_tenant = Tenant.objects.create(name="Other", slug="other", domain="other.test")
        other_cat = PriceCategory.objects.create(
            tenant=other_tenant, name="Retail", slug="retail", is_default=True
        )
        other_derived = PriceCategory.objects.create(
            tenant=other_tenant,
            name="Zakelijk",
            slug="zakelijk",
            source_category=other_cat,
            discount_percentage=Decimal("10.00"),
        )
        result = materialize_derived_prices(other_derived)
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["skipped"], 0)


class ResetDerivedPricesTests(MadeFlowTestCase):
    """Tests for reset_derived_prices()."""

    def setUp(self) -> None:
        super().setUp()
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

    def test_reset_overwrites_manual_price(self) -> None:
        ProductPrice.objects.create(
            product=self.product,
            category=self.derived,
            price=Decimal("7.50"),
            is_manually_set=True,
        )
        result = reset_derived_prices(self.derived)
        self.assertEqual(result["updated"], 1)
        pp = ProductPrice.objects.get(product=self.product, category=self.derived)
        self.assertEqual(pp.price, Decimal("9.00"))
        self.assertFalse(pp.is_manually_set)

    def test_reset_creates_missing_records(self) -> None:
        result = reset_derived_prices(self.derived)
        self.assertEqual(result["created"], 1)
        pp = ProductPrice.objects.get(product=self.product, category=self.derived)
        self.assertEqual(pp.price, Decimal("9.00"))
        self.assertFalse(pp.is_manually_set)

    def test_reset_non_derived_raises(self) -> None:
        with self.assertRaises(ValueError):
            reset_derived_prices(self.price_category)

    def _make_variant_with_override(self) -> ProductPrice:
        """Variant met eigen basisprijs 6.00 + handmatige derived-override 3.00."""
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Halve",
            vat_category=self.vat_laag,
            parent=self.product,
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("6.00")
        )
        return ProductPrice.objects.create(
            product=variant,
            category=self.derived,
            price=Decimal("3.00"),
            is_manually_set=True,
        )

    def test_default_leaves_variants_untouched(self) -> None:
        """Regressie: reset zonder include_variants raakt varianten niet."""
        variant_override = self._make_variant_with_override()
        reset_derived_prices(self.derived)  # default: include_variants=False
        variant_override.refresh_from_db()
        self.assertEqual(variant_override.price, Decimal("3.00"))
        self.assertTrue(variant_override.is_manually_set)

    def test_include_variants_resets_variant_override(self) -> None:
        """include_variants=True zet variant-override terug naar automatisch (variant-basis)."""
        variant_override = self._make_variant_with_override()
        reset_derived_prices(self.derived, include_variants=True)
        variant_override.refresh_from_db()
        # variant-basis 6.00 * (1 - 10/100) = 5.40
        self.assertEqual(variant_override.price, Decimal("5.40"))
        self.assertFalse(variant_override.is_manually_set)

    def test_include_variants_tenant_isolated(self) -> None:
        """include_variants=True raakt geen variant van een andere tenant."""
        from core.models import Tenant

        other_tenant = Tenant.objects.create(
            name="Andere", slug="andere-reset", domain="andere-reset.test"
        )
        other_parent = Product.objects.create(
            tenant=other_tenant, name="Vreemd", vat_category=self.vat_laag
        )
        other_variant = Product.objects.create(
            tenant=other_tenant,
            name="Vreemd halve",
            vat_category=self.vat_laag,
            parent=other_parent,
        )
        # Override in self.derived (categorie van self.tenant): het product hoort
        # bij other_tenant, dus de tenant-gescopete queryset slaat het over.
        other_override = ProductPrice.objects.create(
            product=other_variant,
            category=self.derived,
            price=Decimal("3.00"),
            is_manually_set=True,
        )
        reset_derived_prices(self.derived, include_variants=True)
        other_override.refresh_from_db()
        self.assertEqual(other_override.price, Decimal("3.00"))
        self.assertTrue(other_override.is_manually_set)


class VariantCascadeViaWriteTests(MadeFlowTestCase):
    """set_product_price op een variant-basisprijs cascadet naar de eigen afgeleide.

    Bewijst de COMMIT_2 write-deur-cascade: een variant met een eigen basisprijs
    rekent zijn afgeleide categorieen vanaf de variant-basis, niet vanaf de
    parent-afgeleide. Een variant zonder eigen basis krijgt geen eigen afgeleide
    (erft via resolve_price).
    """

    def setUp(self) -> None:
        super().setUp()
        self.derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            source_category=self.price_category,
            discount_percentage=Decimal("10.00"),
        )
        self.parent = Product.objects.create(
            tenant=self.tenant, name="Hele taart", vat_category=self.vat_laag
        )
        self.variant = Product.objects.create(
            tenant=self.tenant,
            name="Halve taart",
            vat_category=self.vat_laag,
            parent=self.parent,
        )

    def test_variant_base_cascades_to_own_derived(self) -> None:
        from products.services.pricing_write import set_product_price

        # Parent basis 100 -> parent-horeca 90.
        set_product_price(self.parent, self.price_category, price_excl=Decimal("100.00"))
        # Variant eigen basis 60 -> variant-horeca MOET 54 worden (60 * 0.9),
        # niet 90 (de parent-afgeleide).
        set_product_price(self.variant, self.price_category, price_excl=Decimal("60.00"))

        variant_derived = ProductPrice.objects.get(product=self.variant, category=self.derived)
        self.assertEqual(variant_derived.price, Decimal("54.00"))
        self.assertFalse(variant_derived.is_manually_set)

    def test_variant_without_own_base_gets_no_materialized_derived(self) -> None:
        from products.services.pricing_write import set_product_price

        set_product_price(self.parent, self.price_category, price_excl=Decimal("100.00"))
        # Geen eigen basisprijs op de variant -> geen cascade, geen eigen afgeleide.
        self.assertFalse(
            ProductPrice.objects.filter(product=self.variant, category=self.derived).exists()
        )
