"""
Tests for core views such as the dashboard.
"""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from branding.models import BrandKit
from branding.services import FONT_PRESET_MAP, get_google_fonts_url
from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order


class DashboardTests(TestCase):
    """Basic tests for the dashboard view."""

    def setUp(self) -> None:
        self.client = Client()
        self.user = User.objects.create_user(
            username="dashuser",
            password="testpass123",
        )
        self.client.login(username="dashuser", password="testpass123")

    def test_security_headers_present_on_admin_login_in_deploy_settings(self) -> None:
        """
        Contract-test: minimale security headers zijn aanwezig in deploy/prod-like context.

        We kiezen /admin/login/ omdat dit een stabiele Django endpoint is (geen project-template).
        We assert alleen op headers (geen brittle HTML).
        """
        with self.settings(
            SECURE_CONTENT_TYPE_NOSNIFF=True,
            SECURE_REFERRER_POLICY="strict-origin-when-cross-origin",
            X_FRAME_OPTIONS="DENY",
            SECURE_CROSS_ORIGIN_OPENER_POLICY="same-origin",
        ):
            response = self.client.get("/admin/login/")

        self.assertEqual(response.status_code, 200)

        # Django zet deze headers op basis van settings.
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(
            response.headers.get("Referrer-Policy"),
            "strict-origin-when-cross-origin",
        )
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")

        # COOP header is afhankelijk van Django-versie; als setting bestaat, moet de header er zijn.
        self.assertEqual(
            response.headers.get("Cross-Origin-Opener-Policy"),
            "same-origin",
        )

    def test_security_headers_contract_no_hsts_on_http_for_healthz_and_dashboard(self) -> None:
        """
        Contract-test (HTTP-only LAN/TS setup):
        - Baseline security headers aanwezig
        - GEEN HSTS op HTTP
        Bewijs op /healthz/ en 1 app-pagina achter login (dashboard).
        """
        with self.settings(
            SECURE_CONTENT_TYPE_NOSNIFF=True,
            SECURE_REFERRER_POLICY="strict-origin-when-cross-origin",
            X_FRAME_OPTIONS="DENY",
            SECURE_CROSS_ORIGIN_OPENER_POLICY="same-origin",
            # HSTS staat in deploy.py aan (voor deploy-check), maar mag op HTTP NIET als header meekomen.
            SECURE_HSTS_SECONDS=3600,
            # Zorg dat deze test niet door redirects “per ongeluk” naar https gaat.
            SECURE_SSL_REDIRECT=False,
        ):
            resp_health = self.client.get(reverse("core:healthz"))
            self.assertEqual(resp_health.status_code, 200)
            self.assertEqual(resp_health.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(
                resp_health.headers.get("Referrer-Policy"),
                "strict-origin-when-cross-origin",
            )
            self.assertEqual(resp_health.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(
                resp_health.headers.get("Cross-Origin-Opener-Policy"),
                "same-origin",
            )
            self.assertIsNone(resp_health.headers.get("Strict-Transport-Security"))

            # Root redirects to /orders/dashboard/, check headers on redirect response
            resp_dash = self.client.get("/")
            self.assertEqual(resp_dash.status_code, 302)
            self.assertEqual(resp_dash.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(
                resp_dash.headers.get("Referrer-Policy"),
                "strict-origin-when-cross-origin",
            )
            self.assertEqual(resp_dash.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(
                resp_dash.headers.get("Cross-Origin-Opener-Policy"),
                "same-origin",
            )
            self.assertIsNone(resp_dash.headers.get("Strict-Transport-Security"))


class SmokeContractTests(TestCase):
    def _mk_user(self, *, is_staff: bool) -> User:
        UserModel = get_user_model()
        user = UserModel.objects.create_user(
            username="staff" if is_staff else "user",
            email="staff@example.com" if is_staff else "user@example.com",
            password="pass12345",
            is_staff=is_staff,
        )
        if is_staff:
            tenant = Tenant.objects.get(pk=1)
            TenantStaff.objects.create(user=user, tenant=tenant, role=TenantStaff.ROLE_OWNER)
        return user

    def _mk_order(self) -> Order:
        today = timezone.localdate()
        now = timezone.now()

        tenant = Tenant.objects.get(pk=1)
        customer = Customer.objects.create(
            tenant=tenant,
            name="Test Customer",
            email="customer@example.com",
            phone="0612345678",
        )

        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            pickup_date=today,
            status="processing",
            payment_method="unknown",
            order_date=now,
            total=0,
            notes="",
            billing_company="",
            billing_name="Test Customer",
            billing_email="customer@example.com",
            billing_phone="0612345678",
            billing_address_1="",
            billing_address_2="",
            billing_postcode="",
            billing_city="",
            billing_country="NL",
            shipping_company="",
            shipping_name="Test Customer",
            shipping_address_1="",
            shipping_address_2="",
            shipping_postcode="",
            shipping_city="",
            shipping_country="NL",
        )

    def test_healthz_returns_json(self) -> None:
        url = reverse("core:healthz")
        resp = self.client.get(url)

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp["Content-Type"].startswith("application/json"))
        data = resp.json()
        self.assertIn("status", data)
        self.assertIn("release_id", data)
        self.assertIn("db_ok", data)

    def test_healthz_returns_503_when_db_down(self) -> None:
        """DB-uitval = HTTP 503 (anders ziet de deploy-healthcheck/uptime-monitor het niet)."""
        url = reverse("core:healthz")
        with patch("core.views.connections") as mock_conn:
            mock_conn.__getitem__.return_value.cursor.side_effect = Exception("db down")
            resp = self.client.get(url)

        self.assertEqual(resp.status_code, 503)
        data = resp.json()
        self.assertFalse(data["db_ok"])
        self.assertEqual(data["status"], "degraded")

    def test_staff_can_view_order_list(self) -> None:
        staff = self._mk_user(is_staff=True)
        self.client.force_login(staff)

        url = reverse("orders:list")
        resp = self.client.get(url)

        self.assertEqual(resp.status_code, 200)

    def test_staff_can_view_packing_slip_preview(self) -> None:
        staff = self._mk_user(is_staff=True)
        self.client.force_login(staff)

        order = self._mk_order()
        url = reverse("orders:packing_slip", kwargs={"order_id": order.id})
        resp = self.client.get(url)

        self.assertEqual(resp.status_code, 200)

    def test_non_staff_cannot_view_packing_slip_preview(self) -> None:
        user = self._mk_user(is_staff=False)
        self.client.force_login(user)

        order = self._mk_order()
        url = reverse("orders:packing_slip", kwargs={"order_id": order.id})
        resp = self.client.get(url)

        self.assertIn(resp.status_code, {302, 403})


class DiagnosticsAccessTests(TestCase):
    def setUp(self) -> None:
        UserModel = get_user_model()
        self.superuser = UserModel.objects.create_superuser(
            username="superuser", email="superuser@example.com", password="pw"
        )
        self.staff_user = UserModel.objects.create_user(
            username="staff", email="staff@example.com", password="pw", is_staff=True
        )

    def test_superuser_can_view_diagnostics(self) -> None:
        self.client.force_login(self.superuser)
        resp = self.client.get(reverse("core:diagnostics"))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        for key in ["db_ok", "release_id", "last_backup"]:
            self.assertIn(key, data)

    def test_staff_user_cannot_view_diagnostics(self) -> None:
        self.client.force_login(self.staff_user)
        resp = self.client.get(reverse("core:diagnostics"))
        self.assertEqual(resp.status_code, 404)


class LogoutTests(TestCase):
    """Tests for logout functionality (Django 5.0+ requires POST)."""

    def setUp(self) -> None:
        UserModel = get_user_model()
        self.user = UserModel.objects.create_user(
            username="logoutuser",
            email="logout@example.com",
            password="testpass123",
        )

    def test_logout_post_redirects_to_admin(self) -> None:
        """POST to admin:logout should redirect to /admin/ (shows login form)."""
        self.client.force_login(self.user)
        response = self.client.post("/admin/logout/")
        self.assertRedirects(response, "/admin/", fetch_redirect_response=False)


class SettingsUitstralingTests(TestCase):
    """Tests for the uitstraling (appearance) settings tab."""

    def setUp(self) -> None:
        UserModel = get_user_model()
        self.tenant = Tenant.objects.get(pk=1)
        self.staff_user = UserModel.objects.create_user(
            username="settingsuser",
            email="settings@example.com",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=self.staff_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        self.client.force_login(self.staff_user)

    def test_post_uitstraling_derives_all_k5_palette_fields(self) -> None:
        """
        POST to uitstraling tab with color_accent should derive all 16 K5 fields.
        """
        url = reverse("core:settings_tab", kwargs={"tab": "uitstraling"})
        test_color = "#4a7c9b"

        response = self.client.post(
            url,
            {
                "color_accent": test_color,
                "font_preset": "modern",
            },
        )

        self.assertEqual(response.status_code, 302)

        brandkit = BrandKit.load(Tenant.load())

        # K5 color fields persisted to DB (A-M)
        persisted_fields = [
            "color_accent",
            "color_accent_light",
            "color_background",
            "color_background_light",
            "color_background_dark",
            "color_text_accent",
            "color_text",
            "color_text_light",
            "color_border",
            "color_border_light",
            "color_success",
            "color_warning",
            "color_danger",
        ]

        for field in persisted_fields:
            value = getattr(brandkit, field)
            self.assertIsNotNone(value, f"{field} should not be None")
            self.assertTrue(
                value.startswith("#"),
                f"{field} should be a hex color, got: {value}",
            )

        # N, O, P (button colors) should be None in DB so that
        # get_color_tokens() contrast-aware derivation wins
        self.assertIsNone(brandkit.color_button)
        self.assertIsNone(brandkit.color_text_button)
        self.assertIsNone(brandkit.color_button_hover)

        # Verify accent was set correctly
        self.assertEqual(brandkit.color_accent, test_color)

    def test_post_uitstraling_font_preset_sets_google_fonts_url(self) -> None:
        """
        POST to uitstraling tab with font_preset should result in correct Google Fonts URL.

        Verifies that after saving font_preset, get_google_fonts_url() returns
        the URL from FONT_PRESET_MAP with the correct fonts loaded.
        """
        url = reverse("core:settings_tab", kwargs={"tab": "uitstraling"})

        # Test each font preset
        test_cases = [
            ("artisan", ["Caveat", "Libre+Baskerville", "Inter"]),
            ("classic", ["Fraunces", "Source+Serif+4", "Inter"]),
            ("modern", ["DM+Sans", "Inter"]),
            ("playful", ["Baloo+2", "Quicksand", "Inter"]),
        ]

        for preset_name, expected_fonts in test_cases:
            with self.subTest(preset=preset_name):
                response = self.client.post(
                    url,
                    {
                        "color_accent": "#c9a961",
                        "font_preset": preset_name,
                    },
                )

                self.assertEqual(response.status_code, 302)

                # Verify brandkit.font_preset was saved
                brandkit = BrandKit.load(Tenant.load())
                self.assertEqual(brandkit.font_preset, preset_name)

                # Verify Google Fonts URL matches expected preset URL
                google_url = get_google_fonts_url(Tenant.load())
                self.assertEqual(
                    google_url,
                    FONT_PRESET_MAP[preset_name]["google_url"],
                    f"Google Fonts URL should match {preset_name} preset URL",
                )

                # Verify the URL contains expected fonts
                for font in expected_fonts:
                    self.assertIn(
                        font,
                        google_url,
                        f"Google Fonts URL for {preset_name} should contain {font}",
                    )


class SettingsFacturatieTests(TestCase):
    """Tests for the facturatie (invoicing) settings tab."""

    def setUp(self) -> None:
        UserModel = get_user_model()
        self.tenant = Tenant.objects.get(pk=1)
        self.staff_user = UserModel.objects.create_user(
            username="factuser",
            email="fact@example.com",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=self.staff_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        self.client.force_login(self.staff_user)

    def test_settings_facturatie_tab_get(self) -> None:
        resp = self.client.get("/settings/facturatie/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Factuurnummering")
        self.assertContains(resp, "Betalingstermijn")

    def test_settings_facturatie_tab_post(self) -> None:
        resp = self.client.post(
            "/settings/facturatie/",
            {
                "invoice_prefix": "TST",
                "invoice_payment_terms_days": "30",
            },
        )
        self.assertEqual(resp.status_code, 302)
        tenant = Tenant.load()
        self.assertEqual(tenant.invoice_prefix, "TST")
        brandkit = BrandKit.load(Tenant.load())
        self.assertEqual(brandkit.invoice_payment_terms_days, 30)
