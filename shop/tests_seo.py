"""Tests voor SEO meta tags op webshop pagina's."""

from __future__ import annotations

import json
from decimal import Decimal

from django.test import RequestFactory, TestCase, override_settings

from core.context_processors import seo_indexing
from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import Product
from shop.seo import (
    build_local_business_jsonld,
    build_meta_context,
    build_product_jsonld,
    is_indexable_shop_host,
    organisatie_jsonld,
)
from shop.views.seo import robots_txt


class BuildMetaContextTest(TestCase):
    """Tests voor de build_meta_context helper."""

    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.load()

    def test_title_with_suffix(self) -> None:
        request = self.factory.get("/assortiment/")
        result = build_meta_context(
            request=request,
            tenant=self.tenant,
            title_suffix="Assortiment",
        )
        assert result["meta_title"] == f"Assortiment | {self.tenant.name}"

    def test_lange_titel_laat_de_winkelnaam_weg(self) -> None:
        request = self.factory.get("/")
        vraag = "Er staat een laagje vocht op mijn desem. Is hij dan dood of leeft hij nog?"
        result = build_meta_context(request=request, tenant=self.tenant, title_suffix=vraag)
        assert result["meta_title"] == vraag

    def test_title_without_suffix(self) -> None:
        request = self.factory.get("/")
        result = build_meta_context(request=request, tenant=self.tenant)
        assert result["meta_title"] == self.tenant.name

    def test_description_ingekort_op_een_heel_woord(self) -> None:
        request = self.factory.get("/")
        long_desc = "woord " * 60
        result = build_meta_context(
            request=request,
            tenant=self.tenant,
            description=long_desc,
        )
        assert len(result["meta_description"]) <= 155
        assert result["meta_description"].endswith("woord…")

    def test_description_ingekort_op_een_hele_zin(self) -> None:
        request = self.factory.get("/")
        zin = "Dit is een hele zin van ruim zeventig tekens die netjes op een punt eindigt, zo."
        result = build_meta_context(
            request=request, tenant=self.tenant, description=f"{zin} {'en dan nog meer ' * 10}"
        )
        assert result["meta_description"] == zin

    def test_canonical_uses_tenant_domain(self) -> None:
        delete_all_tenants()
        tenant = Tenant.objects.create(
            name="Test", slug="test", domain="example.nl", domain_verified=True
        )
        request = self.factory.get("/assortiment/")
        result = build_meta_context(request=request, tenant=tenant)
        assert result["meta_canonical_url"] == "https://example.nl/assortiment/"

    def test_canonical_fallback_without_domain(self) -> None:
        request = self.factory.get("/assortiment/")
        result = build_meta_context(request=request, tenant=self.tenant)
        assert result["meta_canonical_url"].endswith("/assortiment/")

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_canonical_unverified_domain_uses_request_host(self) -> None:
        """Domein gezet maar niet geverifieerd (staging/demo): canonical wijst naar
        de host waar het request echt op binnenkomt, niet naar het staging-slug-adres
        (dat kan zonder DNS zitten -> dode canonical + 404 bij Google)."""
        delete_all_tenants()
        tenant = Tenant.objects.create(
            name="Demo", slug="korenschoof", domain="korenschoof.example", domain_verified=False
        )
        request = self.factory.get("/home/", HTTP_HOST="demo.madeflow.nl")
        result = build_meta_context(request=request, tenant=tenant)
        assert result["meta_canonical_url"] == "http://demo.madeflow.nl/home/"

    def test_noindex_flag(self) -> None:
        request = self.factory.get("/bestellen/")
        result = build_meta_context(request=request, tenant=self.tenant, noindex=True)
        assert result["meta_noindex"] is True


@override_settings(ALLOWED_HOSTS=["*"])
class MetaTagsIntegrationTest(TestCase):
    """Tests dat meta tags correct in HTML verschijnen."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            domain_verified=True,  # live shop op eigen domein -> indexeerbaar
        )

    def test_homepage_has_meta_description(self) -> None:
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, '<meta name="description"')

    def test_homepage_has_canonical(self) -> None:
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, '<link rel="canonical"')

    def test_homepage_has_og_title(self) -> None:
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, '<meta property="og:title"')

    def test_homepage_has_og_locale(self) -> None:
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'content="nl_NL"')

    def test_products_has_meta_description(self) -> None:
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, '<meta name="description"')

    def test_checkout_has_noindex(self) -> None:
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, 'content="noindex, nofollow"')

    def test_checkout_has_no_meta_description(self) -> None:
        """noindex pagina's hoeven geen description te hebben."""
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        # meta_description is leeg, dus tag verschijnt niet
        self.assertNotContains(response, '<meta name="description"')

    def test_legal_pages_are_indexable(self) -> None:
        """Juridische pagina's moeten indexeerbaar zijn."""
        for url in ["/privacy/", "/voorwaarden/", "/cookies/"]:
            response = self.client.get(url, HTTP_HOST="koekenhuis.example")
            self.assertNotContains(response, 'content="noindex', msg_prefix=url)


class JsonLdUnitTest(TestCase):
    """Tests voor JSON-LD generatie functies."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

    def test_local_business_valid_json(self) -> None:
        result = build_local_business_jsonld(tenant=self.tenant)
        data = json.loads(result)
        assert data["@type"] == "Bakery"
        assert data["name"] == self.tenant.name

    def test_local_business_with_address(self) -> None:
        self.tenant.company_address = "Bakkerstraat 1"
        self.tenant.company_city = "Amsterdam"
        self.tenant.company_postcode = "1234 AB"
        self.tenant.save()
        result = build_local_business_jsonld(tenant=self.tenant)
        data = json.loads(result)
        assert "address" in data
        assert data["address"]["addressLocality"] == "Amsterdam"

    def test_local_business_without_address(self) -> None:
        result = build_local_business_jsonld(tenant=self.tenant)
        data = json.loads(result)
        assert "address" not in data

    def test_local_business_with_reviews(self) -> None:
        result = build_local_business_jsonld(
            tenant=self.tenant,
            review_score="4.5",
            review_count=42,
        )
        data = json.loads(result)
        assert "aggregateRating" in data
        assert data["aggregateRating"]["ratingValue"] == "4.5"

    def test_local_business_without_reviews(self) -> None:
        result = build_local_business_jsonld(tenant=self.tenant)
        data = json.loads(result)
        assert "aggregateRating" not in data

    def test_local_business_same_as_met_socials_en_wikidata(self) -> None:
        self.tenant.social_instagram = "https://instagram.com/bakker"
        self.tenant.wikidata_url = "https://www.wikidata.org/wiki/Q142105804"
        data = json.loads(build_local_business_jsonld(tenant=self.tenant))
        assert data["sameAs"] == [
            "https://instagram.com/bakker",
            "https://www.wikidata.org/wiki/Q142105804",
        ]
        assert organisatie_jsonld(self.tenant)["sameAs"] == data["sameAs"]

    def test_geen_same_as_zonder_profielen(self) -> None:
        self.tenant.social_instagram = self.tenant.social_facebook = ""
        self.tenant.social_tiktok = self.tenant.wikidata_url = ""
        assert "sameAs" not in json.loads(build_local_business_jsonld(tenant=self.tenant))
        assert organisatie_jsonld(self.tenant) == {
            "@type": "Organization",
            "name": self.tenant.name,
        }

    def test_product_jsonld_valid(self) -> None:
        result = build_product_jsonld(
            product_name="Speculaas",
            product_description="Heerlijke speculaas",
            product_image_url="https://example.com/img.jpg",
            product_price=Decimal("4.50"),
            canonical_url="https://example.com/product/1/",
            tenant_name="Testbakkerij",
        )
        data = json.loads(result)
        assert data["@type"] == "Product"
        assert data["name"] == "Speculaas"
        assert data["offers"]["price"] == "4.50"
        assert data["offers"]["availability"] == "https://schema.org/InStock"

    def test_product_jsonld_out_of_stock(self) -> None:
        result = build_product_jsonld(
            product_name="Oud brood",
            product_description="",
            product_image_url="",
            product_price=Decimal("2.00"),
            canonical_url="https://example.com/product/2/",
            tenant_name="Test",
            in_stock=False,
        )
        data = json.loads(result)
        assert data["offers"]["availability"] == "https://schema.org/OutOfStock"


class JsonLdXssEscapingTest(TestCase):
    """Regressie: tenant-bestuurbare strings mogen niet uit het JSON-LD
    <script>-blok breken (stored XSS). json.dumps escapet </script> niet,
    dus seo.py escapet <, > en & expliciet."""

    _BREAKOUT = 'Brood</script><img src=x onerror="alert(1)">'

    def test_product_name_script_breakout_is_escaped(self) -> None:
        result = build_product_jsonld(
            product_name=self._BREAKOUT,
            product_description="",
            product_image_url="",
            product_price=Decimal("2.50"),
            canonical_url="https://example.com/product/1/",
            tenant_name="Testbakkerij",
        )
        # Geen letterlijke breakout-tekens in de output...
        assert "</script>" not in result
        assert "<img" not in result
        assert "\\u003c/script\\u003e" in result
        # ...maar nog steeds geldige JSON die terug decodeert naar het origineel.
        assert json.loads(result)["name"] == self._BREAKOUT

    def test_product_description_script_breakout_is_escaped(self) -> None:
        result = build_product_jsonld(
            product_name="Brood",
            product_description='</script><svg onload="alert(1)">',
            product_image_url="",
            product_price=Decimal("2.50"),
            canonical_url="https://example.com/product/1/",
            tenant_name="Testbakkerij",
        )
        assert "</script>" not in result
        assert "<svg" not in result
        assert json.loads(result)["description"] == '</script><svg onload="alert(1)">'

    def test_local_business_name_breakout_is_escaped(self) -> None:
        delete_all_tenants()
        tenant = Tenant.objects.create(
            name=self._BREAKOUT,
            slug="xss-bakker",
            domain="xss.nl",
        )
        result = build_local_business_jsonld(tenant=tenant)
        assert "</script>" not in result
        assert "<img" not in result
        assert json.loads(result)["name"] == self._BREAKOUT


@override_settings(ALLOWED_HOSTS=["*"])
class JsonLdIntegrationTest(TestCase):
    """Tests dat JSON-LD correct in HTML verschijnt."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            domain_verified=True,  # live shop op eigen domein -> indexeerbaar
        )

    def test_homepage_has_jsonld(self) -> None:
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "application/ld+json")
        self.assertContains(response, '"Bakery"')

    def test_checkout_has_no_jsonld(self) -> None:
        response = self.client.get("/bestellen/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, "application/ld+json")


@override_settings(ALLOWED_HOSTS=["*"])
class SitemapTest(TestCase):
    """Tests voor sitemap.xml."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            domain_verified=True,  # live shop op eigen domein -> indexeerbaar
        )

    def test_sitemap_returns_xml(self) -> None:
        response = self.client.get("/sitemap.xml", HTTP_HOST="koekenhuis.example")
        assert response.status_code == 200
        assert "xml" in response["Content-Type"]

    def test_sitemap_contains_homepage(self) -> None:
        response = self.client.get("/sitemap.xml", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert "/" in content

    def test_sitemap_contains_assortiment(self) -> None:
        response = self.client.get("/sitemap.xml", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert "/assortiment/" in content

    def test_sitemap_excludes_checkout(self) -> None:
        response = self.client.get("/sitemap.xml", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert "/bestellen/" not in content

    def test_sitemap_excludes_api(self) -> None:
        response = self.client.get("/sitemap.xml", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert "/api/" not in content

    def test_sitemap_contains_active_products(self) -> None:
        """Actieve producten verschijnen in sitemap."""
        product = Product.objects.create(name="Testbrood", is_active=True, tenant=self.tenant)
        response = self.client.get("/sitemap.xml", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert f"/product/{product.pk}/" in content

    def test_sitemap_excludes_inactive_products(self) -> None:
        """Inactieve producten staan niet in sitemap."""
        product = Product.objects.create(name="Oud brood", is_active=False, tenant=self.tenant)
        response = self.client.get("/sitemap.xml", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert f"/product/{product.pk}/" not in content

    def test_sitemap_excludes_shipping_fee_products(self) -> None:
        """Shipping fee producten staan niet in sitemap."""
        product = Product.objects.create(
            name="Verzendkosten", is_active=True, is_shipping_fee=True, tenant=self.tenant
        )
        response = self.client.get("/sitemap.xml", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert f"/product/{product.pk}/" not in content


@override_settings(ALLOWED_HOSTS=["*"])
class RobotsTxtTest(TestCase):
    """Tests voor robots.txt."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            domain_verified=True,  # live shop op eigen domein -> indexeerbaar
        )

    def test_robots_txt_returns_200(self) -> None:
        response = self.client.get("/robots.txt", HTTP_HOST="koekenhuis.example")
        assert response.status_code == 200

    def test_robots_txt_is_plain_text(self) -> None:
        response = self.client.get("/robots.txt", HTTP_HOST="koekenhuis.example")
        assert "text/plain" in response["Content-Type"]

    def test_robots_txt_blocks_checkout(self) -> None:
        response = self.client.get("/robots.txt", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert "Disallow: /bestellen/" in content

    def test_robots_txt_blocks_api(self) -> None:
        response = self.client.get("/robots.txt", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert "Disallow: /api/" in content

    def test_robots_txt_blocks_admin(self) -> None:
        response = self.client.get("/robots.txt", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert "Disallow: /admin/" in content

    def test_robots_txt_allows_root(self) -> None:
        response = self.client.get("/robots.txt", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert "Allow: /" in content

    def test_robots_txt_has_sitemap(self) -> None:
        response = self.client.get("/robots.txt", HTTP_HOST="koekenhuis.example")
        content = response.content.decode()
        assert "Sitemap:" in content
        assert "sitemap.xml" in content


class IsIndexableShopHostTest(TestCase):
    """De gate die live-domein onderscheidt van staging-/demo-spiegels."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            domain_verified=True,
        )

    def test_canonical_verified_domain_is_indexable(self) -> None:
        assert is_indexable_shop_host(self.tenant, "koekenhuis.example") is True

    def test_host_with_port_ignores_port(self) -> None:
        assert is_indexable_shop_host(self.tenant, "koekenhuis.example:8000") is True

    def test_staging_mirror_host_is_not_indexable(self) -> None:
        assert is_indexable_shop_host(self.tenant, "koekenhuis.madeflow.nl") is False

    def test_domain_not_verified_is_not_indexable(self) -> None:
        self.tenant.domain_verified = False
        self.tenant.save()
        assert is_indexable_shop_host(self.tenant, "koekenhuis.example") is False

    def test_no_own_domain_is_not_indexable(self) -> None:
        self.tenant.domain = ""
        self.tenant.save()
        assert is_indexable_shop_host(self.tenant, "koekenhuis.madeflow.nl") is False

    def test_demo_tenant_is_never_indexable(self) -> None:
        self.tenant.is_demo = True
        self.tenant.save()
        assert is_indexable_shop_host(self.tenant, "koekenhuis.example") is False


@override_settings(ALLOWED_HOSTS=["*"])
class RobotsTxtHostGateTest(TestCase):
    """robots.txt: live-domein krijgt volledige regels, spiegels Disallow: /."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            domain_verified=True,
        )

    def _robots(self, host: str) -> str:
        request = self.factory.get("/robots.txt", HTTP_HOST=host)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return robots_txt(request).content.decode()

    def test_live_domain_gets_sitemap_and_allow(self) -> None:
        body = self._robots("koekenhuis.example")
        assert "Allow: /" in body
        assert "Sitemap: https://koekenhuis.example/sitemap.xml" in body

    def test_staging_mirror_disallows_everything(self) -> None:
        body = self._robots("koekenhuis.madeflow.nl")
        assert body == "User-agent: *\nDisallow: /\n"
        assert "Sitemap:" not in body

    def test_demo_host_disallows_everything(self) -> None:
        self.tenant.is_demo = True
        self.tenant.save()
        body = self._robots("koekenhuis.example")
        assert body == "User-agent: *\nDisallow: /\n"


@override_settings(ALLOWED_HOSTS=["*"])
class SeoIndexingContextProcessorTest(TestCase):
    """seo_noindex_host stuurt de noindex-meta; single source met robots.txt."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            domain_verified=True,
        )

    def _noindex(self, host: str) -> bool:
        request = self.factory.get("/", HTTP_HOST=host)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return seo_indexing(request)["seo_noindex_host"]

    def test_live_domain_is_not_noindex(self) -> None:
        assert self._noindex("koekenhuis.example") is False

    def test_staging_mirror_is_noindex(self) -> None:
        assert self._noindex("koekenhuis.madeflow.nl") is True

    def test_no_tenant_is_not_noindex(self) -> None:
        request = self.factory.get("/")
        assert seo_indexing(request)["seo_noindex_host"] is False

    def test_api_request_is_not_noindex(self) -> None:
        request = self.factory.get("/api/anything/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        assert seo_indexing(request)["seo_noindex_host"] is False
