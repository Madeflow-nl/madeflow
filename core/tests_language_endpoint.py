"""De HTTP-ingang bewaart alleen de eigen voorkeur na CSRF en veilige terugkeer."""

from __future__ import annotations

from unittest.mock import patch

from django.conf import settings
from django.middleware.csrf import _get_new_csrf_string
from django.test import Client, override_settings
from django.urls import resolve, reverse

from accounts.models import CustomerAccount
from core.models import ActivityLog
from core.test_base import TwoTenantTestCase


class LanguageEndpointTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.account = CustomerAccount.objects.create(
            tenant=self.tenant, user=self.user, customer=self.customer
        )
        self.client.force_login(self.user)

    def test_all_four_routes_resolve_to_one_endpoint(self) -> None:
        from core.views_language import language_preference

        for urlconf, name in (
            ("shop.urls", "shop-language"),
            ("shop.urls_website", "shop-language"),
            ("bakery_backoffice.urls", "core:language"),
            ("kassa.urls", "language"),
        ):
            with self.subTest(urlconf=urlconf):
                self.assertEqual(resolve("/taal/", urlconf=urlconf).func, language_preference)
                self.assertEqual(reverse(name, urlconf=urlconf), "/taal/")

    def test_guest_cookie_is_secure_host_only_and_next_is_preserved(self) -> None:
        response = Client().post(
            "/taal/",
            {"language": "fr", "next": "/products/?page=2#list"},
            HTTP_HOST=self.TENANT_DOMAIN,
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/products/?page=2#list")
        self.assertEqual(response["Content-Language"], "fr")
        cookie = response.cookies[settings.LANGUAGE_COOKIE_NAME]
        self.assertEqual(cookie.value, "fr")
        self.assertEqual(cookie["domain"], "")
        self.assertEqual(cookie["path"], "/")
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertIn("no-store", response["Cache-Control"])
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.language_preference, "")

    def test_get_does_not_write_or_set_language_cookie(self) -> None:
        response = self.client.get(
            "/taal/?language=fr",
            HTTP_HOST=self.TENANT_DOMAIN,
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.language_preference, "")

    def test_csrf_rejection_does_not_write_and_valid_token_succeeds(self) -> None:
        client = Client(enforce_csrf_checks=True)
        response = client.post("/taal/", {"language": "de"}, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)
        token = _get_new_csrf_string()
        client.cookies[settings.CSRF_COOKIE_NAME] = token
        response = client.post(
            "/taal/",
            {"language": "de", "csrfmiddlewaretoken": token},
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, "de")

    def test_invalid_language_or_external_next_cannot_save_anything(self) -> None:
        for data in (
            {"language": "es"},
            {"language": "fr", "next": "https://evil.example/"},
            {"language": "fr", "next": f"http://{self.TENANT_DOMAIN}/"},
        ):
            response = self.client.post("/taal/", data, HTTP_HOST=self.TENANT_DOMAIN, secure=True)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.language_preference, "")
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())

    def test_customer_and_staff_hosts_write_only_their_own_profile(self) -> None:
        for host, language, customer_language, staff_language in (
            (self.TENANT_DOMAIN, "fr", "fr", ""),
            (f"backoffice.{self.TENANT_DOMAIN}", "de", "fr", "de"),
            (f"kassa.{self.TENANT_DOMAIN}", "en", "fr", "en"),
        ):
            with self.subTest(host=host):
                response = self.client.post(
                    "/taal/",
                    {
                        "language": language,
                        "tenant_id": self.other_tenant.pk,
                        "customer_id": self.other_customer.pk,
                        "staff_id": self.other_staff.pk,
                    },
                    HTTP_HOST=host,
                    secure=True,
                )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], "/")
                self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)
                self.customer.refresh_from_db()
                self.staff.refresh_from_db()
                self.assertEqual(self.customer.language_preference, customer_language)
                self.assertEqual(self.staff.language_preference, staff_language)
        self.other_customer.refresh_from_db()
        self.other_staff.refresh_from_db()
        self.assertEqual(self.other_customer.language_preference, "")
        self.assertEqual(self.other_staff.language_preference, "")

    def test_guest_and_unrelated_user_cannot_write_staff(self) -> None:
        for prefix in ("backoffice", "kassa"):
            for client in (Client(), self.other_client):
                response = client.post(
                    "/taal/",
                    {"language": "fr"},
                    HTTP_HOST=f"{prefix}.{self.TENANT_DOMAIN}",
                    secure=True,
                )
                self.assertEqual(response.status_code, 403)
                self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())

    def test_release_revoked_after_form_validation_is_safe_bad_request(self) -> None:
        with patch(
            "core.views_language.set_language_preference",
            side_effect=ValueError("language_not_released"),
        ):
            response = self.client.post(
                "/taal/",
                {"language": "fr"},
                HTTP_HOST=self.TENANT_DOMAIN,
            )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)

    def test_website_host_saves_without_redirecting_to_order_host(self) -> None:
        self.tenant.hosting_mode = "module"
        self.tenant.website_op_hoofddomein = True
        self.tenant.save(update_fields=["hosting_mode", "website_op_hoofddomein"])
        response = Client().post(
            "/taal/",
            {"language": "fr", "next": "/over-ons/"},
            HTTP_HOST=self.TENANT_DOMAIN,
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/over-ons/")
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, "fr")

    @override_settings(TOTP_ENFORCEMENT_ENABLED=True)
    def test_backoffice_language_post_does_not_bypass_totp(self) -> None:
        self.tenant.totp_active = True
        self.tenant.save(update_fields=["totp_active"])
        response = self.client.post(
            "/taal/",
            {"language": "fr"},
            HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}",
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/2fa/", response["Location"])
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.language_preference, "")
        self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)

    def test_closed_shop_and_revoked_staff_cannot_save(self) -> None:
        self.tenant.winkel_dicht = True
        self.tenant.save(update_fields=["winkel_dicht"])
        response = Client().post("/taal/", {"language": "fr"}, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertNotEqual(response.status_code, 200)
        self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        response = self.client.post(
            "/taal/",
            {"language": "fr"},
            HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}",
        )
        self.assertEqual(response.status_code, 403)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.language_preference, "")
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())

    def test_success_preserves_existing_session_data(self) -> None:
        session = self.client.session
        session["language_test_cart"] = {"product": 3, "quantity": 2}
        session.save()
        before = dict(session)
        response = self.client.post(
            "/taal/",
            {"language": "fr"},
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(response.status_code, 302)
        after = dict(self.client.session)
        for key, value in before.items():
            self.assertEqual(after[key], value)

    def test_form_get_is_private_and_does_not_write_staff_activity(self) -> None:
        for host in (
            self.TENANT_DOMAIN,
            f"backoffice.{self.TENANT_DOMAIN}",
            f"kassa.{self.TENANT_DOMAIN}",
        ):
            response = self.client.get("/taal/?next=/orders/", HTTP_HOST=host)
            self.assertContains(response, 'name="language"')
            self.assertContains(response, 'name="csrfmiddlewaretoken"')
            self.assertContains(response, 'href="/orders/"')
            self.assertIn("no-store", response["Cache-Control"])
        self.staff.refresh_from_db()
        self.assertIsNone(self.staff.last_active_at)
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())

    def test_get_cannot_bypass_staff_access_or_expose_unsafe_return_link(self) -> None:
        for prefix in ("backoffice", "kassa"):
            for client in (Client(), self.other_client):
                response = client.get("/taal/", HTTP_HOST=f"{prefix}.{self.TENANT_DOMAIN}")
                self.assertEqual(response.status_code, 403)
        response = Client().get("/taal/?next=https://evil.example/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 400)
        self.assertNotContains(response, "evil.example", status_code=400)
        self.assertContains(response, 'href="/"', status_code=400)

    def test_form_copy_and_document_language_follow_each_language(self) -> None:
        for language, title, save, back in (
            ("nl", "Taal", "Opslaan", "Terug"),
            ("en", "Language", "Save", "Back"),
            ("de", "Sprache", "Speichern", "Zurück"),
            ("fr", "Langue", "Enregistrer", "Retour"),
        ):
            self.staff.language_preference = language
            self.staff.save(update_fields=["language_preference"])
            for host in (
                self.TENANT_DOMAIN,
                f"backoffice.{self.TENANT_DOMAIN}",
                f"kassa.{self.TENANT_DOMAIN}",
            ):
                client = Client() if host == self.TENANT_DOMAIN else self.client
                response = client.get("/taal/", HTTP_HOST=host, HTTP_ACCEPT_LANGUAGE=language)
                self.assertContains(response, f'<html lang="{language}">')
                for label in (title, save, back):
                    self.assertContains(response, label)

    def test_failed_save_preserves_selection_and_old_language(self) -> None:
        with patch(
            "core.views_language.set_language_preference",
            side_effect=ValueError("language_not_released"),
        ):
            response = Client().post(
                "/taal/",
                {"language": "de", "next": "/products/"},
                HTTP_HOST=self.TENANT_DOMAIN,
                HTTP_ACCEPT_LANGUAGE="fr",
            )
        self.assertContains(
            response, "La langue n’a pas été enregistrée. Veuillez réessayer.", status_code=400
        )
        self.assertContains(
            response,
            '<option value="de" lang="de" selected>Deutsch</option>',
            status_code=400,
            html=True,
        )
        self.assertEqual(response["Content-Language"], "fr")
        self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)

    def test_json_success_confirms_saved_language_and_cookie(self) -> None:
        response = Client().post(
            "/taal/",
            {"language": "fr", "next": "/products/"},
            HTTP_HOST=self.TENANT_DOMAIN,
            HTTP_ACCEPT="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"language": "fr", "next": "/products/"})
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, "fr")
        self.assertEqual(response["Content-Language"], "fr")
        self.assertIn("Accept", response["Vary"])
        self.assertIn("no-store", response["Cache-Control"])
        response = self.client.post(
            "/taal/",
            {"language": "de"},
            HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}",
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.json(), {"language": "de", "next": "/"})
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.language_preference, "de")

    def test_json_input_errors_and_csrf_cannot_save(self) -> None:
        for data in ({"language": "es"}, {"language": "fr", "next": "https://evil.example/"}):
            response = self.client.post(
                "/taal/", data, HTTP_HOST=self.TENANT_DOMAIN, HTTP_ACCEPT="application/json"
            )
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json(), {"error": "invalid_language_preference"})
            self.assertNotIn(settings.LANGUAGE_COOKIE_NAME, response.cookies)
        response = Client(enforce_csrf_checks=True).post(
            "/taal/",
            {"language": "fr"},
            HTTP_HOST=self.TENANT_DOMAIN,
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())
