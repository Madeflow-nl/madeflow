"""Tests for the support menu: click log, question form/service/endpoint, template tag."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch
from urllib.parse import unquote

from django.contrib.auth.models import AnonymousUser, User
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import SupportClick, Tenant, TenantStaff
from core.templatetags.support_tags import whatsapp_support
from core.test_base import MadeFlowTestCase

SUPPORT_EMAIL = "support@example.com"
_SUPPORT = {"PLATFORM_SUPPORT_EMAIL": SUPPORT_EMAIL, "PLATFORM_SUPPORT_PHONE": "+31612345678"}


class LogSupportClickTests(TestCase):
    """Tests for the POST /api/support-click/ endpoint."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.name = "Testbakkerij"
        self.tenant.save(update_fields=["name"])
        self.user = User.objects.create_user(username="testuser", password="testpass123")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass123")
        self.url = "/api/support-click/"

    def test_log_support_click_creates_record(self) -> None:
        response = self.client.post(self.url, {"page_path": "/production/"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SupportClick.objects.count(), 1)
        click = SupportClick.objects.first()
        assert click is not None
        self.assertEqual(click.tenant, self.tenant)
        self.assertEqual(click.user, self.user)
        self.assertEqual(click.page_path, "/production/")

    def test_log_support_click_requires_login(self) -> None:
        self.client.logout()
        response = self.client.post(self.url, {"page_path": "/production/"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SupportClick.objects.count(), 0)

    def test_log_support_click_truncates_long_path(self) -> None:
        long_path = "x" * 600
        self.client.post(self.url, {"page_path": long_path})
        click = SupportClick.objects.first()
        assert click is not None
        self.assertEqual(len(click.page_path), 500)

    def test_log_support_click_deduplication_within_60s(self) -> None:
        self.client.post(self.url, {"page_path": "/production/"})
        self.client.post(self.url, {"page_path": "/production/"})
        self.assertEqual(SupportClick.objects.count(), 1)

    def test_log_support_click_deduplication_after_60s(self) -> None:
        self.client.post(self.url, {"page_path": "/production/"})
        future = timezone.now() + timedelta(seconds=61)
        with patch("core.views_settings.timezone.now", return_value=future):
            self.client.post(self.url, {"page_path": "/production/"})
        self.assertEqual(SupportClick.objects.count(), 2)

    def test_log_support_click_different_paths_no_dedup(self) -> None:
        self.client.post(self.url, {"page_path": "/production/"})
        self.client.post(self.url, {"page_path": "/orders/"})
        self.assertEqual(SupportClick.objects.count(), 2)


@override_settings(**_SUPPORT)
class SubmitSupportQuestionEndpointTests(TestCase):
    """Tests for the POST /api/support-question/ endpoint."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(
            username="testuser", password="testpass123", email="test@bakkerij.nl"
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass123")
        self.url = "/api/support-question/"

    def test_valid_question_sends_mail(self) -> None:
        response = self.client.post(
            self.url, {"message": "Hoe zet ik een product uit?", "page_path": "/products/"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(len(mail.outbox), 2)

    def test_empty_message_returns_400(self) -> None:
        response = self.client.post(self.url, {"message": "   "})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_requires_login(self) -> None:
        self.client.logout()
        response = self.client.post(self.url, {"message": "vraag"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 0)


@override_settings(**_SUPPORT)
class WhatsAppSupportTagTests(TestCase):
    """Tests for the whatsapp_support template tag."""

    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.create(name="Testbakkerij", slug="test")
        self.user = User.objects.create_user(
            username="bakker",
            password="testpass123",
            first_name="Jan",
            email="jan@bakkerij.nl",
        )

    def _make_context(
        self,
        user: User | AnonymousUser | None = None,
        tenant: Tenant | None = None,
        path: str = "/dashboard/",
    ) -> dict[str, object]:
        request = self.factory.get(path)
        if user is not None:
            request.user = user
        if tenant is not None:
            request.tenant = tenant  # type: ignore[attr-defined]
        return {"request": request, "csrf_token": "test-token"}

    def test_whatsapp_support_tag_returns_correct_context(self) -> None:
        ctx = self._make_context(user=self.user, tenant=self.tenant)
        result = whatsapp_support(ctx)
        self.assertTrue(result["render"])
        url = str(result["whatsapp_url"])
        self.assertIn("wa.me/31612345678?", url)
        self.assertIn("Jan", unquote(url))
        self.assertIn("Testbakkerij", unquote(url))
        self.assertIn("/dashboard/", unquote(url))

    def test_email_url_in_context(self) -> None:
        ctx = self._make_context(user=self.user, tenant=self.tenant)
        result = whatsapp_support(ctx)
        self.assertTrue(result["render"])
        url = str(result["email_url"])
        self.assertTrue(url.startswith(f"mailto:{SUPPORT_EMAIL}?"))
        decoded = unquote(url)
        self.assertIn("Vraag over MadeFlow - Testbakkerij", decoded)
        self.assertIn("Jan", decoded)
        self.assertIn("/dashboard/", decoded)
        self.assertEqual(result["support_email"], SUPPORT_EMAIL)

    def test_email_url_special_chars_in_tenant_name(self) -> None:
        tenant = Tenant.objects.create(name="Bakkerij D'Hondt & Zn.", slug="dhondt")
        ctx = self._make_context(user=self.user, tenant=tenant)
        result = whatsapp_support(ctx)
        url = str(result["email_url"])
        # & en ' moeten ge-encodeerd zijn, anders breekt de mailto-querystring
        self.assertNotIn("&Zn", url.replace("&body=", "").replace("&subject=", ""))
        self.assertIn("D%27Hondt", url)

    @override_settings(PLATFORM_SUPPORT_PHONE="")
    def test_zonder_telefoon_geen_whatsapp(self) -> None:
        result = whatsapp_support(self._make_context(user=self.user, tenant=self.tenant))
        self.assertTrue(result["render"])
        self.assertEqual(result["whatsapp_url"], "")
        self.assertTrue(str(result["email_url"]).startswith("mailto:"))

    @override_settings(PLATFORM_SUPPORT_EMAIL="")
    def test_zonder_supportadres_geen_mailkanaal(self) -> None:
        result = whatsapp_support(self._make_context(user=self.user, tenant=self.tenant))
        self.assertTrue(result["render"])
        self.assertEqual(result["email_url"], "")
        self.assertIn("wa.me/", str(result["whatsapp_url"]))

    @override_settings(PLATFORM_SUPPORT_EMAIL="", PLATFORM_SUPPORT_PHONE="")
    def test_zonder_platformcontact_geen_supportmenu(self) -> None:
        result = whatsapp_support(self._make_context(user=self.user, tenant=self.tenant))
        self.assertFalse(result["render"])

    def test_whatsapp_support_tag_no_tenant(self) -> None:
        ctx = self._make_context(user=self.user)
        result = whatsapp_support(ctx)
        self.assertFalse(result["render"])

    def test_whatsapp_support_tag_anonymous_user(self) -> None:
        ctx = self._make_context(user=AnonymousUser(), tenant=self.tenant)
        result = whatsapp_support(ctx)
        self.assertFalse(result["render"])

    def test_whatsapp_support_tag_fallback_to_email(self) -> None:
        user = User.objects.create_user(
            username="nofirst", password="testpass123", first_name="", email="test@bakkerij.nl"
        )
        ctx = self._make_context(user=user, tenant=self.tenant)
        result = whatsapp_support(ctx)
        self.assertTrue(result["render"])
        self.assertIn("test%40bakkerij.nl", str(result["whatsapp_url"]))

    def test_whatsapp_support_tag_fallback_to_username(self) -> None:
        user = User.objects.create_user(
            username="bakker123", password="testpass123", first_name="", email=""
        )
        ctx = self._make_context(user=user, tenant=self.tenant)
        result = whatsapp_support(ctx)
        self.assertTrue(result["render"])
        self.assertIn("bakker123", unquote(str(result["whatsapp_url"])))

    def test_whatsapp_support_tag_special_chars_in_tenant_name(self) -> None:
        tenant = Tenant.objects.create(name="Bakkerij D'Hondt & Zn.", slug="dhondt")
        ctx = self._make_context(user=self.user, tenant=tenant)
        result = whatsapp_support(ctx)
        self.assertTrue(result["render"])
        url = str(result["whatsapp_url"])
        self.assertTrue(url.startswith("https://wa.me/"))


class DomeinHintSupportadresTests(MadeFlowTestCase):
    """De domeinhint op het tabblad Bedrijf linkt alleen naar een ingesteld supportadres."""

    def _pagina(self) -> str:
        resp = self.client.get(reverse("core:settings_tab", kwargs={"tab": "bedrijf"}))
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    @override_settings(PLATFORM_SUPPORT_EMAIL=SUPPORT_EMAIL)
    def test_met_supportadres_contactlink(self) -> None:
        # De domeinhint staat in het blok "Platform instellingen", dat alleen MadeFlow
        # zelf ziet (PLAN_BACKOFFICE_OPRUIMEN COMMIT_4).
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.assertIn(f'href="mailto:{SUPPORT_EMAIL}">neem contact op', self._pagina())

    @override_settings(PLATFORM_SUPPORT_EMAIL=SUPPORT_EMAIL)
    def test_eigenaar_ziet_het_platformblok_niet(self) -> None:
        html = self._pagina()
        self.assertNotIn("Platform instellingen", html)
        self.assertNotIn("Voor wijzigingen aan het domein", html)

    @override_settings(PLATFORM_SUPPORT_EMAIL="")
    def test_zonder_supportadres_geen_contactlink(self) -> None:
        html = self._pagina()
        self.assertNotIn("Voor wijzigingen aan het domein", html)
        self.assertNotIn('madeflow.nl">neem contact op', html)
