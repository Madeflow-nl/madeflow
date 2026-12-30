"""Tests voor products.services.pricing_write.set_product_price."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from pricing.materialization import materialize_derived_prices
from products.models import PriceCategory, Product, ProductPrice
from products.services.pricing_write import clear_product_price, set_product_price


class SetProductPriceB2CTests(MadeFlowTestCase):
    """B2C (display_incl_vat=True): incl-input -> 6-decimal excl storage."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="B2C Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        # self.price_category is retail uit MadeFlowTestCase (display_incl_vat=True)

    def test_b2c_price_incl_2_euro_stores_correct_excl(self) -> None:
        """klant tikt 2,00 op 9%-categorie -> excl 1.834862 opgeslagen."""
        pp, old = set_product_price(
            self.product,
            self.price_category,
            price_incl=Decimal("2.00"),
        )
        self.assertEqual(pp.price, Decimal("1.834862"))
        self.assertIsNone(old)

    def test_b2c_legacy_price_excl_accepted_during_rolling_deploy(self) -> None:
        """Oude JS-client stuurt alleen `price` (excl-afgerond): service accepteert dat als legacy."""
        pp, _ = set_product_price(
            self.product,
            self.price_category,
            price_excl=Decimal("1.83"),
        )
        # Geen conversie, gewoon 6-decimal padding
        self.assertEqual(pp.price, Decimal("1.830000"))

    def test_b2c_dual_payload_price_incl_takes_precedence(self) -> None:
        """Bij beide gestuurd: price_incl wint voor B2C-categorie."""
        pp, _ = set_product_price(
            self.product,
            self.price_category,
            price_incl=Decimal("2.00"),
            price_excl=Decimal("9.99"),  # zou genegeerd moeten worden
        )
        self.assertEqual(pp.price, Decimal("1.834862"))

    def test_b2c_returns_old_price_on_update(self) -> None:
        """Bij update returnt service de oude excl-prijs voor changelog."""
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("1.000000"),
        )
        _, old = set_product_price(self.product, self.price_category, price_incl=Decimal("2.00"))
        self.assertEqual(old, Decimal("1.000000"))


class SetProductPriceB2BTests(MadeFlowTestCase):
    """B2B (display_incl_vat=False): excl-input direct opgeslagen."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="B2B Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.wholesale = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Wholesale",
            slug="wholesale",
            display_incl_vat=False,
            is_active=True,
        )

    def test_b2b_price_excl_stored_directly(self) -> None:
        """B2B: tikt 1,50 excl -> 1.500000 in DB (padding, geen conversie)."""
        pp, _ = set_product_price(self.product, self.wholesale, price_excl=Decimal("1.50"))
        self.assertEqual(pp.price, Decimal("1.500000"))

    def test_b2b_dual_payload_price_excl_wins(self) -> None:
        """Bij beide gestuurd voor B2B: price_excl wint (geen conversie)."""
        pp, _ = set_product_price(
            self.product,
            self.wholesale,
            price_incl=Decimal("2.00"),
            price_excl=Decimal("1.50"),
        )
        self.assertEqual(pp.price, Decimal("1.500000"))


class SetProductPriceErrorTests(MadeFlowTestCase):
    """Cross-field business rule fail-closed (ADR-0002 Regel 2)."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Err Brood", tenant=self.tenant, vat_category=self.vat_laag
        )

    def test_neither_price_raises(self) -> None:
        """Geen price_incl noch price_excl -> ValueError."""
        with self.assertRaises(ValueError):
            set_product_price(self.product, self.price_category)

    def test_negative_price_raises(self) -> None:
        """Negatieve prijs -> ValueError."""
        with self.assertRaises(ValueError):
            set_product_price(self.product, self.price_category, price_incl=Decimal("-1.00"))


class ClearProductPriceTests(MadeFlowTestCase):
    """clear_product_price: optie C 'overnemen van product' (terug naar erven)."""

    def setUp(self) -> None:
        super().setUp()
        self.horeca = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            source_category=self.price_category,
            discount_percentage=Decimal("10.00"),
        )
        self.product = Product.objects.create(
            name="P", tenant=self.tenant, vat_category=self.vat_laag
        )

    def test_clear_base_removes_family_and_returns_true(self) -> None:
        """Basis wissen ruimt ook de eigen afgeleide prijzen in die familie op."""
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("10.000000")
        )
        materialize_derived_prices(self.horeca, products=[self.product])
        self.assertTrue(
            ProductPrice.objects.filter(product=self.product, category=self.horeca).exists()
        )
        existed = clear_product_price(self.product, self.price_category)
        self.assertTrue(existed)
        self.assertFalse(
            ProductPrice.objects.filter(product=self.product, category=self.price_category).exists()
        )
        self.assertFalse(
            ProductPrice.objects.filter(product=self.product, category=self.horeca).exists()
        )

    def test_clear_derived_rederives_from_own_base(self) -> None:
        """Afgeleide override wissen -> herberekend vanaf de eigen basis (niet weg)."""
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("10.000000")
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.horeca,
            price=Decimal("5.00"),
            is_manually_set=True,
        )
        clear_product_price(self.product, self.horeca)
        pp = ProductPrice.objects.get(product=self.product, category=self.horeca)
        self.assertEqual(pp.price, Decimal("9.00"))  # 10.00 * 0.9
        self.assertFalse(pp.is_manually_set)

    def test_clear_derived_without_own_base_inherits(self) -> None:
        """Afgeleide override wissen zonder eigen basis -> niets (erft van hoofdproduct)."""
        ProductPrice.objects.create(
            product=self.product,
            category=self.horeca,
            price=Decimal("5.00"),
            is_manually_set=True,
        )
        clear_product_price(self.product, self.horeca)
        self.assertFalse(
            ProductPrice.objects.filter(product=self.product, category=self.horeca).exists()
        )

    def test_clear_nonexistent_returns_false(self) -> None:
        existed = clear_product_price(self.product, self.price_category)
        self.assertFalse(existed)
