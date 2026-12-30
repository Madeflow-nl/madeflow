"""Tests for payment method cascade."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from core.test_base import MadeFlowTestCase
from pricing.services import get_effective_payment_methods
from products.models import PriceCategory


class PaymentMethodCascadeTests(MadeFlowTestCase):
    """Tests for get_effective_payment_methods()."""

    def test_default_retail_returns_mollie(self) -> None:
        """Retail category with default returns only mollie."""
        self.price_category.allowed_payment_methods = ["mollie"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        methods = get_effective_payment_methods(self.tenant, self.price_category)
        self.assertEqual(methods, ["mollie"])

    def test_b2b_with_on_account(self) -> None:
        """B2B category with on_account, active account."""
        from accounts.models import CustomerAccount

        b2b_cat = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            is_default=False,
            display_incl_vat=False,
            allowed_payment_methods=["mollie", "on_account"],
        )
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        methods = get_effective_payment_methods(self.tenant, b2b_cat, customer_account=account)
        self.assertIn("mollie", methods)
        self.assertIn("on_account", methods)

    def test_on_account_removed_without_account(self) -> None:
        """on_account filtered out when no account."""
        b2b_cat = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            is_default=False,
            display_incl_vat=False,
            allowed_payment_methods=["mollie", "on_account"],
        )
        methods = get_effective_payment_methods(self.tenant, b2b_cat, customer_account=None)
        self.assertIn("mollie", methods)
        self.assertNotIn("on_account", methods)

    def test_on_account_removed_when_not_allowed(self) -> None:
        """on_account filtered out when allows_on_account=False."""
        from accounts.models import CustomerAccount

        b2b_cat = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            is_default=False,
            display_incl_vat=False,
            allowed_payment_methods=["mollie", "on_account"],
        )
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=False,
        )
        methods = get_effective_payment_methods(self.tenant, b2b_cat, customer_account=account)
        self.assertNotIn("on_account", methods)

    def test_cod_removed_for_delivery_only(self) -> None:
        """cod filtered out when fulfilment is delivery_only."""
        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        methods = get_effective_payment_methods(
            self.tenant,
            self.price_category,
            fulfilment_mode="delivery_only",
        )
        self.assertIn("mollie", methods)
        self.assertNotIn("cod", methods)

    def test_cod_allowed_for_pickup(self) -> None:
        """cod available when fulfilment includes pickup."""
        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        methods = get_effective_payment_methods(
            self.tenant,
            self.price_category,
            fulfilment_mode="pickup_only",
        )
        self.assertIn("cod", methods)

    def test_cod_uses_fulfilment_cascade(self) -> None:
        """cod check falls back to category then tenant fulfilment."""
        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.fulfilment_mode = ""
        self.price_category.save(update_fields=["allowed_payment_methods", "fulfilment_mode"])
        self.tenant.fulfilment_mode = "delivery_only"
        self.tenant.save(update_fields=["fulfilment_mode"])
        methods = get_effective_payment_methods(
            self.tenant,
            self.price_category,
        )
        self.assertNotIn("cod", methods)

    def test_empty_methods_fallback_to_mollie(self) -> None:
        """Empty allowed_payment_methods falls back to mollie."""
        self.price_category.allowed_payment_methods = []
        self.price_category.save(update_fields=["allowed_payment_methods"])
        methods = get_effective_payment_methods(self.tenant, self.price_category)
        self.assertEqual(methods, ["mollie"])

    def test_all_methods_filtered_falls_back_to_mollie(self) -> None:
        """If all methods get filtered, fall back to mollie."""
        self.price_category.allowed_payment_methods = ["on_account"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        # No account, so on_account gets filtered, leaving nothing
        methods = get_effective_payment_methods(self.tenant, self.price_category)
        self.assertEqual(methods, ["mollie"])

    def test_multiple_methods_returned_in_order(self) -> None:
        """Methods returned in configured order."""
        self.price_category.allowed_payment_methods = [
            "mollie",
            "cod",
            "on_account",
        ]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        from accounts.models import CustomerAccount

        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        methods = get_effective_payment_methods(
            self.tenant,
            self.price_category,
            customer_account=account,
            fulfilment_mode="pickup_only",
        )
        self.assertEqual(methods, ["mollie", "cod", "on_account"])

    def test_location_excludes_cod(self) -> None:
        """Location with excluded_payment_methods=["cod"] filters cod out."""
        from orders.models import PickupLocation

        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Reseller",
            type="reseller",
            excluded_payment_methods=["cod"],
        )
        methods = get_effective_payment_methods(
            self.tenant,
            self.price_category,
            fulfilment_mode="pickup_only",
            pickup_location=location,
        )
        self.assertIn("mollie", methods)
        self.assertNotIn("cod", methods)

    def test_location_empty_excluded_keeps_all(self) -> None:
        """Location with empty excluded list does not filter anything."""
        from orders.models import PickupLocation

        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            excluded_payment_methods=[],
        )
        methods = get_effective_payment_methods(
            self.tenant,
            self.price_category,
            fulfilment_mode="pickup_only",
            pickup_location=location,
        )
        self.assertEqual(methods, ["mollie", "cod"])

    def test_no_location_skips_exclusion(self) -> None:
        """Without pickup_location, exclusion step is skipped."""
        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        methods = get_effective_payment_methods(
            self.tenant,
            self.price_category,
            fulfilment_mode="pickup_only",
            pickup_location=None,
        )
        self.assertEqual(methods, ["mollie", "cod"])

    def test_location_excludes_already_absent_method(self) -> None:
        """Location excluding a method not in PriceCategory does not crash."""
        from orders.models import PickupLocation

        self.price_category.allowed_payment_methods = ["mollie"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt",
            type="market",
            excluded_payment_methods=["cod", "on_account"],
        )
        methods = get_effective_payment_methods(
            self.tenant,
            self.price_category,
            pickup_location=location,
        )
        self.assertEqual(methods, ["mollie"])


class BitcoinCascadeGateTests(MadeFlowTestCase):
    """Bitcoin in de cascade alleen achter de drievoudige poort (COMMIT_5).

    Feature-flag + complete BTCPay-config + gezonde node; elke ontbrekende
    voorwaarde filtert 'm fail-closed weg, ook bij handmatige opname in
    allowed_payment_methods.
    """

    def setUp(self) -> None:
        super().setUp()
        from django.core.cache import cache

        cache.clear()  # health-cache mag niet lekken tussen tests
        self.price_category.allowed_payment_methods = ["mollie", "bitcoin"]
        self.price_category.save(update_fields=["allowed_payment_methods"])

    def _configure_btcpay(self) -> None:
        from payments.models import TenantPaymentSettings

        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=True)
    def test_bitcoin_present_with_full_gate(self, mock_health: MagicMock) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        self._configure_btcpay()
        methods = get_effective_payment_methods(self.tenant, self.price_category)
        self.assertIn("bitcoin", methods)

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=True)
    def test_bitcoin_absent_without_feature_flag(self, mock_health: MagicMock) -> None:
        self._configure_btcpay()
        methods = get_effective_payment_methods(self.tenant, self.price_category)
        self.assertNotIn("bitcoin", methods)

    def test_bitcoin_absent_without_config(self) -> None:
        """Handmatig 'bitcoin' in allowed_payment_methods zonder config: weggefilterd."""
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        methods = get_effective_payment_methods(self.tenant, self.price_category)
        self.assertNotIn("bitcoin", methods)

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=False)
    def test_bitcoin_absent_when_node_unhealthy(self, mock_health: MagicMock) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        self._configure_btcpay()
        methods = get_effective_payment_methods(self.tenant, self.price_category)
        self.assertNotIn("bitcoin", methods)

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=True)
    def test_mollie_untouched_by_bitcoin_gate(self, mock_health: MagicMock) -> None:
        """De vangnet-regel 'altijd minstens mollie' blijft staan."""
        methods = get_effective_payment_methods(self.tenant, self.price_category)
        self.assertIn("mollie", methods)
