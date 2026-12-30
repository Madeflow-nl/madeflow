from __future__ import annotations

from decimal import Decimal

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from pricing.services import ThresholdResult, get_effective_thresholds
from products.models import PriceCategory


class ThresholdCascadeTests(MadeFlowTestCase):
    """Tests voor get_effective_thresholds cascade: account -> category -> tenant -> None."""

    def setUp(self) -> None:
        super().setUp()
        # Tenant met drempels
        self.tenant.free_shipping_threshold = Decimal("50.00")
        self.tenant.minimum_order_amount = Decimal("15.00")
        self.tenant.save()

        # Categorie met drempels
        self.category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            free_shipping_threshold=Decimal("100.00"),
            minimum_order_amount=Decimal("25.00"),
        )

        # Account met overrides
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            free_shipping_threshold_override=Decimal("75.00"),
            minimum_order_amount_override=Decimal("20.00"),
        )

    # --- Tenant fallback ---

    def test_tenant_fallback_free_shipping(self) -> None:
        result = get_effective_thresholds(self.tenant)
        self.assertEqual(result.free_shipping_threshold, Decimal("50.00"))

    def test_tenant_fallback_minimum_order(self) -> None:
        result = get_effective_thresholds(self.tenant)
        self.assertEqual(result.minimum_order_amount, Decimal("15.00"))

    # --- Category override ---

    def test_category_override_free_shipping(self) -> None:
        result = get_effective_thresholds(self.tenant, price_category=self.category)
        self.assertEqual(result.free_shipping_threshold, Decimal("100.00"))

    def test_category_override_minimum_order(self) -> None:
        result = get_effective_thresholds(self.tenant, price_category=self.category)
        self.assertEqual(result.minimum_order_amount, Decimal("25.00"))

    # --- Account override ---

    def test_account_override_free_shipping(self) -> None:
        result = get_effective_thresholds(self.tenant, account=self.account)
        self.assertEqual(result.free_shipping_threshold, Decimal("75.00"))

    def test_account_override_minimum_order(self) -> None:
        result = get_effective_thresholds(self.tenant, account=self.account)
        self.assertEqual(result.minimum_order_amount, Decimal("20.00"))

    # --- Full cascade ---

    def test_full_cascade_account_wins(self) -> None:
        result = get_effective_thresholds(
            self.tenant, price_category=self.category, account=self.account
        )
        self.assertEqual(result.free_shipping_threshold, Decimal("75.00"))
        self.assertEqual(result.minimum_order_amount, Decimal("20.00"))

    def test_partial_cascade_mixed(self) -> None:
        """Account override voor free_shipping, category voor minimum_order."""
        self.account.minimum_order_amount_override = None
        self.account.save()
        result = get_effective_thresholds(
            self.tenant, price_category=self.category, account=self.account
        )
        self.assertEqual(result.free_shipping_threshold, Decimal("75.00"))
        self.assertEqual(result.minimum_order_amount, Decimal("25.00"))

    # --- All None ---

    def test_all_none(self) -> None:
        self.tenant.free_shipping_threshold = None
        self.tenant.minimum_order_amount = None
        self.tenant.save()
        result = get_effective_thresholds(self.tenant)
        self.assertEqual(result, ThresholdResult(None, None))

    def test_tenant_none_category_none_account_none(self) -> None:
        self.tenant.free_shipping_threshold = None
        self.tenant.minimum_order_amount = None
        self.tenant.save()
        cat = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Leeg",
            slug="leeg",
            free_shipping_threshold=None,
            minimum_order_amount=None,
        )
        self.account.free_shipping_threshold_override = None
        self.account.minimum_order_amount_override = None
        self.account.save()
        result = get_effective_thresholds(self.tenant, price_category=cat, account=self.account)
        self.assertEqual(result, ThresholdResult(None, None))

    # --- Category only ---

    def test_category_only(self) -> None:
        self.tenant.free_shipping_threshold = None
        self.tenant.minimum_order_amount = None
        self.tenant.save()
        result = get_effective_thresholds(self.tenant, price_category=self.category)
        self.assertEqual(result.free_shipping_threshold, Decimal("100.00"))
        self.assertEqual(result.minimum_order_amount, Decimal("25.00"))
