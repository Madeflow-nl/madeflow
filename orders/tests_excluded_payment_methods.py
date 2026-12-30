"""Tests for PickupLocation.excluded_payment_methods."""

from __future__ import annotations

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation


class ExcludedPaymentMethodsTests(MadeFlowTestCase):
    """Validate the excluded_payment_methods JSONField on PickupLocation."""

    def test_default_is_empty_list(self) -> None:
        """A new PickupLocation defaults to no exclusions."""
        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
        )
        self.assertEqual(location.excluded_payment_methods, [])

    def test_valid_exclusion_cod(self) -> None:
        """Excluding 'cod' passes validation."""
        location = PickupLocation(
            tenant=self.tenant,
            name="Reseller",
            type="reseller",
            excluded_payment_methods=["cod"],
        )
        location.full_clean()  # should not raise

    def test_valid_exclusion_multiple(self) -> None:
        """Excluding multiple valid methods passes validation."""
        location = PickupLocation(
            tenant=self.tenant,
            name="Markt",
            type="market",
            excluded_payment_methods=["cod", "on_account"],
        )
        location.full_clean()  # should not raise

    def test_invalid_code_raises_validation_error(self) -> None:
        """An unknown payment method code raises ValidationError."""
        location = PickupLocation(
            tenant=self.tenant,
            name="Bad Location",
            type="other",
            excluded_payment_methods=["paypal"],
        )
        with self.assertRaises(ValidationError) as ctx:
            location.full_clean()
        self.assertIn("paypal", str(ctx.exception))

    def test_existing_locations_unaffected(self) -> None:
        """Pre-existing locations (no exclusions) remain valid."""
        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bestaande Winkel",
            type="shop",
        )
        location.refresh_from_db()
        location.full_clean()  # should not raise
        self.assertEqual(location.excluded_payment_methods, [])
