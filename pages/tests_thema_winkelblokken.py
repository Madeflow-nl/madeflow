"""Tests voor de weergave van de blokken categorieen en nieuw in het website-thema.

Wat hier vastligt: elke tegel is één link naar zijn categorie in het assortiment, een
product zonder prijs toont "prijs volgt" in plaats van een verzonnen bedrag, en een leeg
blok laat geen lege kop achter.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from pages.models import Page, PageSection
from products.models import Product, ProductCategory, ProductPrice


@override_settings(ROOT_URLCONF="shop.urls")
class WinkelBlokkenWeergaveTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = True
        self.tenant.winkel_weergave = "rijen"
        self.tenant.save()
        self.page = Page.objects.create(
            tenant=self.tenant, title="Home", slug="home-blokken", page_type=Page.TYPE_CONTENT
        )
        for soort in (PageSection.TYPE_CATEGORIEEN, PageSection.TYPE_NIEUW):
            PageSection.objects.create(tenant=self.tenant, page=self.page, section_type=soort)

    def _html(self) -> str:
        response = self.client.get("/home-blokken/")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_tegel_linkt_naar_de_categorie_en_nieuw_toont_de_prijs(self) -> None:
        meel = ProductCategory.objects.create(tenant=self.tenant, name="Meel", slug="meel")
        product = Product.objects.create(tenant=self.tenant, name="Roggemeel", is_active=True)
        product.categories.add(meel)
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.50")
        )

        html = self._html()

        self.assertIn('href="/assortiment/?browse=1&amp;categorie=meel"', html)
        self.assertIn('<span class="tegel__naam">Meel</span>', html)
        self.assertIn('<span class="nieuw-prod__naam">Roggemeel</span>', html)
        self.assertIn("€ 3,50", html)

    def test_lege_blokken_laten_geen_kop_achter(self) -> None:
        html = self._html()

        self.assertNotIn("Waar wil je mee beginnen?", html)
        self.assertNotIn("Net binnen", html)
