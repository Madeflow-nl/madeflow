from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from products.models import PriceCategory


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutFulfilmentCascadeTests(MadeFlowTestCase):
    """Fulfilment mode cascade in checkout and products views."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.domain = "test.localhost"
        self.tenant.save()

        # B2B category with different fulfilment mode
        self.b2b_category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="B2B",
            slug="b2b",
            display_incl_vat=False,
            fulfilment_mode="pickup_and_delivery",
        )

        # B2B customer + account + user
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

        # Anonymous client (not logged in)
        self.anon_client = Client()

    def test_checkout_retail_gets_tenant_fulfilment(self) -> None:
        """Anonymous checkout page shows tenant fulfilment_mode."""
        response = self.anon_client.get("/bestellen/", HTTP_HOST="test.localhost")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["fulfilment_mode"], "pickup_only")

    def test_checkout_b2b_gets_category_fulfilment(self) -> None:
        """Logged-in B2B customer gets category fulfilment_mode on checkout."""
        b2b_client = Client()
        b2b_client.login(username="b2b", password="b2bpass")
        response = b2b_client.get("/bestellen/", HTTP_HOST="test.localhost")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["fulfilment_mode"], "pickup_and_delivery")

    def test_products_page_retail_fulfilment(self) -> None:
        """Anonymous products page shows tenant fulfilment_mode."""
        response = self.anon_client.get("/assortiment/?browse=1", HTTP_HOST="test.localhost")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["fulfilment_mode"], "pickup_only")

    def test_products_page_b2b_fulfilment(self) -> None:
        """Logged-in B2B customer gets category fulfilment_mode on products page."""
        b2b_client = Client()
        b2b_client.login(username="b2b", password="b2bpass")
        response = b2b_client.get("/assortiment/?browse=1", HTTP_HOST="test.localhost")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["fulfilment_mode"], "pickup_and_delivery")
