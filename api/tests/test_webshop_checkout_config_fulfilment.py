"""Auto-gemergde from api/tests_checkout_config_fulfilment.py (3.2.4b)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from payments.models import TenantPaymentSettings
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class CheckoutConfigFulfilmentTests(MadeFlowTestCase):
    """Fulfilment mode in checkout-config API response."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save()

        self.api_client = APIClient()

        # Shipping product (needed for checkout-config)
        self.vat_high, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="Hoog",
            defaults={"slug": "hoog", "rate": Decimal("0.21")},
        )
        self.shipping_product = Product.objects.create(
            name="Verzendkosten",
            sku="SHIP01",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_high,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.price_category,
            price=Decimal("6.95"),
        )

        # B2B setup
        self.b2b_category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="B2B",
            slug="b2b",
            display_incl_vat=False,
            fulfilment_mode="pickup_and_delivery",
        )
        self.b2b_user = User.objects.create_user(username="b2b", password="b2bpass")
        self.b2b_customer = Customer.objects.create(
            tenant=self.tenant,
            name="B2B Klant",
            email="b2b@example.com",
            price_category=self.b2b_category,
        )
        self.b2b_account = CustomerAccount.objects.create(
            user=self.b2b_user,
            customer=self.b2b_customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_checkout_config_returns_fulfilment_mode(self) -> None:
        """checkout-config response contains fulfilment_mode key."""
        response = self.api_client.get("/api/checkout-config/")
        data = response.json()
        self.assertIn("fulfilment_mode", data)

    def test_checkout_config_retail_uses_tenant_default(self) -> None:
        """Anonymous request gets tenant default fulfilment_mode."""
        response = self.api_client.get("/api/checkout-config/")
        data = response.json()
        self.assertEqual(data["fulfilment_mode"], "pickup_only")

    def test_checkout_config_b2b_fulfilment_override(self) -> None:
        """B2B customer gets category fulfilment_mode override."""
        self.api_client.force_authenticate(user=self.b2b_user)
        response = self.api_client.get("/api/checkout-config/")
        data = response.json()
        self.assertEqual(data["fulfilment_mode"], "pickup_and_delivery")

    def test_checkout_config_includes_payment_methods(self) -> None:
        """checkout-config returns allowed_payment_methods."""
        response = self.api_client.get("/api/checkout-config/")
        data = response.json()
        self.assertIn("allowed_payment_methods", data)
        self.assertIn("mollie", data["allowed_payment_methods"])
        self.assertIn("payment_method_labels", data)

    def test_checkout_config_retail_returns_mollie_only(self) -> None:
        """Anonymous retail customer gets only mollie."""
        self.price_category.allowed_payment_methods = ["mollie"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        response = self.api_client.get("/api/checkout-config/")
        data = response.json()
        self.assertEqual(data["allowed_payment_methods"], ["mollie"])

    def test_checkout_config_b2b_includes_on_account(self) -> None:
        """B2B account with allows_on_account gets on_account option."""
        self.b2b_category.allowed_payment_methods = ["mollie", "on_account"]
        self.b2b_category.save(update_fields=["allowed_payment_methods"])
        self.b2b_account.allows_on_account = True
        self.b2b_account.save(update_fields=["allows_on_account"])
        self.api_client.force_authenticate(user=self.b2b_user)
        response = self.api_client.get("/api/checkout-config/")
        data = response.json()
        self.assertIn("on_account", data["allowed_payment_methods"])

    def test_checkout_config_b2b_without_on_account_permission(self) -> None:
        """B2B account without allows_on_account does not get on_account."""
        self.b2b_category.allowed_payment_methods = ["mollie", "on_account"]
        self.b2b_category.save(update_fields=["allowed_payment_methods"])
        self.b2b_account.allows_on_account = False
        self.b2b_account.save(update_fields=["allows_on_account"])
        self.api_client.force_authenticate(user=self.b2b_user)
        response = self.api_client.get("/api/checkout-config/")
        data = response.json()
        self.assertNotIn("on_account", data["allowed_payment_methods"])


class CheckoutConfigBitcoinLabelTests(CheckoutConfigFulfilmentTests):
    """Het bitcoin-label leest als een handeling, net als de andere methodes."""

    def test_bitcoin_label_is_werkwoordvorm(self) -> None:
        """Een kaal "Bitcoin" las als merk tussen "Online betalen" en "Afrekenen bij afhalen"."""
        self.price_category.allowed_payment_methods = ["mollie", "bitcoin"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

        with patch("payments.services_btcpay.BtcpayService.health_ok", return_value=True):
            response = self.api_client.get("/api/checkout-config/")

        labels = response.json()["payment_method_labels"]
        self.assertEqual(labels["bitcoin"], "Betalen met Bitcoin")


class CheckoutConfigLabelTaalTests(CheckoutConfigFulfilmentTests):
    """Labels van betaalwijzen in de paginataal (49T014); NL woordelijk gelijk."""

    def test_labels_volgen_de_taal(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        verwacht = {"nl": "Online betalen", "en": "Pay online", "de": "Online bezahlen"}
        verwacht["fr"] = "Payer en ligne"
        for taal, label in verwacht.items():
            with self.subTest(taal=taal):
                self.api_client.cookies["mf_language"] = taal
                response = self.api_client.get("/api/checkout-config/")
                self.assertEqual(response.json()["payment_method_labels"]["mollie"], label)
