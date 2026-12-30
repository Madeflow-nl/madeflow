"""Winkelpagina's via de website van de bakkerij (docs/features/winkelpaginas.md, "Proxy").

Wat hier vastligt: zonder geldige proxy-header op het bestel-domein een 301 naar het
hoofddomein; met de header 200; zonder ingesteld geheim altijd 301 (fail-closed); het doel
komt uit de tenant; de canonical staat op het hoofddomein; oude /product/<id>/ gaat met een
301 naar /winkel/<slug>/.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from core.middleware import CSPMiddleware
from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from shop.services.winkel_toegang import (
    bestel_basis,
    canonieke_basis,
    canonieke_basis_voor_tenant,
    doorsturen_naar_publiek,
    klaar_voor_proxy,
    maak_absoluut,
    proxy_csp,
    publiek_domein,
    via_proxy,
)

BESTEL = "bestellen.korenschoof.test"
TOKEN = "geheim-token-123"


@override_settings(ALLOWED_HOSTS=["*"], WINKEL_PROXY_TOKEN=TOKEN)
class WinkelToegangTests(TestCase):
    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="De Korenschoof",
            slug="korenschoof",
            domain="korenschoof.test",
            domain_verified=True,
            hosting_mode="module",
            winkelpaginas_aan=True,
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
        self.variant = Product.objects.create(
            tenant=self.tenant,
            name="Lennox 5 kg",
            parent=self.product,
            variant_name="5 kg",
            is_active=True,
        )
        self.url = f"/winkel/{self.product.slug}/"

    def _get(self, url: str, **headers: Any) -> Any:
        return self.client.get(url, HTTP_HOST=BESTEL, **headers)

    def test_zonder_header_301_naar_hoofddomein(self) -> None:
        resp = self._get(self.url + "?gewicht=5kg")
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(resp["Location"], f"https://korenschoof.test{self.url}?gewicht=5kg")

    def test_met_header_200_en_canonical_op_hoofddomein(self) -> None:
        resp = self._get(self.url, HTTP_X_WEBSITE_PROXY=TOKEN)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(
            resp, f'<link rel="canonical" href="https://korenschoof.test{self.url}">'
        )

    def test_foute_header_301(self) -> None:
        for waarde in ("fout", TOKEN.upper(), TOKEN + "x"):
            self.assertEqual(self._get(self.url, HTTP_X_WEBSITE_PROXY=waarde).status_code, 301)

    @override_settings(WINKEL_PROXY_TOKEN="")
    def test_zonder_geheim_altijd_301(self) -> None:
        self.assertEqual(self._get(self.url, HTTP_X_WEBSITE_PROXY="").status_code, 301)
        self.assertEqual(self._get("/winkel/", HTTP_X_WEBSITE_PROXY="iets").status_code, 301)

    def test_doel_komt_uit_de_tenant(self) -> None:
        resp: Any = self.client.get(
            self.url, HTTP_HOST=BESTEL, HTTP_X_FORWARDED_HOST="evil.example"
        )
        self.assertTrue(resp["Location"].startswith("https://korenschoof.test/"))
        resp = self._get("//evil.example/winkel/")
        self.assertTrue(resp["Location"].startswith("https://korenschoof.test/"))

    def test_overzicht_volgt_dezelfde_regel(self) -> None:
        self.assertEqual(self._get("/winkel/").status_code, 301)
        self.assertEqual(self._get("/winkel/", HTTP_X_WEBSITE_PROXY=TOKEN).status_code, 200)

    def test_oud_productadres_301_naar_winkelpagina(self) -> None:
        for pk in (self.product.pk, self.variant.pk):
            resp = self._get(f"/product/{pk}/")
            self.assertEqual(resp.status_code, 301)
            self.assertEqual(resp["Location"], f"https://korenschoof.test{self.url}")

    def test_oud_productadres_van_zakelijk_product_blijft_ongewijzigd(self) -> None:
        groot = PriceCategory.objects.create(tenant=self.tenant, slug="wholesale", name="Groot")
        ProductPrice.objects.create(product=self.product, category=groot, price=Decimal("3"))
        ProductPrice.objects.filter(product=self.product, category__is_default=True).update(
            is_available=False
        )
        resp = self._get(f"/product/{self.product.pk}/")
        self.assertEqual(resp.status_code, 302)

    def test_oud_productadres_ongewijzigd_zonder_vinkje(self) -> None:
        self.tenant.winkelpaginas_aan = False
        self.tenant.save()
        resp = self._get(f"/product/{self.product.pk}/")
        self.assertEqual(resp.status_code, 302)

    def test_basis_zonder_request(self) -> None:
        self.assertEqual(canonieke_basis_voor_tenant(self.tenant), "https://korenschoof.test")
        self.tenant.hosting_mode = "full"
        self.assertEqual(
            canonieke_basis_voor_tenant(self.tenant), f"https://{self.tenant.get_shop_domain()}"
        )
        self.tenant.domain_verified = False
        self.assertEqual(canonieke_basis_voor_tenant(self.tenant), "")

    def test_helpers(self) -> None:
        self.assertEqual(publiek_domein(self.tenant), "korenschoof.test")
        rf = RequestFactory()
        verzoek = rf.get(self.url, HTTP_HOST=BESTEL, HTTP_X_WEBSITE_PROXY=TOKEN)
        self.assertTrue(via_proxy(verzoek))
        self.assertIsNone(doorsturen_naar_publiek(verzoek, self.tenant))
        self.assertEqual(canonieke_basis(verzoek, self.tenant), "https://korenschoof.test")
        op_hoofddomein = rf.get(self.url, HTTP_HOST="korenschoof.test")
        self.assertIsNone(doorsturen_naar_publiek(op_hoofddomein, self.tenant))
        self.tenant.hosting_mode = "full"
        self.assertEqual(publiek_domein(self.tenant), "")
        self.assertIsNone(doorsturen_naar_publiek(rf.get(self.url, HTTP_HOST=BESTEL), self.tenant))

    def test_via_proxy_assets_en_bestellen_absoluut_winkellinks_relatief(self) -> None:
        html = self._get(self.url, HTTP_X_WEBSITE_PROXY=TOKEN).content.decode()
        basis = f"https://{BESTEL}"
        self.assertIn(f'href="{basis}/static/css/webshop/winkel.css', html)
        self.assertIn(f'href="{basis}/account/login/"', html)
        self.assertIn('href="/winkel/"', html)
        self.assertNotIn('src="/static/', html)
        self.assertNotIn('href="/static/', html)

    @override_settings(CSP_HEADER="default-src 'self'; report-uri /csp-report/")
    def test_via_proxy_csp_laat_bestel_domein_toe(self) -> None:
        antwoord = self._get(self.url, HTTP_X_WEBSITE_PROXY=TOKEN)
        self.assertEqual(
            antwoord["Content-Security-Policy"],
            f"default-src 'self' https://{BESTEL}; report-uri https://{BESTEL}/csp-report/",
        )

    def test_klaar_voor_proxy_laat_gewone_request_ongemoeid(self) -> None:
        rf = RequestFactory()
        antwoord = HttpResponse('<a href="/static/x.css">x</a>')
        verzoek = rf.get(self.url, HTTP_HOST="korenschoof.test")
        self.assertEqual(
            klaar_voor_proxy(verzoek, self.tenant, antwoord).content,
            b'<a href="/static/x.css">x</a>',
        )
        self.assertNotIn("Content-Security-Policy", antwoord)
        self.assertEqual(bestel_basis(self.tenant), f"https://{BESTEL}")


class ProxyHerschrijvenTests(SimpleTestCase):
    def test_maak_absoluut(self) -> None:
        b = "https://bestellen.x.test"
        html = (
            '<a href="/">t</a> <a href="/winkel/lennox/">l</a> <a href="/winkelwagen/">w</a>'
            ' <img src="/media/a.jpg"> <a href="//cdn.test/x">c</a> <a href="#k">k</a>'
            ' <a href="?pagina=2">p</a> <form action="/logout/"> <a data-href="/x">d</a>'
        )
        self.assertEqual(
            maak_absoluut(html, b),
            '<a href="/">t</a> <a href="/winkel/lennox/">l</a>'
            f' <a href="{b}/winkelwagen/">w</a> <img src="{b}/media/a.jpg">'
            ' <a href="//cdn.test/x">c</a> <a href="#k">k</a> <a href="?pagina=2">p</a>'
            f' <form action="{b}/logout/"> <a data-href="/x">d</a>',
        )

    def test_proxy_csp(self) -> None:
        self.assertEqual(
            proxy_csp("img-src 'self' data:; form-action 'self'", "https://b.test"),
            "img-src 'self' https://b.test data:; form-action 'self' https://b.test",
        )

    @override_settings(CSP_HEADER="default-src 'self'")
    def test_middleware_laat_csp_van_de_view_staan(self) -> None:
        eigen = HttpResponse()
        eigen["Content-Security-Policy"] = "default-src 'none'"
        mw = CSPMiddleware(lambda _r: eigen)
        self.assertEqual(
            mw(RequestFactory().get("/"))["Content-Security-Policy"], "default-src 'none'"
        )
        gewoon = CSPMiddleware(lambda _r: HttpResponse())(RequestFactory().get("/"))
        self.assertEqual(gewoon["Content-Security-Policy"], "default-src 'self'")
