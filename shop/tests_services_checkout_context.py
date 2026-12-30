"""Exacte checkoutvoorinvulling en tenantgebonden accountselectie."""

import json
from typing import Any
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Address
from pricing.services import get_effective_fulfilment_mode
from products.models import PriceCategory
from shop.services.checkout_context import build_checkout_customer_context
from shop.views.checkout import checkout


class CheckoutCustomerContextTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.business = PriceCategory.objects.create(
            tenant=self.tenant, slug="zakelijk", name="Zakelijk", display_incl_vat=False
        )
        self.customer.price_category = self.business
        self.customer.company_name = "Bedrijf"
        self.customer.vat_id = "BTW"
        self.customer.kvk_number = "KVK"
        self.customer.save()
        self.account = CustomerAccount.objects.create(
            tenant=self.tenant, customer=self.customer, user=self.user, allows_on_account=True
        )
        self.foreign = CustomerAccount.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            user=self.other_user,
            allows_on_account=True,
        )
        self.billing = Address.objects.create(
            customer=self.customer,
            kind="billing",
            company="Adresbedrijf",
            address_1="Plein 4",
            postcode="1234AB",
            city="Utrecht",
        )
        self.shipping = Address.objects.create(
            customer=self.customer,
            kind="shipping",
            first_name="Andere",
            last_name="Ontvanger",
            address_1="Straat 12",
            postcode="2345BC",
            city="Amsterdam",
        )

    def page_context(self, account: CustomerAccount | None) -> tuple[dict[str, Any], Any]:
        request = RequestFactory().get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = self.user
        with (
            patch("accounts.utils.get_customer_account", return_value=account),
            patch("shop.views.checkout.render", return_value=HttpResponse()) as render,
            patch(
                "shop.views.checkout.get_effective_fulfilment_mode",
                wraps=get_effective_fulfilment_mode,
            ) as mode,
        ):
            checkout(request)
        return render.call_args.args[2], mode.call_args.args[1]

    def expected_data(self) -> dict[str, Any]:
        return {
            "customer_name": self.customer.name,
            "customer_email": self.customer.email,
            "customer_phone": self.customer.phone,
            "company_name": "Bedrijf",
            "billing_vat_id": "BTW",
            "billing_kvk_number": "KVK",
            "billing_company": "Bedrijf",
            "billing_name": self.customer.name,
            "billing_address_1": "Plein 4",
            "billing_postcode": "1234AB",
            "billing_city": "Utrecht",
            "want_invoice": True,
            "shipping_name": "Andere Ontvanger",
            "shipping_company": "Bedrijf",
            "shipping_address_1": "Straat 12",
            "shipping_postcode": "2345BC",
            "shipping_city": "Amsterdam",
            "different_billing": True,
        }

    def test_full_prefill_uses_customer_company_and_address_name_fallback(self) -> None:
        context, category = self.page_context(self.account)
        self.assertEqual(json.loads(context["initial_data_json"]), self.expected_data())
        self.assertTrue(context["allows_on_account"])
        self.assertTrue(json.loads(context["recurring_options_json"])["allowsOnAccount"])
        self.assertEqual(category, self.business)

    def test_inactive_foreign_and_guest_have_no_prefill_or_account_permission(self) -> None:
        self.account.is_active = False
        for account in (self.account, self.foreign, None):
            with self.subTest(account=account):
                context, category = self.page_context(account)
                self.assertEqual(json.loads(context["initial_data_json"]), {})
                self.assertFalse(context["allows_on_account"])
                self.assertEqual(category, self.price_category)

    def test_shipping_without_billing_does_not_request_invoice(self) -> None:
        self.billing.delete()
        context, _ = self.page_context(self.account)
        data = json.loads(context["initial_data_json"])
        self.assertNotIn("want_invoice", data)
        self.assertNotIn("different_billing", data)
        self.assertEqual(data["shipping_name"], "Andere Ontvanger")

    def test_guest_without_default_price_category_keeps_none(self) -> None:
        PriceCategory.objects.filter(tenant=self.tenant).update(is_default=False)
        context, category = self.page_context(None)
        self.assertEqual(json.loads(context["initial_data_json"]), {})
        self.assertIsNone(category)

    def test_build_checkout_customer_context_has_two_address_queries_and_no_writes(self) -> None:
        with self.assertNumQueries(2):
            result = build_checkout_customer_context(self.tenant, self.account)
        self.assertEqual(result.initial_data, self.expected_data())
        self.assertTrue(result.allows_on_account)
        self.assertIs(result.price_category, self.business)
        self.assertEqual(Address.objects.filter(customer=self.customer).count(), 2)

    def test_build_checkout_customer_context_rejected_accounts_only_query_own_default(self) -> None:
        self.account.is_active = False
        for account in (self.account, self.foreign, None):
            with self.subTest(account=account), self.assertNumQueries(1):
                result = build_checkout_customer_context(self.tenant, account)
                self.assertEqual(result.initial_data, {})
                self.assertFalse(result.allows_on_account)
                self.assertEqual(result.price_category, self.price_category)
