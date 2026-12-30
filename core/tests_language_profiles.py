"""Profieltaal volgt gevalideerde identiteit, zonder toegangsrechten te verlenen."""

from __future__ import annotations

from typing import cast
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory
from django.utils import timezone, translation
from django.views import View

from accounts.models import CustomerAccount
from core.language_profiles import get_request_staff, superuser_language_key
from core.middleware_language import GuestLanguageMiddleware, ProfileLanguageMiddleware
from core.mixins import BackofficeLoginRequiredMixin, has_minimum_role, role_required
from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, TwoTenantTestCase


class GuardedView(BackofficeLoginRequiredMixin, View):
    def get(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse(translation.get_language())


class ProfileLanguageTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "en"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        self.staff.language_preference = "de"
        self.staff.last_active_at = timezone.now()
        self.staff.save(update_fields=["language_preference", "last_active_at"])
        self.account = CustomerAccount.objects.create(
            tenant=self.tenant, user=self.user, customer=self.customer
        )
        self.customer.language_preference = "fr"
        self.customer.save(update_fields=["language_preference"])

    def request(self, urlconf: str = "bakery_backoffice.urls") -> HttpRequest:
        request = RequestFactory().get("/", HTTP_ACCEPT_LANGUAGE="nl")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.urlconf = urlconf  # type: ignore[attr-defined]
        request.LANGUAGE_CODE = "nl"
        request.user = self.user
        request.session = self.client.session
        return request

    def response(self, request: HttpRequest, status: int = 200) -> HttpResponse:
        def view(request: HttpRequest) -> HttpResponse:
            self.assertEqual(request.LANGUAGE_CODE, translation.get_language())
            return HttpResponse(translation.get_language(), status=status)

        return GuestLanguageMiddleware(ProfileLanguageMiddleware(view))(request)

    def test_same_person_has_customer_or_staff_language_in_one_query(self) -> None:
        for urlconf, expected in (
            ("shop.urls", "fr"),
            ("shop.urls_website", "fr"),
            ("bakery_backoffice.urls", "de"),
            ("kassa.urls", "de"),
        ):
            for status in (200, 302, 403):
                request = self.request(urlconf)
                with self.subTest(urlconf=urlconf, status=status), self.assertNumQueries(1):
                    with translation.override("en"):
                        response = self.response(request, status)
                        self.assertEqual(translation.get_language(), "en")
                    self.assertEqual(response.content.decode(), expected)
                    self.assertEqual(response["Content-Language"], expected)

    def test_empty_preference_follows_tenant_not_guest_cookie(self) -> None:
        self.staff.language_preference = ""
        self.staff.save(update_fields=["language_preference"])
        self.customer.language_preference = ""
        self.customer.save(update_fields=["language_preference"])
        for urlconf in ("shop.urls", "bakery_backoffice.urls"):
            request = self.request(urlconf)
            request.COOKIES[settings.LANGUAGE_COOKIE_NAME] = "fr"
            self.assertEqual(self.response(request).content, b"en")

    def test_guards_reuse_positive_and_negative_staff_lookup(self) -> None:
        request = self.request()
        with self.assertNumQueries(1):
            response = ProfileLanguageMiddleware(
                lambda request: cast(HttpResponse, GuardedView.as_view()(request))
            )(request)
            self.assertEqual(response.content, b"de")
            self.assertTrue(has_minimum_role(request, "owner"))
        request = self.request()
        request.user = self.other_user
        guarded = role_required("owner")(lambda request: HttpResponse())
        with self.assertNumQueries(1):
            for _ in range(2):
                with self.assertRaises(PermissionDenied):
                    ProfileLanguageMiddleware(guarded)(request)
                self.assertFalse(has_minimum_role(request, "owner"))

    def test_staff_cache_cannot_cross_actor_tenant_or_application(self) -> None:
        request = self.request()
        with self.assertNumQueries(1):
            self.assertEqual(get_request_staff(request), self.staff)
            self.assertEqual(get_request_staff(request), self.staff)
        request.user = self.other_user
        with self.assertNumQueries(1):
            self.assertIsNone(get_request_staff(request))
        request.tenant = self.other_tenant  # type: ignore[attr-defined]
        with self.assertNumQueries(1):
            self.assertEqual(get_request_staff(request), self.other_staff)
        request.urlconf = "kassa.urls"  # type: ignore[attr-defined]
        with self.assertNumQueries(1):
            self.assertEqual(get_request_staff(request), self.other_staff)

    def test_other_tenant_release_and_membership_are_respected(self) -> None:
        TenantStaff.objects.create(
            user=self.user, tenant=self.other_tenant, language_preference="fr"
        )
        request = self.request()
        request.tenant = self.other_tenant  # type: ignore[attr-defined]
        self.assertEqual(self.response(request).content, b"nl")
        self.other_tenant.language_pack = "nl_en_de_fr"
        request = self.request()
        request.tenant = self.other_tenant  # type: ignore[attr-defined]
        self.assertEqual(self.response(request).content, b"fr")

    def test_invalid_customer_binding_does_not_load_customer_language(self) -> None:
        self.account.customer = self.other_customer
        self.account.save(update_fields=["customer"])
        self.assertEqual(self.response(self.request("shop.urls")).content, b"nl")

    def test_anonymous_and_unknown_application_do_not_query_profiles(self) -> None:
        request = self.request()
        request.user = AnonymousUser()
        with self.assertNumQueries(0):
            self.assertEqual(self.response(request).content, b"nl")
        request = self.request("core.urls_landing")
        with self.assertNumQueries(0):
            self.assertEqual(self.response(request).content, b"nl")

    def test_superuser_fallback_is_host_actor_and_tenant_bound(self) -> None:
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.staff.delete()
        request = self.request()
        request.session[superuser_language_key(request)] = "fr"
        self.assertEqual(self.response(request).content, b"fr")
        request.META["HTTP_HOST"] = "another.example"
        self.assertEqual(self.response(request).content, b"en")
        request.META["HTTP_HOST"] = "testserver"
        request.user = self.other_user
        self.assertNotIn(superuser_language_key(request), request.session)
        request.user = self.user
        request.tenant = self.other_tenant  # type: ignore[attr-defined]
        self.assertNotIn(superuser_language_key(request), request.session)

    def test_revoked_session_is_anonymous_before_profile_lookup(self) -> None:
        self.client.force_login(self.user)
        for active in (False, True):
            self.staff.is_active = active
            self.staff.save(update_fields=["is_active"])
        with patch("core.language_profiles.get_request_staff") as lookup:
            response = self.client.get(
                "/api/order-schedules/", HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}"
            )
            self.assertEqual(response.status_code, 403)
            lookup.assert_not_called()
            self.assertEqual(response["Content-Language"], "en")

    def test_middleware_is_after_security_before_otp(self) -> None:
        names = settings.MIDDLEWARE
        position = names.index("core.middleware_language.ProfileLanguageMiddleware")
        self.assertLess(
            names.index("accounts.middleware_security.SessionSecurityMiddleware"), position
        )
        self.assertLess(position, names.index("django_otp.middleware.OTPMiddleware"))
