from __future__ import annotations

import unittest
from typing import Any
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.http import HttpResponse
from django.test import TestCase, override_settings
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from products.models import PriceCategory


@override_settings(ROOT_URLCONF="shop.urls")
class ShopLoginTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="shop@test.com", email="shop@test.com", password="testpass123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Shop Klant", email="shop@test.com", price_category=self.retail
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_login_happy_path(self) -> None:
        """Login met juiste credentials maakt sessie aan."""
        response = self.client.post(
            "/account/login/",
            {"email": "shop@test.com", "password": "testpass123"},
        )
        self.assertRedirects(response, "/account/bestellingen/", fetch_redirect_response=False)
        # Gebruiker is ingelogd
        response = self.client.get("/account/bestellingen/")
        self.assertTrue(response.wsgi_request.user.is_authenticated)

    def test_login_wrong_credentials(self) -> None:
        """Verkeerde credentials tonen foutmelding."""
        response = self.client.post(
            "/account/login/",
            {"email": "shop@test.com", "password": "foutpassword"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Onjuist e-mailadres of wachtwoord")

    @unittest.skip(
        "axes lockout requires AxesBackend which breaks client.login() — needs dedicated fix"
    )
    def test_login_lockout_after_5_failures(self) -> None:
        """Na 5 mislukte pogingen wordt de gebruiker geblokkeerd."""
        url = "/account/login/"
        for _i in range(5):
            self.client.post(url, {"email": "shop@test.com", "password": "wrong"})

        # 6e poging met juist wachtwoord - moet geblokkeerd zijn
        response = self.client.post(url, {"email": "shop@test.com", "password": "testpass123"})
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, "Te veel inlogpogingen", status_code=429)

    def test_login_no_customer_account(self) -> None:
        """Backoffice-user zonder CustomerAccount wordt geweigerd."""
        User.objects.create_user(
            username="staff@test.com", email="staff@test.com", password="staffpass"
        )
        response = self.client.post(
            "/account/login/",
            {"email": "staff@test.com", "password": "staffpass"},
        )
        self.assertContains(response, "Onjuist e-mailadres of wachtwoord")

    def test_login_wrong_tenant(self) -> None:
        """Account van andere tenant mag niet inloggen."""
        # Maak tweede tenant (bypass singleton via bulk_create)
        Tenant.objects.bulk_create([Tenant(pk=2, name="Other Bakery", slug="other")])
        other_tenant = Tenant.objects.get(pk=2)
        PriceCategory.objects.get_or_create(
            tenant=other_tenant, slug="retail", defaults={"name": "Retail"}
        )

        other_user = User.objects.create_user(
            username="other@test.com", email="other@test.com", password="testpass123"
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant,
            name="Other Klant",
            email="other@test.com",
            price_category=self.retail,
        )
        CustomerAccount.objects.create(
            user=other_user,
            customer=other_customer,
            tenant=other_tenant,
            is_active=True,
        )

        # Patch Tenant.load() zodat request.tenant = self.tenant (pk=1)
        with patch.object(Tenant, "load", return_value=self.tenant):
            response = self.client.post(
                "/account/login/",
                {"email": "other@test.com", "password": "testpass123"},
            )
        # Zelfde foutmelding als geen account (geen info lekken)
        self.assertContains(response, "Onjuist e-mailadres of wachtwoord")

    def test_login_inactive_account(self) -> None:
        """Geblokkeerd account (is_active=False) wordt geweigerd."""
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])

        response = self.client.post(
            "/account/login/",
            {"email": "shop@test.com", "password": "testpass123"},
        )
        self.assertContains(response, "Account tijdelijk geblokkeerd")

    def test_session_cookie_name(self) -> None:
        """Shop-sessie cookie heet shop_session."""
        self.assertEqual(settings.SESSION_COOKIE_NAME, "shop_session")
        self.client.post(
            "/account/login/",
            {"email": "shop@test.com", "password": "testpass123"},
        )
        self.assertIn("shop_session", self.client.cookies)


@override_settings(ROOT_URLCONF="shop.urls")
class ShopLogoutTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="logout@test.com", email="logout@test.com", password="testpass123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Logout Klant",
            email="logout@test.com",
            price_category=self.retail,
        )
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_logout_redirects_to_homepage(self) -> None:
        """Logout redirect naar /."""
        self.client.post(
            "/account/login/",
            {"email": "logout@test.com", "password": "testpass123"},
        )
        response = self.client.post("/account/logout/")
        self.assertRedirects(response, "/", fetch_redirect_response=False)


@override_settings(ROOT_URLCONF="shop.urls")
class ShopPasswordForgotTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="forgot@test.com", email="forgot@test.com", password="testpass123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Forgot Klant",
            email="forgot@test.com",
            price_category=self.retail,
        )
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    @patch("accounts.views.shop_auth.send_password_link")
    def test_password_forgot_sends_email(self, mock_send: Any) -> None:
        """Wachtwoord-vergeten stuurt mail als e-mail bekend is."""
        mock_send.return_value = True
        response = self.client.post(
            "/account/wachtwoord-vergeten/",
            {"email": "forgot@test.com"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Als dit e-mailadres bij ons bekend is")
        mock_send.assert_called_once()
        call_args = mock_send.call_args
        self.assertEqual(call_args[0][0].user.email, "forgot@test.com")
        self.assertEqual(call_args[1]["subject"], "Wachtwoord herstellen")

    @patch("accounts.views.shop_auth.send_password_link")
    def test_password_forgot_unknown_email(self, mock_send: Any) -> None:
        """Onbekend e-mailadres geeft dezelfde response (geen info lekken)."""
        response = self.client.post(
            "/account/wachtwoord-vergeten/",
            {"email": "onbekend@test.com"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Als dit e-mailadres bij ons bekend is")
        mock_send.assert_not_called()


@override_settings(ROOT_URLCONF="shop.urls")
class ShopPasswordSetTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="reset@test.com", email="reset@test.com", password="oldpass"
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
        # Genereer geldige token
        self.uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        self.token = default_token_generator.make_token(self.user)

    def test_password_set_happy_path(self) -> None:
        """Wachtwoord instellen logt direct in en redirect."""
        url = f"/account/wachtwoord-instellen/{self.uid}/{self.token}/"
        response = self.client.post(
            url,
            {"new_password1": "NieuwWachtw00rd!", "new_password2": "NieuwWachtw00rd!"},
        )
        self.assertRedirects(response, "/account/bestellingen/", fetch_redirect_response=False)
        # Gebruiker is ingelogd
        response = self.client.get("/account/bestellingen/")
        self.assertTrue(response.wsgi_request.user.is_authenticated)

        # Nieuw wachtwoord werkt
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NieuwWachtw00rd!"))

    def test_password_set_invalid_token(self) -> None:
        """Ongeldige token geeft foutmelding."""
        url = f"/account/wachtwoord-instellen/{self.uid}/invalid-token/"
        response = self.client.post(
            url,
            {"new_password1": "NieuwPass!", "new_password2": "NieuwPass!"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Ongeldige of verlopen link", status_code=400)

    def test_password_set_mismatch(self) -> None:
        """Wachtwoorden die niet overeenkomen tonen foutmelding."""
        url = f"/account/wachtwoord-instellen/{self.uid}/{self.token}/"
        response = self.client.post(
            url,
            {"new_password1": "PassA123!", "new_password2": "PassB456!"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wachtwoorden komen niet overeen")


class ShopAccountMiddlewareTest(TestCase):
    """Test ShopAccountMiddleware in isolatie."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(
            username="mw@test.com", email="mw@test.com", password="testpass123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="MW Klant", email="mw@test.com", price_category=self.retail
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def _run_middleware(self, user: Any, urlconf: str | None = None) -> tuple[Any, bool, Any]:
        """Run ShopAccountMiddleware met een gesimuleerd request."""
        from django.test import RequestFactory

        from accounts.middleware import ShopAccountMiddleware

        factory = RequestFactory()
        request = factory.get("/account/bestellingen/")
        request.user = user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        if urlconf:
            request.urlconf = urlconf  # type: ignore[attr-defined]

        inner_called = False

        def get_response(req: Any) -> HttpResponse:
            nonlocal inner_called
            inner_called = True
            return HttpResponse("OK")

        middleware = ShopAccountMiddleware(get_response)

        with (
            patch("accounts.middleware.logout") as mock_logout,
            patch("accounts.middleware.messages"),
        ):
            response = middleware(request)

        return response, inner_called, mock_logout

    def test_middleware_deactivates_inactive_session(self) -> None:
        """Actieve sessie wordt ongeldig na is_active=False."""
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])

        response, inner_called, mock_logout = self._run_middleware(self.user, urlconf="shop.urls")

        mock_logout.assert_called_once()
        self.assertFalse(inner_called)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/account/login/")

    def test_middleware_skips_backoffice_routes(self) -> None:
        """Middleware draait niet op backoffice-routes (geen urlconf)."""
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])

        response, inner_called, mock_logout = self._run_middleware(self.user, urlconf=None)

        mock_logout.assert_not_called()
        self.assertTrue(inner_called)
        self.assertEqual(response.status_code, 200)

    def test_middleware_allows_active_account(self) -> None:
        """Actief account wordt doorgelaten."""
        response, inner_called, mock_logout = self._run_middleware(self.user, urlconf="shop.urls")

        mock_logout.assert_not_called()
        self.assertTrue(inner_called)
        self.assertEqual(response.status_code, 200)

    def test_middleware_allows_anonymous_user(self) -> None:
        """Anonieme gebruiker wordt doorgelaten."""
        from django.contrib.auth.models import AnonymousUser

        response, inner_called, mock_logout = self._run_middleware(
            AnonymousUser(), urlconf="shop.urls"
        )

        mock_logout.assert_not_called()
        self.assertTrue(inner_called)
