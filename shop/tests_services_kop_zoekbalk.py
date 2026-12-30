"""Tests voor de zoekbalk in de kop van het website-thema (kop_zoekbalk en de template-tag).

Wat hier vastligt: de zoekbalk staat er alleen bij de rijenweergave, met de synoniemen en
categorieën van deze bakkerij en nooit die van een andere; zonder JS is het een gewoon
formulier naar het assortiment; bakkerijen met het raster zien niets veranderen.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from pages.models import Page
from products.models import Product, ProductCategory, ProductPrice
from shop.services.winkelweergave import kop_zoekbalk


class KopZoekbalkServiceTest(MadeFlowTestCase):
    def test_raster_geeft_geen_zoekbalk(self) -> None:
        self.tenant.winkel_weergave = "raster"

        self.assertIsNone(kop_zoekbalk(self.tenant))

    def test_rijen_geeft_synoniemen_en_categorieen(self) -> None:
        self.tenant.winkel_weergave = "rijen"
        self.tenant.winkel_synoniemen = "zuurdesem, desem"
        meel = ProductCategory.objects.create(tenant=self.tenant, name="Meel", slug="meel")
        product = Product.objects.create(tenant=self.tenant, name="Roggemeel", is_active=True)
        product.categories.add(meel)
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.50")
        )

        zoek = kop_zoekbalk(self.tenant)

        assert zoek is not None
        self.assertEqual(zoek["synoniemen"], [["zuurdesem", "desem"]])
        self.assertEqual([c["slug"] for c in zoek["categorieen"]], ["meel"])


@override_settings(ROOT_URLCONF="shop.urls")
class KopZoekbalkWeergaveTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = True
        self.tenant.winkel_weergave = "rijen"
        self.tenant.winkel_synoniemen = "zuurdesem, desem"
        self.tenant.save()
        Page.objects.create(
            tenant=self.tenant, title="Over", slug="over-zoek", page_type=Page.TYPE_CONTENT
        )

    def _html(self) -> str:
        response = self.client.get("/over-zoek/")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_rijen_toont_een_formulier_dat_zonder_js_werkt(self) -> None:
        html = self._html()

        self.assertIn('action="/assortiment/"', html)
        self.assertIn('<input type="hidden" name="browse" value="1">', html)
        self.assertIn('name="zoek"', html)
        self.assertIn('id="winkel-synoniemen"', html)
        self.assertIn("winkel-zoeksuggesties.js?v=", html)
        self.assertNotIn('winkel-zoeksuggesties.js?v="', html)

    def test_raster_ziet_niets_veranderen(self) -> None:
        self.tenant.winkel_weergave = "raster"
        self.tenant.save()

        html = self._html()

        self.assertNotIn("kop-zoek", html)
        self.assertNotIn("winkel-zoeksuggesties.js", html)

    def test_synoniemen_van_een_andere_bakkerij_nooit(self) -> None:
        Tenant.objects.create(
            name="Buren",
            slug="buren-zoek",
            domain="buren-zoek.nl",
            winkel_weergave="rijen",
            winkel_synoniemen="geheim, woord",
        )

        html = self._html()

        self.assertNotIn("geheim", html)
        self.assertIn("zuurdesem", html)
