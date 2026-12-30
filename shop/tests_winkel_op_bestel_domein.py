"""Winkelpagina's in de webshop zelf (ADR-0016, docs/features/winkelpaginas.md "Op het bestel-domein").

Wat hier vastligt: met ``winkel_op_hoofddomein`` uit staat alles op het bestel-domein (geen 301,
geen proxy-herschrijving, canonical, feed, sitemap, IndexNow en robots daar); de schakelaar van
de ene bakkerij raakt de andere niet; aan blijft het proxy-gedrag (tests_services_winkel_toegang).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.test import TestCase, override_settings

from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from shop.services.indexnow import adres_van
from shop.services.winkel_toegang import canonieke_basis_voor_tenant, publiek_domein

BESTEL = "bestellen.korenschoof.test"
TOKEN = "geheim-token-123"


@override_settings(ALLOWED_HOSTS=["*"], WINKEL_PROXY_TOKEN=TOKEN)
class WinkelOpBestelDomeinTests(TestCase):
    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="De Korenschoof",
            slug="korenschoof",
            domain="korenschoof.test",
            domain_verified=True,
            hosting_mode="module",
            winkelpaginas_aan=True,
            winkel_op_hoofddomein=False,
        )
        laag = VatCategory.objects.create(
            tenant=self.tenant, name="Laag", slug="laag", rate=Decimal("0.09")
        )
        retail = PriceCategory.objects.create(
            tenant=self.tenant, slug="retail", name="Retail", is_default=True, display_incl_vat=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Lennox", is_active=True, vat_category=laag
        )
        ProductPrice.objects.create(
            product=self.product, category=retail, price=Decimal("3.440367")
        )
        self.url = f"/winkel/{self.product.slug}/"

    def _get(self, url: str, host: str = BESTEL, **headers: Any) -> Any:
        return self.client.get(url, HTTP_HOST=host, **headers)

    def test_pagina_op_het_bestel_domein_zonder_301(self) -> None:
        resp = self._get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'<link rel="canonical" href="https://{BESTEL}{self.url}">')

    def test_oude_proxyroute_stuurt_door_naar_het_bestel_domein(self) -> None:
        """Website nog op de proxy terwijl de schakelaar al uit staat: geen kale pagina, geen lus."""
        resp = self._get(self.url + "?gewicht=5kg", HTTP_X_WEBSITE_PROXY=TOKEN)
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp["Location"], f"https://{BESTEL}{self.url}?gewicht=5kg")
        self.assertEqual(resp["Cache-Control"], "public, max-age=3600")
        # Daarna, rechtstreeks op het bestel-domein: de pagina zelf.
        self.assertEqual(self._get(self.url).status_code, 200)

    def test_301_naar_het_hoofddomein_blijft_niet_eeuwig_in_de_browser(self) -> None:
        """Schakelaar aan (terugweg): de 301 heeft een begrensde cache, anders blijft een lus hangen."""
        self.tenant.winkel_op_hoofddomein = True
        self.tenant.save()
        resp = self._get(self.url)
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp["Cache-Control"], "public, max-age=3600")

    def test_basis_voor_feed_en_indexnow(self) -> None:
        self.assertEqual(publiek_domein(self.tenant), "")
        self.assertEqual(canonieke_basis_voor_tenant(self.tenant), f"https://{BESTEL}")
        self.assertEqual(adres_van(self.product), f"https://{BESTEL}{self.url}")

    def test_sitemap_en_feed_op_het_bestel_domein(self) -> None:
        sitemap = self._get("/winkel/sitemap.xml")
        self.assertEqual(sitemap.status_code, 200)
        self.assertContains(sitemap, f"https://{BESTEL}{self.url}")
        self.assertNotContains(sitemap, "https://korenschoof.test/")
        feed = self._get("/winkel/feed.xml")
        self.assertEqual(feed.status_code, 200)
        self.assertNotContains(feed, "https://korenschoof.test/winkel/")

    def test_robots_noemt_de_winkelsitemap(self) -> None:
        robots = self._get("/robots.txt").content.decode()
        self.assertIn(f"Sitemap: https://{BESTEL}/winkel/sitemap.xml", robots)

    def test_robots_zonder_winkelsitemap_als_de_pagina_s_op_het_hoofddomein_staan(self) -> None:
        self.tenant.winkel_op_hoofddomein = True
        self.tenant.save()
        self.assertNotIn("/winkel/sitemap.xml", self._get("/robots.txt").content.decode())

    def test_schakelaar_van_een_andere_bakkerij_raakt_deze_niet(self) -> None:
        Tenant.objects.create(
            name="Ander",
            slug="ander",
            domain="ander.test",
            domain_verified=True,
            hosting_mode="module",
            winkelpaginas_aan=True,
            winkel_op_hoofddomein=False,
        )
        self.tenant.winkel_op_hoofddomein = True
        self.tenant.save()
        resp = self._get(self.url)
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp["Location"], f"https://korenschoof.test{self.url}")

    def test_bloemkiezer_bij_de_producten_niet_bij_datum_of_locatie_kiezen(self) -> None:
        """Het knopje staat waar je producten ziet, niet op de keuzepagina voor dag en locatie."""
        self.assertContains(self._get(self.url), "data-bk-knop")
        start = self._get("/bestellen/start/")
        self.assertEqual(start.status_code, 200)
        self.assertNotContains(start, "data-bk-knop")
