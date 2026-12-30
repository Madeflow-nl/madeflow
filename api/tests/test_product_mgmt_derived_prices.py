"""Auto-gemergde from api/tests_derived_prices.py (3.2.4b)."""

from __future__ import annotations

from decimal import Decimal

from rest_framework.test import APIClient

from api.tests._base import BASE_URL
from core.test_base import MadeFlowTestCase
from products.models import PriceCategory, Product, ProductPrice


class DerivedPriceAPITests(MadeFlowTestCase):
    """Tests for derived pricing in ProductManagementSerializer."""

    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

        self.horeca = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            display_order=1,
            source_category=self.price_category,
            discount_percentage=Decimal("15.00"),
        )

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="DERIVED-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("10.00"),
        )

    def test_derived_category_in_response(self) -> None:
        """Derived category without ProductPrice appears in prices list."""
        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        slugs = [p["category_slug"] for p in data["prices"]]
        self.assertIn("horeca", slugs)

    def test_derived_price_calculated_correctly(self) -> None:
        """Derived price = source price * (1 - discount/100)."""
        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        horeca_price = next(p for p in data["prices"] if p["category_slug"] == "horeca")
        # 10.00 * (1 - 0.15) = 8.50 excl
        self.assertEqual(horeca_price["price_excl"], "8.50")
        # 8.50 * 1.09 = 9.27 incl (9% BTW)
        self.assertEqual(horeca_price["price_incl"], "9.27")

    def test_derived_price_marked_is_derived(self) -> None:
        """Derived price without ProductPrice has is_derived=True."""
        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        horeca_price = next(p for p in data["prices"] if p["category_slug"] == "horeca")
        self.assertTrue(horeca_price["is_derived"])
        self.assertFalse(horeca_price["has_override"])

    def test_override_wins_over_derived(self) -> None:
        """Direct ProductPrice on derived category wins over calculation."""
        ProductPrice.objects.create(
            product=self.product,
            category=self.horeca,
            price=Decimal("7.00"),
        )
        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        horeca_price = next(p for p in data["prices"] if p["category_slug"] == "horeca")
        self.assertEqual(horeca_price["price_excl"], "7.00")
        self.assertFalse(horeca_price["is_derived"])
        self.assertTrue(horeca_price["has_override"])

    def test_direct_category_not_marked_derived(self) -> None:
        """Direct ProductPrice (non-derived category) has is_derived=False."""
        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        retail_price = next(p for p in data["prices"] if p["category_slug"] == "retail")
        self.assertFalse(retail_price["is_derived"])
        self.assertFalse(retail_price["has_override"])

    def test_all_active_categories_present(self) -> None:
        """All active PriceCategories with a resolvable price appear in response."""
        zakelijk = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            slug="zakelijk",
            display_order=2,
            source_category=self.price_category,
            discount_percentage=Decimal("30.00"),
        )
        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        slugs = [p["category_slug"] for p in data["prices"]]
        self.assertIn("retail", slugs)
        self.assertIn("horeca", slugs)
        self.assertIn("zakelijk", slugs)

        # Verify zakelijk price: 10.00 * 0.70 = 7.00
        zak_price = next(p for p in data["prices"] if p["category_slug"] == "zakelijk")
        self.assertEqual(zak_price["price_excl"], "7.00")
        self.assertTrue(zak_price["is_derived"])

    def test_inactive_category_excluded(self) -> None:
        """Inactive PriceCategory does not appear in response."""
        self.horeca.is_active = False
        self.horeca.save(update_fields=["is_active"])

        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        slugs = [p["category_slug"] for p in data["prices"]]
        self.assertNotIn("horeca", slugs)

    def test_derived_price_is_available_true(self) -> None:
        """Derived price without ProductPrice defaults to is_available=True."""
        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        horeca_price = next(p for p in data["prices"] if p["category_slug"] == "horeca")
        self.assertTrue(horeca_price["is_available"])

    def test_derived_no_id(self) -> None:
        """Derived price without ProductPrice has id=None."""
        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        horeca_price = next(p for p in data["prices"] if p["category_slug"] == "horeca")
        self.assertIsNone(horeca_price["id"])

    def test_category_without_source_and_no_price_excluded(self) -> None:
        """Non-derived category without ProductPrice does not appear."""
        PriceCategory.objects.create(
            tenant=self.tenant,
            name="Leeg",
            slug="leeg",
            display_order=3,
        )
        data = self.api.get(f"{BASE_URL}{self.product.pk}/").json()
        slugs = [p["category_slug"] for p in data["prices"]]
        self.assertNotIn("leeg", slugs)
