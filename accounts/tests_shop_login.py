"""Tests for shop_login open redirect protection."""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Customer


@override_settings(
    ROOT_URLCONF="shop.urls",
    ALLOWED_HOSTS=["*"],
)
class ShopLoginRedirectTests(MadeFlowTestCase):
    """Verify that the next parameter is validated against open redirects."""

    def setUp(self) -> None:
        super().setUp()
        self.shop_user = User.objects.create_user(
            username="shop@example.com", email="shop@example.com", password="shoppass"
        )
        self.shop_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Piet Bakker",
            email="shop@example.com",
            phone="0612345678",
        )
        self.account = CustomerAccount.objects.create(
            user=self.shop_user,
            customer=self.shop_customer,
            tenant=self.tenant,
            is_active=True,
        )
        self.shop_client = Client()
        self.login_data = {
            "email": "shop@example.com",
            "password": "shoppass",
        }

    @patch("accounts.views.shop_auth.verify_turnstile", return_value=True)
    def _login(self, _mock_turnstile: object, next_url: str = "") -> str:
        """POST login and return the redirect Location."""
        data = {**self.login_data}
        if next_url:
            data["next"] = next_url
        resp = self.shop_client.post("/account/login/", data)
        self.assertEqual(resp.status_code, 302, resp.content.decode()[:500])
        return str(resp["Location"])

    def test_redirect_to_safe_path(self) -> None:
        url = self._login(next_url="/account/gegevens/")
        self.assertEqual(url, "/account/gegevens/")

    def test_redirect_blocks_external_url(self) -> None:
        url = self._login(next_url="https://evil.com/steal")
        self.assertEqual(url, "/account/bestellingen/")

    def test_redirect_blocks_protocol_relative_url(self) -> None:
        url = self._login(next_url="//evil.com/steal")
        self.assertEqual(url, "/account/bestellingen/")

    def test_redirect_brengt_de_checkoutkeuze_terug(self) -> None:
        """Vaste bestelling als gast (COMMIT_16): dag, locatie en ritme overleven het inloggen."""
        url = self._login(next_url="/bestellen/?date=2026-09-20&location=7&ritme=biweekly")
        self.assertEqual(url, "/bestellen/?date=2026-09-20&location=7&ritme=biweekly")

    def test_redirect_default_without_next(self) -> None:
        url = self._login()
        self.assertEqual(url, "/account/bestellingen/")
