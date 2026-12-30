"""De website op het hoofddomein van een bestelmodule-winkel (shop/urls_website.py).

Wat hier vastligt: de website toont de homepage, verhaalpagina's en juridische pagina's, en de
catalogus voor de zoeksuggesties. Al het andere gaat met pad en query naar bestellen.{domein},
nooit naar een host uit de request. Foutpagina's hebben de webshopstijl, en robots en sitemap
noemen alleen de website.
"""

from __future__ import annotations

from django.http import HttpResponse
from django.test import override_settings

from core.middleware import TenantRoutingMiddleware
from core.test_base import TwoTenantTestCase
from pages.models import Page, PageSection


@override_settings(ALLOWED_HOSTS=["*"])
class WebsiteOpHoofddomeinUrlsTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.hosting_mode = "module"
        self.tenant.website_op_hoofddomein = True
        self.tenant.website_theme_enabled = True
        self.tenant.save()
        TenantRoutingMiddleware.invalidate_cache()
        self.home = Page.objects.create(
            tenant=self.tenant, title="Welkom", slug="welkom", is_landing=True
        )
        PageSection.objects.create(
            tenant=self.tenant,
            page=self.home,
            section_type=PageSection.TYPE_TEKST,
            body="<p>Hallo</p>",
        )
        Page.objects.create(tenant=self.tenant, title="Ons verhaal", slug="ons-verhaal")
        self.website = self.tenant.domain
        self.winkel = f"https://bestellen.{self.tenant.domain}"

    def _get(self, pad: str) -> HttpResponse:
        return self.client.get(pad, HTTP_HOST=self.website)  # type: ignore[return-value]

    def test_homepage_en_verhaalpagina_staan_op_de_website(self) -> None:
        self.assertEqual(self._get("/").status_code, 200)
        self.assertEqual(self._get("/ons-verhaal/").status_code, 200)
        self.assertEqual(self._get("/privacy/").status_code, 200)

    def test_winkelpaden_gaan_met_pad_en_query_naar_bestellen(self) -> None:
        response = self._get("/assortiment/?browse=1&categorie=meel")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"], f"{self.winkel}/assortiment/?browse=1&categorie=meel"
        )

    def test_mandje_en_inloggen_gaan_naar_bestellen(self) -> None:
        for pad in ("/winkelwagen/", "/account/login/", "/bestellen/", "/product/12/"):
            with self.subTest(pad=pad):
                self.assertEqual(self._get(pad)["Location"], f"{self.winkel}{pad}")

    def test_onbekende_pagina_gaat_ook_naar_bestellen(self) -> None:
        self.assertEqual(self._get("/bestaat-niet/")["Location"], f"{self.winkel}/bestaat-niet/")

    def test_doel_komt_nooit_uit_de_request(self) -> None:
        for pad in ("//evil.example/x", "/%2F%2Fevil.example/"):
            with self.subTest(pad=pad):
                self.assertTrue(self._get(pad)["Location"].startswith(f"{self.winkel}/"))

    def test_schrijvende_api_niet_op_de_website(self) -> None:
        response = self.client.post("/api/orders/", {}, HTTP_HOST=self.website)

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(self.winkel))

    def test_catalogus_voor_de_zoeksuggesties_werkt_op_de_website(self) -> None:
        self.assertEqual(self._get("/api/products/").status_code, 200)
        self.assertEqual(self._get("/api/categories/").status_code, 200)

    def test_links_in_de_templates_blijven_werken(self) -> None:
        html = self._get("/").content.decode()

        self.assertIn('href="/winkelwagen/"', html)

    def test_robots_en_sitemap_noemen_alleen_de_website(self) -> None:
        robots = self._get("/robots.txt").content.decode()
        sitemap = self._get("/sitemap.xml").content.decode()

        self.assertIn(f"Sitemap: https://{self.website}/sitemap.xml", robots)
        self.assertIn(f"https://{self.website}/ons-verhaal/", sitemap)
        self.assertNotIn("/assortiment/", sitemap)
        self.assertNotIn("bestellen.", sitemap)

    def test_website_is_indexeerbaar(self) -> None:
        from shop.seo import is_indexable_shop_host

        self.assertTrue(is_indexable_shop_host(self.tenant, self.website))
        self.assertNotIn('content="noindex', self._get("/").content.decode())

    def test_zonder_vinkje_kent_madeflow_het_hoofddomein_niet(self) -> None:
        self.tenant.website_op_hoofddomein = False
        self.tenant.save(update_fields=["website_op_hoofddomein"])
        TenantRoutingMiddleware.invalidate_cache()

        self.assertEqual(self._get("/").status_code, 404)


@override_settings(ALLOWED_HOSTS=["*"])
class BestellenNaarWebsiteTests(TwoTenantTestCase):
    """Op bestellen staat geen tweede homepage; / en het logo gaan naar de website."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.hosting_mode = "module"
        self.tenant.website_op_hoofddomein = True
        self.tenant.save()
        TenantRoutingMiddleware.invalidate_cache()
        Page.objects.create(tenant=self.tenant, title="Welkom", slug="welkom", is_landing=True)
        self.bestellen = f"bestellen.{self.tenant.domain}"

    def test_voordeur_van_bestellen_gaat_naar_de_website(self) -> None:
        response = self.client.get("/", HTTP_HOST=self.bestellen)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], f"https://{self.tenant.domain}/")

    def test_zonder_vinkje_blijft_bestellen_zoals_het_was(self) -> None:
        self.tenant.website_op_hoofddomein = False
        self.tenant.save(update_fields=["website_op_hoofddomein"])
        TenantRoutingMiddleware.invalidate_cache()

        response = self.client.get("/", HTTP_HOST=self.bestellen)

        self.assertEqual(response.status_code, 200)

    def test_onbevestigd_domein_geen_doorsturing(self) -> None:
        self.tenant.domain_verified = False
        self.tenant.save(update_fields=["domain_verified"])

        from core.hostnames import website_domein

        self.assertEqual(website_domein(self.tenant), "")

    def test_winkel_op_bestellen_werkt_gewoon(self) -> None:
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST=self.bestellen)

        self.assertEqual(response.status_code, 200)
