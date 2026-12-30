"""Tests voor effective_* properties in crawler meta + homepage tile (COMMIT_5).

Server-rendered pad: crawler-product_detail krijgt `effective_short_description`
in meta-description en `effective_long_description` in JSON-LD. Homepage-tile
gebruikt `effective_short_description` zonder template-truncate filter.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase, override_settings

from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import PriceCategory, Product, ProductPrice


@override_settings(ALLOWED_HOSTS=["*"])
class ProductDescriptionSeoTests(TestCase):
    """Crawler product_detail + homepage tile gebruiken effective_* properties."""

    LONG_TEXT = (
        "Ons huisgemaakte volkorenbrood wordt elke ochtend vers gebakken met biologisch "
        "tarwemeel uit de regio. We voegen geen suikers of bewaarmiddelen toe en gebruiken "
        "een lange rijstijd voor een vollere smaak. Lekker bij ontbijt, lunch en avondeten."
    )
    CRAWLER_UA = "facebookexternalhit/1.1"

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Koekenhuis",
            slug="koekenhuis",
            domain="koekenhuis.example",
            domain_verified=True,
        )
        self.retail = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="retail",
            name="Retail",
            is_default=True,
            is_active=True,
        )

    def _make_product(self, *, short: str = "", long: str = "", name: str = "Brood") -> Product:
        product = Product.objects.create(
            name=name,
            tenant=self.tenant,
            is_active=True,
            is_featured=True,
            short_description=short,
            description=long,
        )
        ProductPrice.objects.create(
            product=product,
            category=self.retail,
            price=Decimal("4.50"),
            is_available=True,
        )
        return product

    def test_crawler_alleen_long_meta_truncated_jsonld_volledig(self) -> None:
        product = self._make_product(long=self.LONG_TEXT)
        response = self.client.get(
            f"/product/{product.pk}/",
            HTTP_HOST="koekenhuis.example",
            HTTP_USER_AGENT=self.CRAWLER_UA,
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        # de metabeschrijving stopt op een hele zin, niet midden in de tekst
        self.assertIn(
            'content="Ons huisgemaakte volkorenbrood wordt elke ochtend vers gebakken '
            'met biologisch tarwemeel uit de regio.">',
            content,
        )
        self.assertIn(self.LONG_TEXT[-30:], content)  # JSON-LD bevat einde van long

    def test_crawler_alleen_short_meta_en_jsonld_via_fallback(self) -> None:
        product = self._make_product(short="Kort en krachtig")
        response = self.client.get(
            f"/product/{product.pk}/",
            HTTP_HOST="koekenhuis.example",
            HTTP_USER_AGENT=self.CRAWLER_UA,
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('name="description" content="Kort en krachtig"', content)
        self.assertIn('"description": "Kort en krachtig"', content)

    def test_crawler_beide_meta_is_short_jsonld_is_long(self) -> None:
        product = self._make_product(short="Korte tile-tekst", long="Uitgebreide detail-tekst")
        response = self.client.get(
            f"/product/{product.pk}/",
            HTTP_HOST="koekenhuis.example",
            HTTP_USER_AGENT=self.CRAWLER_UA,
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('name="description" content="Korte tile-tekst', content)
        self.assertIn('"description": "Uitgebreide detail-tekst"', content)

    def test_homepage_zonder_descriptie_geen_lege_p(self) -> None:
        self._make_product()  # beide leeg
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertNotContains(response, 'class="home-prod-desc"')

    def test_homepage_alleen_long_toont_truncated_short_via_fallback(self) -> None:
        self._make_product(long=self.LONG_TEXT)
        response = self.client.get("/", HTTP_HOST="koekenhuis.example")
        self.assertContains(response, "home-prod-desc")
        self.assertContains(response, " ...")
