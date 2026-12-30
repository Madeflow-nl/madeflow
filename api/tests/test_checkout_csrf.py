"""Checkout controleert echte sessie-CSRF voordat accountrechten worden gebruikt."""

from typing import Any
from unittest.mock import patch

from django.middleware.csrf import get_token
from django.test import Client, RequestFactory, override_settings
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request

from api.authentication.verified_session import VerifiedHostSessionAuthentication
from api.tests.test_checkout_rekeningklant import RekeningklantTests
from core.services.host_trust import invalidate_verified_hosts_cache
from orders.models import Order


@override_settings(
    ALLOWED_HOSTS=["*"], STATIC_ALLOWED_HOSTS=["testserver"], CSRF_TRUSTED_ORIGINS=[]
)
class CheckoutCsrfTests(RekeningklantTests):
    def setUp(self) -> None:
        super().setUp()
        invalidate_verified_hosts_cache()
        self.addCleanup(invalidate_verified_hosts_cache)
        self.klant_client = Client(enforce_csrf_checks=True)
        self.klant_client.force_login(self.klant_user)

    def _post(self, data: dict[str, Any]) -> Any:
        # Ook geerfde rekeningregressies gebruiken nu een echte CSRF-cookie/header.
        token = self._token()
        return self.klant_client.post(
            "/api/orders/",
            data,
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
            HTTP_ORIGIN="http://testserver",
        )

    def _token(self) -> str:
        request = RequestFactory().get("/")
        token = get_token(request)
        self.klant_client.cookies["csrftoken"] = request.META["CSRF_COOKIE"]
        return token

    def test_ontbrekend_of_fout_token_weigert_voor_checkout(self) -> None:
        before = Order.objects.count()
        with patch("api.views.webshop_order.place_webshop_order") as service:
            for token in ("", "ongeldig"):
                response = self.klant_client.post(
                    "/api/orders/",
                    self._data(self.customer.email),
                    content_type="application/json",
                    HTTP_X_CSRFTOKEN=token,
                )
                self.assertEqual(response.status_code, 403)
            service.assert_not_called()
        self.assertEqual(Order.objects.count(), before)

    def test_geldig_token_met_vreemde_origin_weigert(self) -> None:
        with patch("api.views.webshop_order.place_webshop_order") as service:
            response = self.klant_client.post(
                "/api/orders/",
                self._data(self.customer.email),
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self._token(),
                HTTP_ORIGIN="https://vreemd.example",
            )
            self.assertEqual(response.status_code, 403)
            service.assert_not_called()

    def test_verkeerd_token_met_geldige_cookie_weigert(self) -> None:
        self._token()
        wrong = get_token(RequestFactory().get("/"))
        response = self.klant_client.post(
            "/api/orders/",
            self._data(self.customer.email),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=wrong,
        )
        self.assertEqual(response.status_code, 403)

    @override_settings(ROOT_URLCONF="shop.urls")
    def test_checkout_get_geeft_dom_token_en_cookie_ook_voor_gast(self) -> None:
        for client in (self.klant_client, Client(enforce_csrf_checks=True)):
            response = client.get("/bestellen/")
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, 'name="csrfmiddlewaretoken"')
            self.assertIn("csrftoken", response.cookies)

    def test_gast_bereikt_publieke_validatie_zonder_csrf(self) -> None:
        response = Client(enforce_csrf_checks=True).post(
            "/api/orders/", {}, content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)

    def test_https_referer_en_onvertrouwde_host(self) -> None:
        auth = VerifiedHostSessionAuthentication()
        for host, headers, allowed in (
            ("testserver", {"HTTP_REFERER": "https://testserver/checkout/"}, True),
            ("testserver", {}, False),
            ("testserver", {"HTTP_REFERER": "https://vreemd.example/"}, False),
            ("onbekend.example", {"HTTP_ORIGIN": "https://onbekend.example"}, False),
        ):
            with self.subTest(host=host, headers=headers):
                raw = RequestFactory().post("/api/orders/", secure=True, HTTP_HOST=host)
                raw.META.update(headers)
                raw.META["HTTP_X_CSRFTOKEN"] = get_token(raw)
                raw.COOKIES["csrftoken"] = raw.META["CSRF_COOKIE"]
                if allowed:
                    auth.enforce_csrf(Request(raw))
                else:
                    with self.assertRaises(PermissionDenied):
                        auth.enforce_csrf(Request(raw))
