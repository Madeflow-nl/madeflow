"""Tests voor het bitcoin-datamodel (PLAN_BITCOIN_BETAALMETHODE COMMIT_1).

Additief fundament: "bitcoin" in de betaalmethode-constanten, btcpay_invoice_id
op Payment, BTCPay-koppelvelden op TenantPaymentSettings en de feature gate
Tenant.bitcoin_enabled. Nog geen service-, view- of UI-code.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.constants import (
    BACKOFFICE_ORDER_PAYMENT_METHODS,
    COUNTER_PAYMENT_METHODS,
    REVENUE_PAYMENT_METHODS,
    VALID_PAYMENT_METHOD_CODES,
)
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from payments.models import Payment, TenantPaymentSettings


class BitcoinPaymentMethodConstantsTests(MadeFlowTestCase):
    """ "bitcoin" zit in de juiste constanten-sets en bewust NIET in de kassa-sets."""

    def test_bitcoin_in_valid_payment_method_codes(self) -> None:
        self.assertIn("bitcoin", VALID_PAYMENT_METHOD_CODES)

    def test_bitcoin_in_revenue_payment_methods(self) -> None:
        """Bitcoin telt mee in de dagomzet, anders valt de verkoop stil uit beeld."""
        self.assertIn("bitcoin", REVENUE_PAYMENT_METHODS)

    def test_bitcoin_not_in_backoffice_order_payment_methods(self) -> None:
        """Buiten scope v1: geen bitcoin-betaalverzoek vanuit de backoffice."""
        self.assertNotIn("bitcoin", BACKOFFICE_ORDER_PAYMENT_METHODS)

    def test_bitcoin_not_in_counter_payment_methods(self) -> None:
        """Buiten scope v1: geen bitcoin aan de kassa."""
        self.assertNotIn("bitcoin", COUNTER_PAYMENT_METHODS)

    def test_bitcoin_in_order_payment_method_choices(self) -> None:
        codes = {code for code, _ in Order.PAYMENT_METHOD_CHOICES}
        self.assertIn("bitcoin", codes)
        labels = dict(Order.PAYMENT_METHOD_CHOICES)
        self.assertEqual(labels["bitcoin"], "Bitcoin")


class PaymentBtcpayInvoiceIdTests(MadeFlowTestCase):
    """Een Payment kan een BTCPay-invoice dragen zonder Mollie-id."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel BTC", type="shop", is_active=True
        )

    def _order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="bitcoin",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )

    def test_payment_with_btcpay_invoice_id_and_no_mollie_id(self) -> None:
        payment = Payment.objects.create(
            order=self._order(),
            amount=Decimal("12.50"),
            status="pending",
            btcpay_invoice_id="9GP2Rt6cqDvXKYyVUuvQzS",
        )
        payment.refresh_from_db()
        self.assertEqual(payment.btcpay_invoice_id, "9GP2Rt6cqDvXKYyVUuvQzS")
        self.assertIsNone(payment.mollie_payment_id)

    def test_btcpay_invoice_id_default_none(self) -> None:
        payment = Payment.objects.create(
            order=self._order(),
            amount=Decimal("12.50"),
            status="pending",
        )
        self.assertIsNone(payment.btcpay_invoice_id)


class TenantPaymentSettingsBtcpayFieldsTests(MadeFlowTestCase):
    """BTCPay-koppelvelden bestaan; default-leeg betekent niet-gekoppeld."""

    def test_btcpay_fields_default_empty_on_auto_created_settings(self) -> None:
        new_tenant = Tenant.objects.create(name="BTC Bakker", slug="btc-bakker")
        settings = TenantPaymentSettings.objects.get(tenant=new_tenant)
        self.assertEqual(settings.btcpay_server_url, "")
        self.assertEqual(settings.btcpay_store_id, "")
        self.assertEqual(settings.btcpay_api_key, "")
        self.assertEqual(settings.btcpay_webhook_secret, "")

    def test_btcpay_configured_false_when_empty(self) -> None:
        settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        self.assertFalse(settings.btcpay_configured)

    def test_btcpay_configured_false_when_partially_filled(self) -> None:
        """Elke ontbrekende waarde = niet-gekoppeld (fail-closed)."""
        settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings.btcpay_server_url = "https://btcpay.example.nl"
        settings.btcpay_store_id = "store123"
        settings.btcpay_api_key = "token_abc"
        # webhook_secret blijft leeg
        settings.save()
        self.assertFalse(settings.btcpay_configured)

    def test_btcpay_configured_true_when_all_four_filled(self) -> None:
        settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings.btcpay_server_url = "https://btcpay.example.nl"
        settings.btcpay_store_id = "store123"
        settings.btcpay_api_key = "token_abc"
        settings.btcpay_webhook_secret = "whsec_xyz"
        settings.save()
        settings.refresh_from_db()
        self.assertTrue(settings.btcpay_configured)


class TenantBitcoinEnabledTests(MadeFlowTestCase):
    """Feature gate bitcoin_enabled staat default uit."""

    def test_bitcoin_enabled_default_false(self) -> None:
        new_tenant = Tenant.objects.create(name="Gate Bakker", slug="gate-bakker")
        self.assertFalse(new_tenant.bitcoin_enabled)
