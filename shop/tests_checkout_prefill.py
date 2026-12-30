"""Tests for B2B checkout address prefill."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase, override_settings

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_utils import delete_all_tenants
from customers.models import Address, Customer
from products.models import PriceCategory
from shop.views.checkout import checkout


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutPrefillTestCase(TestCase):
    """Base test case for checkout prefill tests."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Test Bakkerij",
            slug="testbakkerij",
            domain="testbakkerij.nl",
        )
        PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
            phone="0612345678",
            company_name="Jansen BV",
            vat_id="NL123456789B01",
            kvk_number="12345678",
        )
        self.user = User.objects.create_user(
            username="jan@example.com",
            email="jan@example.com",
            password="testpass123",
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )
        self.billing = Address.objects.create(
            customer=self.customer,
            kind="billing",
            company="Jansen BV",
            first_name="Jan",
            last_name="Jansen",
            address_1="Kerkstraat 1",
            postcode="1234AB",
            city="Amsterdam",
        )
        self.shipping = Address.objects.create(
            customer=self.customer,
            kind="shipping",
            first_name="Jan",
            last_name="Jansen",
            address_1="Dorpsstraat 5",
            postcode="5678CD",
            city="Utrecht",
        )
        self.factory = RequestFactory()

    def _get_initial_data(self, user: Any = None) -> dict[str, Any]:
        """Call the checkout view directly and extract initial_data_json from context."""
        request = self.factory.get("/bestellen/", HTTP_HOST="testbakkerij.nl")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        if user:
            request.user = user
        else:
            from django.contrib.auth.models import AnonymousUser

            request.user = AnonymousUser()

        with patch("shop.views.checkout.render") as mock_render:
            mock_render.return_value = "ok"
            checkout(request)
            context = mock_render.call_args[0][2]
            return dict(json.loads(context["initial_data_json"]))


class LoggedInPrefillTests(CheckoutPrefillTestCase):
    """Tests for logged-in B2B customer prefill."""

    def test_billing_fields_prefilled(self) -> None:
        """Billing address fields are prefilled for logged-in B2B customer."""
        data = self._get_initial_data(self.user)
        self.assertEqual(data["billing_company"], "Jansen BV")
        self.assertEqual(data["billing_name"], "Jan Jansen")
        self.assertEqual(data["billing_address_1"], "Kerkstraat 1")
        self.assertEqual(data["billing_postcode"], "1234AB")
        self.assertEqual(data["billing_city"], "Amsterdam")

    def test_shipping_fields_prefilled(self) -> None:
        """Shipping address fields are prefilled for logged-in B2B customer."""
        data = self._get_initial_data(self.user)
        self.assertEqual(data["shipping_name"], "Jan Jansen")
        self.assertEqual(data["shipping_address_1"], "Dorpsstraat 5")
        self.assertEqual(data["shipping_postcode"], "5678CD")
        self.assertEqual(data["shipping_city"], "Utrecht")

    def test_shipping_company_from_customer_not_address(self) -> None:
        """shipping_company uses Customer.company_name, not Address.company."""
        self.shipping.company = ""
        self.shipping.save()
        data = self._get_initial_data(self.user)
        self.assertEqual(data["shipping_company"], "Jansen BV")

    def test_customer_fields_prefilled(self) -> None:
        """Customer-level fields are prefilled."""
        data = self._get_initial_data(self.user)
        self.assertEqual(data["customer_name"], "Jan Jansen")
        self.assertEqual(data["customer_email"], "jan@example.com")
        self.assertEqual(data["customer_phone"], "0612345678")

    def test_b2b_fields_prefilled(self) -> None:
        """B2B-specific fields (company, VAT, KvK) are prefilled."""
        data = self._get_initial_data(self.user)
        self.assertEqual(data["company_name"], "Jansen BV")
        self.assertEqual(data["billing_vat_id"], "NL123456789B01")
        self.assertEqual(data["billing_kvk_number"], "12345678")

    def test_want_invoice_set_with_billing(self) -> None:
        """want_invoice is True when billing address exists."""
        data = self._get_initial_data(self.user)
        self.assertTrue(data["want_invoice"])

    def test_different_billing_set_with_both_addresses(self) -> None:
        """different_billing is True when both billing and shipping exist."""
        data = self._get_initial_data(self.user)
        self.assertTrue(data["different_billing"])

    def test_no_different_billing_without_shipping(self) -> None:
        """different_billing absent when only billing address exists."""
        self.shipping.delete()
        data = self._get_initial_data(self.user)
        self.assertNotIn("different_billing", data)

    def test_billing_company_from_customer_not_address(self) -> None:
        """billing_company uses Customer.company_name, not Address.company."""
        self.billing.company = ""
        self.billing.save()
        data = self._get_initial_data(self.user)
        self.assertEqual(data["billing_company"], "Jansen BV")

    def test_vat_and_kvk_prefilled(self) -> None:
        """vat_id and kvk_number from Customer are prefilled in checkout."""
        data = self._get_initial_data(self.user)
        self.assertEqual(data["billing_vat_id"], "NL123456789B01")
        self.assertEqual(data["billing_kvk_number"], "12345678")

    def test_retail_customer_no_company(self) -> None:
        """Retail customer without company_name sees no company fields, no crash."""
        self.customer.company_name = ""
        self.customer.vat_id = ""
        self.customer.kvk_number = ""
        self.customer.save()
        self.billing.company = ""
        self.billing.save()
        data = self._get_initial_data(self.user)
        self.assertNotIn("company_name", data)
        # billing_company is still set (to empty string) when billing address exists
        self.assertEqual(data.get("billing_company", ""), "")

    def test_no_b2b_fields_without_company(self) -> None:
        """B2B fields absent when customer has no company_name."""
        self.customer.company_name = ""
        self.customer.vat_id = ""
        self.customer.kvk_number = ""
        self.customer.save()
        data = self._get_initial_data(self.user)
        self.assertNotIn("company_name", data)
        self.assertNotIn("billing_vat_id", data)
        self.assertNotIn("billing_kvk_number", data)


class AnonymousPrefillTests(CheckoutPrefillTestCase):
    """Tests for anonymous (not logged-in) checkout."""

    def test_no_prefill_for_anonymous(self) -> None:
        """Anonymous users get empty initial data."""
        data = self._get_initial_data()
        self.assertEqual(data, {})
