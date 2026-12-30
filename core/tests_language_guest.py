"""Vroege taalkeuze kent nog geen gebruiker en mag niets naar de volgende request lekken."""

from __future__ import annotations

from unittest.mock import patch

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.test import Client, RequestFactory
from django.utils import translation

from core.middleware_language import GuestLanguageMiddleware
from core.models import Tenant
from core.test_base import TwoTenantTestCase


class GuestLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "de"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        self.factory = RequestFactory()

    def request(self, tenant: Tenant | None, *, cookie: str = "", browser: str = "") -> HttpRequest:
        request = self.factory.get("/", HTTP_ACCEPT_LANGUAGE=browser)
        request.tenant = tenant  # type: ignore[attr-defined]
        request.COOKIES[settings.LANGUAGE_COOKIE_NAME] = cookie
        return request

    def view(self, request: HttpRequest) -> HttpResponse:
        self.assertFalse(hasattr(request, "user"))
        self.assertEqual(request.LANGUAGE_CODE, translation.get_language())
        return HttpResponse(translation.get_language())

    def test_cookie_browser_and_tenant_precedence_without_queries(self) -> None:
        cases = (
            ("fr", "en", "fr"),
            ("", "fr-BE,en;q=0.8", "fr"),
            ("es", "en-GB;q=0.9,de;q=0.5", "en"),
            ("", "fr;q=0,en;q=0.8", "en"),
            ("", "es", "de"),
            ("../fr", "invalid;q=oops", "de"),
            ("", "*", "de"),
        )
        middleware = GuestLanguageMiddleware(self.view)
        for cookie, browser, expected in cases:
            with self.subTest(cookie=cookie, browser=browser), self.assertNumQueries(0):
                response = middleware(self.request(self.tenant, cookie=cookie, browser=browser))
                self.assertEqual(response.content.decode(), expected)
                self.assertEqual(response["Content-Language"], expected)
                self.assertFalse(response.cookies)

    def test_foreign_cookie_or_header_cannot_release_another_tenant(self) -> None:
        middleware = GuestLanguageMiddleware(self.view)
        for tenant, expected in ((self.tenant, "fr"), (self.other_tenant, "nl"), (None, "nl")):
            with translation.override("en"), self.assertNumQueries(0):
                response = middleware(self.request(tenant, cookie="fr", browser="fr-BE"))
                self.assertEqual(response["Content-Language"], expected)
                self.assertEqual(translation.get_language(), "en")

    def test_large_browser_header_is_bounded_and_falls_back(self) -> None:
        response = GuestLanguageMiddleware(self.view)(
            self.request(self.tenant, browser="f" * 10000)
        )
        self.assertEqual(response["Content-Language"], "de")

    def test_exception_restores_outer_language(self) -> None:
        def broken(request: HttpRequest) -> HttpResponse:
            self.assertEqual(translation.get_language(), "fr")
            raise RuntimeError("proef")

        with translation.override("en"):
            with self.assertRaisesMessage(RuntimeError, "proef"):
                GuestLanguageMiddleware(broken)(self.request(self.tenant, cookie="fr"))
            self.assertEqual(translation.get_language(), "en")

    def test_error_response_and_explicit_document_header_keep_their_language(self) -> None:
        def error(request: HttpRequest) -> HttpResponse:
            return HttpResponse(translation.get_language(), status=403)

        response = GuestLanguageMiddleware(error)(self.request(self.tenant, cookie="fr"))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response["Content-Language"], "fr")
        document = HttpResponse("document", headers={"Content-Language": "fr"})
        response = GuestLanguageMiddleware(lambda request: document)(
            self.request(self.other_tenant)
        )
        self.assertEqual(response["Content-Language"], "fr")

    def test_final_request_language_survives_nested_context_cleanup(self) -> None:
        def profile(request: HttpRequest) -> HttpResponse:
            with translation.override("fr"):
                request.LANGUAGE_CODE = "fr"
                return HttpResponse(translation.get_language())

        with translation.override("en"):
            response = GuestLanguageMiddleware(profile)(self.request(self.tenant, cookie="de"))
            self.assertEqual(response.content, b"fr")
            self.assertEqual(response["Content-Language"], "fr")
            self.assertEqual(translation.get_language(), "en")

    def test_closed_shop_early_503_and_redirect_have_language_before_auth(self) -> None:
        client = Client()
        for tenant in (self.tenant, self.other_tenant):
            tenant.winkel_dicht = True
            tenant.hosting_mode = "full"
            tenant.save(update_fields=["winkel_dicht", "hosting_mode"])

        def page(request: HttpRequest) -> str:
            self.assertFalse(hasattr(request, "user"))
            return str(translation.get_language())

        with patch("shop.middleware_winkel_dicht.binnenkort_pagina", side_effect=page):
            for host, expected in ((self.TENANT_DOMAIN, "fr"), (self.OTHER_DOMAIN, "nl")):
                response = client.get("/assortiment/", HTTP_HOST=host, HTTP_ACCEPT_LANGUAGE="fr-BE")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.content.decode(), expected)
                self.assertEqual(response["Content-Language"], expected)
        self.tenant.hosting_mode = "module"
        self.tenant.save(update_fields=["hosting_mode"])
        response = client.get(
            "/assortiment/", HTTP_HOST=f"{self.tenant.slug}.madeflow.nl", HTTP_ACCEPT_LANGUAGE="en"
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], f"https://{self.TENANT_DOMAIN}/")
        self.assertEqual(response["Content-Language"], "en")

    def test_middleware_order_keeps_tenant_session_and_auth_gates_in_place(self) -> None:
        names = settings.MIDDLEWARE
        position = names.index("core.middleware_language.GuestLanguageMiddleware")
        self.assertLess(
            names.index("django.contrib.sessions.middleware.SessionMiddleware"), position
        )
        self.assertLess(names.index("core.middleware.TenantRoutingMiddleware"), position)
        self.assertLess(position, names.index("shop.middleware_winkel_dicht.WinkelDichtMiddleware"))
        self.assertLess(
            position, names.index("django.contrib.auth.middleware.AuthenticationMiddleware")
        )
