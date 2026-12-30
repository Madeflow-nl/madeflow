"""Taalafhankelijke HTML kan niet als privé-inhoud in een gedeelde cache belanden."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.middleware.cache import FetchFromCacheMiddleware, UpdateCacheMiddleware
from django.test import Client, RequestFactory, override_settings
from django.utils import translation
from django.utils.cache import has_vary_header

from accounts.models import CustomerAccount
from core.middleware_language import GuestLanguageMiddleware, ProfileLanguageMiddleware
from core.models import Tenant
from core.test_base import TwoTenantTestCase


class LanguageCacheTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.winkelpaginas_aan = True
        self.tenant.save(update_fields=["language_pack", "winkelpaginas_aan"])

    def cache_handler(
        self, view: Callable[[HttpRequest], HttpResponse], *, profile: bool = False
    ) -> Callable[[HttpRequest], HttpResponse]:
        fetch = cast(Callable[[HttpRequest], HttpResponse], FetchFromCacheMiddleware(view))
        inner = ProfileLanguageMiddleware(fetch) if profile else fetch
        return cast(
            Callable[[HttpRequest], HttpResponse],
            UpdateCacheMiddleware(GuestLanguageMiddleware(inner)),
        )

    def request(self, tenant: Tenant, cookie: str = "", browser: str = "") -> HttpRequest:
        request = RequestFactory().get(
            "/probe/",
            HTTP_HOST=tenant.domain,
            HTTP_ACCEPT_LANGUAGE=browser,
            HTTP_COOKIE=f"{settings.LANGUAGE_COOKIE_NAME}={cookie}",
        )
        request.tenant = tenant  # type: ignore[attr-defined]
        request.urlconf = "shop.urls"  # type: ignore[attr-defined]
        request.user = AnonymousUser()
        return request

    def guest_response(self, response: HttpResponse) -> HttpResponse:
        return GuestLanguageMiddleware(lambda request: response)(self.request(self.tenant))

    def test_vary_is_merged_and_star_is_preserved(self) -> None:
        for existing in ("Accept-Encoding", "Cookie", "*"):
            response = HttpResponse(headers={"Vary": existing})
            result = self.guest_response(response)
            if existing == "*":
                self.assertEqual(result["Vary"], "*")
            else:
                for header in ("Cookie", "Accept-Language", existing):
                    self.assertTrue(has_vary_header(result, header))
                self.assertEqual(result["Vary"].lower().count("cookie"), 1)

    def test_django_shared_cache_separates_cookie_browser_and_tenant(self) -> None:
        calls = []

        def view(request: HttpRequest) -> HttpResponse:
            body = f"{request.get_host()}:{translation.get_language()}"
            calls.append(body)
            return HttpResponse(body, headers={"Cache-Control": "public, max-age=300"})

        # De echte cachemiddleware ontvangt de definitieve taalheaders.
        handler = self.cache_handler(view)
        cases = (
            (self.tenant, "fr", "nl", "fr"),
            (self.tenant, "de", "nl", "de"),
            (self.tenant, "", "en", "en"),
            (self.tenant, "", "fr", "fr"),
            (self.other_tenant, "fr", "fr", "nl"),
        )
        for _ in range(2):
            for tenant, cookie, browser, expected in cases:
                response = handler(self.request(tenant, cookie, browser))
                self.assertEqual(response.content.decode(), f"{tenant.domain}:{expected}")
                self.assertEqual(response["Content-Language"], expected)
        self.assertEqual(len(calls), 5)

    def test_profile_response_is_never_shared_even_if_view_logs_out(self) -> None:
        CustomerAccount.objects.create(tenant=self.tenant, user=self.user, customer=self.customer)
        self.customer.language_preference = "fr"
        self.customer.save(update_fields=["language_preference"])
        calls = []

        def view(request: HttpRequest) -> HttpResponse:
            calls.append(translation.get_language())
            request.user = AnonymousUser()
            return HttpResponse("persoonlijk", headers={"Cache-Control": "public, max-age=300"})

        handler = self.cache_handler(view, profile=True)
        for _ in range(2):
            request = self.request(self.tenant)
            request.user = self.user
            response = handler(request)
            self.assertEqual(response["Content-Language"], "fr")
            self.assertIn("private", response["Cache-Control"])
            self.assertIn("no-store", response["Cache-Control"])
            self.assertNotIn("public", response["Cache-Control"])
        self.assertEqual(calls, ["fr", "fr"])

    def test_non_html_cache_policy_and_document_language_are_preserved(self) -> None:
        for response in (
            JsonResponse({"amount": "9.00"}, headers={"Cache-Control": "no-store"}),
            HttpResponse(
                b"pdf", content_type="application/pdf", headers={"Content-Language": "fr"}
            ),
        ):
            old_vary = response.get("Vary")
            old_cache = response.get("Cache-Control")
            result = self.guest_response(response)
            self.assertEqual(result.get("Vary"), old_vary)
            self.assertEqual(result.get("Cache-Control"), old_cache)
        self.assertEqual(response["Content-Language"], "fr")

    def test_real_fragment_is_no_store_for_guest_and_profile(self) -> None:
        CustomerAccount.objects.create(tenant=self.tenant, user=self.user, customer=self.customer)
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        self.client.force_login(self.user)
        for client, expected in ((Client(), "fr"), (self.client, "de")):
            response = client.get(
                "/bloemkiezer/venster/", HTTP_HOST=self.TENANT_DOMAIN, HTTP_ACCEPT_LANGUAGE="fr"
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Language"], expected)
            self.assertIn("no-store", response["Cache-Control"])
            self.assertTrue(has_vary_header(response, "Cookie"))
            self.assertTrue(has_vary_header(response, "Accept-Language"))

    @override_settings(WINKEL_PROXY_TOKEN="language-test-token")
    def test_real_proxy_response_retains_final_language_headers(self) -> None:
        self.tenant.hosting_mode = "module"
        self.tenant.save(update_fields=["hosting_mode"])
        response = Client().get(
            "/winkel/bloemkiezer/",
            HTTP_HOST=f"bestellen.{self.TENANT_DOMAIN}",
            HTTP_ACCEPT_LANGUAGE="fr",
            HTTP_X_WEBSITE_PROXY="language-test-token",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Language"], "fr")
        self.assertTrue(has_vary_header(response, "Cookie"))
        self.assertTrue(has_vary_header(response, "Accept-Language"))
        self.assertIn(f"https://bestellen.{self.TENANT_DOMAIN}", response.content.decode())
