from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.test import TestCase, override_settings
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from products.models import PriceCategory


@override_settings(ROOT_URLCONF="shop.urls")
class ShopLoginFrontendTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="login@test.com", email="login@test.com", password="testpass123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Login Klant",
            email="login@test.com",
            price_category=self.retail,
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_login_page_loads(self) -> None:
        """Login pagina laadt correct (200) en bevat formulier."""
        response = self.client.get("/account/login/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Inloggen")
        self.assertContains(response, 'name="email"')
        self.assertContains(response, 'name="password"')

    def test_login_success_redirects(self) -> None:
        """Login met correcte credentials: redirect naar bestellingen."""
        response = self.client.post(
            "/account/login/",
            {"email": "login@test.com", "password": "testpass123"},
        )
        self.assertRedirects(response, "/account/bestellingen/", fetch_redirect_response=False)

    def test_login_wrong_credentials_shows_error(self) -> None:
        """Login met foute credentials: foutmelding zichtbaar, geen redirect."""
        response = self.client.post(
            "/account/login/",
            {"email": "login@test.com", "password": "fout"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Onjuist e-mailadres of wachtwoord")

    def test_login_preserves_next_parameter(self) -> None:
        """Login redirect respecteert next-parameter."""
        response = self.client.post(
            "/account/login/?next=/assortiment/",
            {"email": "login@test.com", "password": "testpass123"},
        )
        self.assertRedirects(response, "/assortiment/", fetch_redirect_response=False)

    def test_login_page_contains_forgot_link(self) -> None:
        """Login pagina bevat link naar wachtwoord vergeten."""
        response = self.client.get("/account/login/")
        self.assertContains(response, "/account/wachtwoord-vergeten/")

    def test_login_page_contains_signup_button(self) -> None:
        """Wie nog geen account heeft ziet de ingang op de login-pagina zelf."""
        response = self.client.get("/account/login/")

        self.assertContains(response, "/account/aanmaken/")
        self.assertContains(response, "Maak een account aan")

    def test_signup_button_staat_er_ook_met_inloglink_aan(self) -> None:
        """De knop hangt niet aan de inloglink-schakelaar."""
        self.tenant.magic_link_enabled = True
        self.tenant.save(update_fields=["magic_link_enabled"])

        response = self.client.get("/account/login/")

        self.assertContains(response, "Maak een account aan")

    def test_inloglink_sent_pagina_wijst_naar_aanmelden(self) -> None:
        """De dode tekst 'plaats eerst een bestelling' is een echte wegwijzer geworden."""
        self.tenant.magic_link_enabled = True
        self.tenant.save(update_fields=["magic_link_enabled"])

        response = self.client.post("/account/inloglink/", {"email": "onbekend@example.com"})

        self.assertContains(response, "Nog geen account?")
        self.assertContains(response, "/account/aanmaken/")
        self.assertNotContains(response, "Plaats een bestelling, dan kun je daarna")


@override_settings(ROOT_URLCONF="shop.urls")
class ShopPasswordResetFrontendTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="reset@test.com", email="reset@test.com", password="testpass123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Reset Klant",
            email="reset@test.com",
            price_category=self.retail,
        )
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_password_forgot_page_loads(self) -> None:
        """Wachtwoord-vergeten pagina laadt correct (GET)."""
        response = self.client.get("/account/wachtwoord-vergeten/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wachtwoord vergeten")
        self.assertContains(response, 'name="email"')

    @patch("accounts.views.shop_auth.send_password_link")
    def test_password_forgot_post_shows_confirmation(self, mock_send: Any) -> None:
        """Na submit toont altijd bevestigingsbericht."""
        mock_send.return_value = True
        response = self.client.post(
            "/account/wachtwoord-vergeten/",
            {"email": "reset@test.com"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Als dit e-mailadres bij ons bekend is")


@override_settings(ROOT_URLCONF="shop.urls")
class ShopPasswordSetFrontendTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="setpw@test.com", email="setpw@test.com", password="oldpass"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="SetPW Klant",
            email="setpw@test.com",
            price_category=self.retail,
        )
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )
        self.uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        self.token = default_token_generator.make_token(self.user)

    def test_password_set_page_loads(self) -> None:
        """Wachtwoord-instellen pagina laadt correct met geldig token."""
        url = f"/account/wachtwoord-instellen/{self.uid}/{self.token}/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nieuw wachtwoord instellen")
        self.assertContains(response, 'name="new_password1"')

    def test_password_set_works_with_valid_token(self) -> None:
        """Wachtwoord instellen met geldig token werkt en redirect."""
        url = f"/account/wachtwoord-instellen/{self.uid}/{self.token}/"
        response = self.client.post(
            url,
            {"new_password1": "NieuwWachtw00rd!", "new_password2": "NieuwWachtw00rd!"},
        )
        self.assertRedirects(response, "/account/bestellingen/", fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NieuwWachtw00rd!"))

    def test_password_set_invalid_token_shows_error(self) -> None:
        """Ongeldige token toont vriendelijke foutmelding."""
        url = f"/account/wachtwoord-instellen/{self.uid}/invalid-token/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Ongeldige of verlopen link", status_code=400)
        self.assertContains(response, "wachtwoord vergeten", status_code=400)

    def test_password_set_mismatch_shows_error(self) -> None:
        """Niet-overeenkomende wachtwoorden tonen foutmelding."""
        url = f"/account/wachtwoord-instellen/{self.uid}/{self.token}/"
        response = self.client.post(
            url,
            {"new_password1": "PassA123!", "new_password2": "PassB456!"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wachtwoorden komen niet overeen")
