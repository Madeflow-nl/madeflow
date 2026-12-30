"""Winkel nog dicht: webshop verwijst door, allowlist blijft open, andere tenants merken niets."""

from __future__ import annotations

from django.test import Client

from core.middleware import TenantRoutingMiddleware
from core.test_base import TwoTenantTestCase

HOST = "bestellen.winkelhoekje.example"
DOEL = "https://winkelhoekje.example/"


class WinkelDichtTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.slug = "winkelhoekje"
        self.tenant.domain = "winkelhoekje.example"
        self.tenant.hosting_mode = "module"
        self.tenant.domain_verified = True
        self.tenant.winkel_dicht = True
        self.tenant.save()
        TenantRoutingMiddleware.invalidate_cache()
        self.bezoeker = Client()

    def test_webshop_routes_verwijzen_door(self) -> None:
        for pad in ["/", "/assortiment/", "/winkelwagen/", "/account/login/", "/api/cart/"]:
            with self.subTest(pad=pad):
                resp = self.bezoeker.get(pad, HTTP_HOST=HOST)
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp["Location"], DOEL)

    def test_post_wordt_ook_doorverwezen(self) -> None:
        resp = self.bezoeker.post("/bestellen/", {"x": "1"}, HTTP_HOST=HOST)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], DOEL)

    def test_staging_spiegel_ook_dicht(self) -> None:
        resp = self.bezoeker.get("/assortiment/", HTTP_HOST="winkelhoekje.madeflow.nl")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], DOEL)

    def test_allowlist_blijft_open(self) -> None:
        for pad in [
            "/account/mail/afmelden/nieuwsbrief/onzin/",
            "/api/payments/webhook/",
            "/csp-report/",
            "/static/onbekend.css",
            "/media/onbekend.png",
            "/robots.txt",
        ]:
            with self.subTest(pad=pad):
                resp = self.bezoeker.get(pad, HTTP_HOST=HOST)
                self.assertNotEqual(resp.get("Location"), DOEL)

    def test_lijkt_op_allowlist_maar_is_het_niet(self) -> None:
        for pad in ["/brandingx/", "/staticx/", "/robots.txtx"]:
            with self.subTest(pad=pad):
                resp = self.bezoeker.get(pad, HTTP_HOST=HOST)
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp["Location"], DOEL)

    def test_robots_en_noindex_bij_dicht(self) -> None:
        resp = self.bezoeker.get("/robots.txt", HTTP_HOST=HOST)
        self.assertEqual(resp.content.decode(), "User-agent: *\nDisallow: /\n")

    def test_redirectdoel_komt_niet_uit_de_request(self) -> None:
        resp = self.bezoeker.get(
            "/?next=https://evil.example/", HTTP_HOST=HOST, HTTP_X_FORWARDED_HOST="evil.example"
        )
        self.assertEqual(resp["Location"], DOEL)

    def test_open_winkel_ongewijzigd(self) -> None:
        self.tenant.winkel_dicht = False
        self.tenant.save()
        resp = self.bezoeker.get("/robots.txt", HTTP_HOST=HOST)
        self.assertIn("Allow: /", resp.content.decode())
        resp = self.bezoeker.get("/assortiment/", HTTP_HOST=HOST)
        self.assertNotEqual(resp.get("Location"), DOEL)

    def test_andere_tenant_ongemoeid(self) -> None:
        resp = self.bezoeker.get("/assortiment/", HTTP_HOST=f"{self.other_tenant.slug}.madeflow.nl")
        self.assertFalse(resp.get("Location", "").startswith("https://winkelhoekje.example"))

    def test_backoffice_ongemoeid(self) -> None:
        resp = self.bezoeker.get("/login/", HTTP_HOST="backoffice.winkelhoekje.example")
        self.assertEqual(resp.status_code, 200)

    def test_zonder_domein_geen_doorverwijzing_maar_503(self) -> None:
        self.tenant.domain = ""
        self.tenant.domain_verified = False
        self.tenant.save()
        TenantRoutingMiddleware.invalidate_cache()
        resp = self.bezoeker.get("/assortiment/", HTTP_HOST="winkelhoekje.madeflow.nl")
        self.assertEqual(resp.status_code, 503)
        self.assertContains(resp, "gaat binnenkort open", status_code=503)
        self.assertContains(resp, 'content="noindex, nofollow"', status_code=503)


class WinkelDichtKoudeBlikTests(TwoTenantTestCase):
    """Vondsten koude blik 9 okt: lus bij full, webhooks, backoffice-omweg, 404, log-redactie."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.slug = "winkelhoekje"
        self.tenant.domain = "winkelhoekje.example"
        self.tenant.hosting_mode = "module"
        self.tenant.domain_verified = True
        self.tenant.winkel_dicht = True
        self.tenant.save()
        TenantRoutingMiddleware.invalidate_cache()
        self.bezoeker = Client()

    def test_full_hosting_geeft_geen_lus_maar_503(self) -> None:
        self.tenant.hosting_mode = "full"
        self.tenant.save()
        TenantRoutingMiddleware.invalidate_cache()
        resp = self.bezoeker.get("/assortiment/", HTTP_HOST="winkelhoekje.example")
        self.assertEqual(resp.status_code, 503)

    def test_alle_betaalwebhooks_en_factuurbetaling_open(self) -> None:
        for pad in [
            "/api/payments/webhook/",
            "/api/payments/invoice-webhook/",
            "/api/payments/order-webhook/",
            "/api/payments/btcpay-webhook/",
            "/betaal/f/onzin/",
        ]:
            with self.subTest(pad=pad):
                resp = self.bezoeker.post(pad, {}, HTTP_HOST=HOST)
                self.assertNotEqual(resp.get("Location"), DOEL)

    def test_bestelling_via_backoffice_host_geweigerd(self) -> None:
        from orders.services.webshop_checkout import (
            CheckoutValidationError,
            place_webshop_order,
        )

        with self.assertRaises(CheckoutValidationError) as ctx:
            place_webshop_order(
                tenant=self.tenant,
                data={"lines": []},
                account=None,
                idempotency_key=None,
                session_key=None,
                build_absolute_uri=lambda pad: pad,
            )
        self.assertEqual(ctx.exception.args[0], "Deze winkel is nog niet open.")

    def test_404_toont_geen_producten(self) -> None:
        from products.models import Product

        Product.objects.create(tenant=self.tenant, name="Geheim meel", is_active=True)
        resp = self.bezoeker.get("/branding/bestaat-niet/", HTTP_HOST=HOST)
        self.assertEqual(resp.status_code, 404)
        self.assertNotContains(resp, "Geheim meel", status_code=404)

    def test_token_voorbeeldlink_weggepoetst(self) -> None:
        from core.sentry_filter import scrub_token_text

        self.assertNotIn("GEHEIM", scrub_token_text("/winkel-voorbeeld/GEHEIMtoken:1x:abc/"))
