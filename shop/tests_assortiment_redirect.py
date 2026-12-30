from __future__ import annotations

from django.test import override_settings

from core.test_base import MadeFlowTestCase

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ALLOWED_HOSTS=["*"])
class AssortimentRedirectTests(MadeFlowTestCase):
    """GET /assortiment/ redirects to order landing unless date/browse param present."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])

    def test_no_params_redirects_to_landing(self) -> None:
        response = self.client.get("/assortiment/", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/bestellen/start/")  # type: ignore[attr-defined]

    def test_date_param_shows_products(self) -> None:
        response = self.client.get("/assortiment/?date=2026-04-01", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(response.status_code, 200)

    def test_browse_param_shows_products(self) -> None:
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(response.status_code, 200)

    def test_date_and_location_shows_products(self) -> None:
        response = self.client.get(
            "/assortiment/?date=2026-04-01&location=1", HTTP_HOST=SHOP_DOMAIN
        )
        self.assertEqual(response.status_code, 200)
