"""Tests voor de account-Instellingen pagina (shop_settings view)."""

from __future__ import annotations

import json

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from products.models import PriceCategory


@override_settings(ROOT_URLCONF="shop.urls")
class SettingsPageTest(TestCase):
    """Tests voor de Instellingen-tab onder /account/instellingen/."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="info@test.nl", email="info@test.nl", password="testpass123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Info Klant",
            email="info@test.nl",
            price_category=self.retail,
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
            payment_term_days=14,
        )

    def test_login_required(self) -> None:
        """Anonieme gebruiker wordt naar login gestuurd."""
        response = self.client.get("/account/instellingen/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/login/", response["Location"])

    def test_renders_for_logged_in_user(self) -> None:
        """Ingelogde klant ziet de Instellingen-pagina met heading."""
        self.client.login(username="info@test.nl", password="testpass123")
        response = self.client.get("/account/instellingen/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Instellingen", content)
        self.assertIn("E-mailvoorkeuren", content)

    def test_reminder_days_json_in_context(self) -> None:
        """reminder_days_json is beschikbaar in context."""
        self.account.reminder_days = [0, 3]
        self.account.save(update_fields=["reminder_days"])
        self.client.login(username="info@test.nl", password="testpass123")
        response = self.client.get("/account/instellingen/")
        self.assertEqual(json.loads(response.context["reminder_days_json"]), [0, 3])

    def test_active_nav_link(self) -> None:
        """Instellingen-link in nav heeft active-modifier."""
        self.client.login(username="info@test.nl", password="testpass123")
        response = self.client.get("/account/instellingen/")
        content = response.content.decode()
        self.assertIn("account-nav-link account-nav-link--active", content)
