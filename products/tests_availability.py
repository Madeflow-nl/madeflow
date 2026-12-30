"""Tests for product availability (available_from, available_until, available_days)."""

from __future__ import annotations

import datetime

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from core.validators import validate_open_days
from products.models import Product


class ValidateOpenDaysTest(MadeFlowTestCase):
    """Tests for the shared validate_open_days validator."""

    def test_empty_list_valid(self) -> None:
        validate_open_days([])

    def test_valid_days(self) -> None:
        validate_open_days([1, 3, 5, 7])

    def test_all_days_valid(self) -> None:
        validate_open_days([1, 2, 3, 4, 5, 6, 7])

    def test_not_a_list(self) -> None:
        with self.assertRaises(ValidationError):
            validate_open_days("monday")  # type: ignore[arg-type]

    def test_value_below_range(self) -> None:
        with self.assertRaises(ValidationError):
            validate_open_days([0])

    def test_value_above_range(self) -> None:
        with self.assertRaises(ValidationError):
            validate_open_days([8])

    def test_duplicate_days(self) -> None:
        with self.assertRaises(ValidationError):
            validate_open_days([3, 3])

    def test_non_integer_value(self) -> None:
        with self.assertRaises(ValidationError):
            validate_open_days(["monday"])  # type: ignore[list-item]

    def test_float_value(self) -> None:
        with self.assertRaises(ValidationError):
            validate_open_days([1.5])  # type: ignore[list-item]


class ProductIsAvailableOnTest(MadeFlowTestCase):
    """Tests for Product.is_available_on()."""

    def setUp(self) -> None:
        super().setUp()
        self.wednesday = datetime.date(2026, 4, 1)  # Wednesday = isoweekday 3
        self.saturday = datetime.date(2026, 4, 4)  # Saturday = isoweekday 6
        self.tuesday = datetime.date(2026, 4, 7)  # Tuesday = isoweekday 2

    def test_default_product_always_available(self) -> None:
        """Product with no availability fields set is available on any date."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        self.assertTrue(product.is_available_on(self.wednesday))
        self.assertTrue(product.is_available_on(self.saturday))
        self.assertTrue(product.is_available_on(self.tuesday))

    def test_day_article_available_on_matching_days(self) -> None:
        """Product with available_days=[3,6] is available on wo+za."""
        product = Product.objects.create(
            name="Croissant", tenant=self.tenant, available_days=[3, 6]
        )
        self.assertTrue(product.is_available_on(self.wednesday))
        self.assertTrue(product.is_available_on(self.saturday))
        self.assertFalse(product.is_available_on(self.tuesday))

    def test_seasonal_within_range(self) -> None:
        """Seasonal product is available within date range."""
        product = Product.objects.create(
            name="Oliebollen",
            tenant=self.tenant,
            available_from=datetime.date(2026, 4, 1),
            available_until=datetime.date(2026, 4, 15),
        )
        self.assertTrue(product.is_available_on(datetime.date(2026, 4, 1)))
        self.assertTrue(product.is_available_on(datetime.date(2026, 4, 10)))
        self.assertTrue(product.is_available_on(datetime.date(2026, 4, 15)))

    def test_seasonal_outside_range(self) -> None:
        """Seasonal product is NOT available outside date range."""
        product = Product.objects.create(
            name="Oliebollen",
            tenant=self.tenant,
            available_from=datetime.date(2026, 4, 1),
            available_until=datetime.date(2026, 4, 15),
        )
        self.assertFalse(product.is_available_on(datetime.date(2026, 3, 31)))
        self.assertFalse(product.is_available_on(datetime.date(2026, 4, 16)))

    def test_seasonal_only_from(self) -> None:
        """Product with only available_from: available from that date onwards."""
        product = Product.objects.create(
            name="Lentebrood",
            tenant=self.tenant,
            available_from=datetime.date(2026, 4, 1),
        )
        self.assertFalse(product.is_available_on(datetime.date(2026, 3, 31)))
        self.assertTrue(product.is_available_on(datetime.date(2026, 4, 1)))
        self.assertTrue(product.is_available_on(datetime.date(2026, 12, 31)))

    def test_seasonal_only_until(self) -> None:
        """Product with only available_until: available up to that date."""
        product = Product.objects.create(
            name="Winterbrood",
            tenant=self.tenant,
            available_until=datetime.date(2026, 4, 15),
        )
        self.assertTrue(product.is_available_on(datetime.date(2026, 1, 1)))
        self.assertTrue(product.is_available_on(datetime.date(2026, 4, 15)))
        self.assertFalse(product.is_available_on(datetime.date(2026, 4, 16)))

    def test_combination_season_and_days(self) -> None:
        """Both season range AND day restriction must pass."""
        product = Product.objects.create(
            name="Seizoenscroissant",
            tenant=self.tenant,
            available_from=datetime.date(2026, 4, 1),
            available_until=datetime.date(2026, 4, 30),
            available_days=[3, 6],
        )
        # Wednesday April 1 = in range + correct day
        self.assertTrue(product.is_available_on(datetime.date(2026, 4, 1)))
        # Saturday April 4 = in range + correct day
        self.assertTrue(product.is_available_on(datetime.date(2026, 4, 4)))
        # Tuesday April 7 = in range but wrong day
        self.assertFalse(product.is_available_on(datetime.date(2026, 4, 7)))
        # Wednesday May 6 = correct day but out of range
        self.assertFalse(product.is_available_on(datetime.date(2026, 5, 6)))

    def test_inactive_always_unavailable(self) -> None:
        """is_active=False overrides all availability fields."""
        product = Product.objects.create(name="Inactief", tenant=self.tenant, is_active=False)
        self.assertFalse(product.is_available_on(self.wednesday))

    def test_archived_always_unavailable(self) -> None:
        """is_archived=True overrides all availability fields."""
        product = Product.objects.create(
            name="Gearchiveerd", tenant=self.tenant, is_archived=True, is_active=False
        )
        self.assertFalse(product.is_available_on(self.wednesday))

    def test_variant_fallback_to_parent(self) -> None:
        """Variant without own availability fields delegates to parent."""
        parent = Product.objects.create(
            name="Brood",
            sku="PARENT-001",
            tenant=self.tenant,
            available_days=[3, 6],
        )
        variant = Product.objects.create(
            name="Brood gesneden",
            sku="VAR-001",
            tenant=self.tenant,
            parent=parent,
        )
        self.assertTrue(variant.is_available_on(self.wednesday))
        self.assertFalse(variant.is_available_on(self.tuesday))

    def test_variant_with_own_fields_uses_own(self) -> None:
        """Variant with own availability fields uses its own, not parent's."""
        parent = Product.objects.create(
            name="Brood",
            sku="PARENT-002",
            tenant=self.tenant,
            available_days=[3, 6],
        )
        variant = Product.objects.create(
            name="Brood heel",
            sku="VAR-002",
            tenant=self.tenant,
            parent=parent,
            available_days=[2],  # Only Tuesday
        )
        self.assertFalse(variant.is_available_on(self.wednesday))
        self.assertTrue(variant.is_available_on(self.tuesday))


class ProductAvailableOnQuerySetTest(MadeFlowTestCase):
    """Tests for ProductQuerySet.available_on()."""

    def setUp(self) -> None:
        super().setUp()
        self.wednesday = datetime.date(2026, 4, 1)
        self.saturday = datetime.date(2026, 4, 4)
        self.tuesday = datetime.date(2026, 4, 7)

        self.always = Product.objects.create(name="Altijd", sku="ALT-001", tenant=self.tenant)
        self.wed_sat = Product.objects.create(
            name="WoZa", sku="WZ-001", tenant=self.tenant, available_days=[3, 6]
        )
        self.seasonal = Product.objects.create(
            name="Seizoen",
            sku="SZ-001",
            tenant=self.tenant,
            available_from=datetime.date(2026, 4, 1),
            available_until=datetime.date(2026, 4, 5),
        )
        self.inactive = Product.objects.create(
            name="Inactief", sku="IN-001", tenant=self.tenant, is_active=False
        )

    def test_wednesday_returns_correct_set(self) -> None:
        qs = Product.objects.available_on(self.wednesday)
        self.assertIn(self.always, qs)
        self.assertIn(self.wed_sat, qs)
        self.assertIn(self.seasonal, qs)
        self.assertNotIn(self.inactive, qs)

    def test_saturday_returns_correct_set(self) -> None:
        qs = Product.objects.available_on(self.saturday)
        self.assertIn(self.always, qs)
        self.assertIn(self.wed_sat, qs)
        self.assertIn(self.seasonal, qs)
        self.assertNotIn(self.inactive, qs)

    def test_tuesday_excludes_day_restricted(self) -> None:
        qs = Product.objects.available_on(self.tuesday)
        self.assertIn(self.always, qs)
        self.assertNotIn(self.wed_sat, qs)
        # April 7 is outside seasonal range (until April 5)
        self.assertNotIn(self.seasonal, qs)

    def test_queryset_consistent_with_model_method(self) -> None:
        """available_on() queryset matches is_available_on() for all products."""
        all_products = Product.objects.all()
        for check_date in [self.wednesday, self.saturday, self.tuesday]:
            qs_ids = set(Product.objects.available_on(check_date).values_list("id", flat=True))
            method_ids = {p.id for p in all_products if p.is_available_on(check_date)}
            self.assertEqual(
                qs_ids,
                method_ids,
                f"Mismatch on {check_date}: queryset={qs_ids}, method={method_ids}",
            )
