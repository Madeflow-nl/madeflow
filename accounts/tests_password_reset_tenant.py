"""Tests for tenant isolation in password reset flow."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.test import Client, override_settings
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.models import CustomerAccount
from core.test_base import TwoTenantTestCase
from customers.models import Customer


@override_settings(
    ROOT_URLCONF="shop.urls",
    ALLOWED_HOSTS=["*"],
)
class PasswordResetTenantIsolationTests(TwoTenantTestCase):
    """Password reset link from tenant A must not work on tenant B."""

    def setUp(self) -> None:
        super().setUp()

        # Shop user on tenant A
        self.shop_user = User.objects.create_user(
            username="shop@example.com",
            email="shop@example.com",
            password="oldpass",
        )
        shop_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Klant A",
            email="shop@example.com",
            phone="0612345678",
        )
        CustomerAccount.objects.create(
            user=self.shop_user,
            customer=shop_customer,
            tenant=self.tenant,
            is_active=True,
        )

        # Generate valid reset token
        self.uidb64 = urlsafe_base64_encode(force_bytes(self.shop_user.pk))
        self.token = default_token_generator.make_token(self.shop_user)
        self.shop_client = Client()

    def test_reset_on_own_tenant_works(self) -> None:
        """GET shows form with valid token."""
        url = f"/account/wachtwoord-instellen/{self.uidb64}/{self.token}/"
        resp = self.shop_client.get(url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)

    def test_reset_on_other_tenant_blocked(self) -> None:
        """Reset link from tenant A returns error on tenant B's domain."""
        url = f"/account/wachtwoord-instellen/{self.uidb64}/{self.token}/"
        resp = self.shop_client.get(url, HTTP_HOST=self.OTHER_DOMAIN)
        self.assertEqual(resp.status_code, 400)
