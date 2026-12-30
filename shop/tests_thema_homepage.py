"""Tests voor de homepage in het website-thema.

De vlag kiest het template; de inhoud komt uit dezelfde builder als de
bestaande homepage. Wat hier vastligt: geen enkele sectie mag een lege kop
opleveren als de bakkerij hem niet gevuld heeft, en de recensies moeten in de
volgorde staan die Google geeft.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from products.models import Product, ProductPrice


@override_settings(ROOT_URLCONF="shop.urls")
class ThemaHomepageTest(MadeFlowTestCase):
    """De homepage rendert in het thema met wat de bakkerij heeft ingevuld."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = True
        self.tenant.hosting_mode = self.tenant.HOSTING_FULL
        self.tenant.save()
        self.brandkit = BrandKit.load(self.tenant)

    def _html(self) -> str:
        # "/" is een redirect naar de systeempagina home; die rendert de
        # homepage-view. Zelfde weg als een bezoeker aflegt.
        return self.client.get("/", follow=True).content.decode()

    def test_vlag_uit_geeft_de_bestaande_homepage(self) -> None:
        self.tenant.website_theme_enabled = False
        self.tenant.save()

        response = self.client.get("/", follow=True)

        self.assertTemplateUsed(response, "webshop/homepage.html")
        self.assertTemplateNotUsed(response, "webshop/thema/homepage.html")

    def test_vlag_aan_geeft_de_thema_homepage(self) -> None:
        response = self.client.get("/", follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/thema/homepage.html")
        self.assertTemplateUsed(response, "webshop/thema/base.html")

    def test_lege_bakkerij_levert_geen_lege_koppen(self) -> None:
        """Zonder over-ons, producten, locaties of recensies blijven die weg."""
        self.brandkit.about_text = ""
        self.brandkit.save()

        html = self._html()

        self.assertNotIn("Onze favorieten", html)
        self.assertNotIn("Waar je ons vindt", html)
        self.assertNotIn("Google-recensies", html)
        self.assertNotIn("Uit de bakkerij", html)

    def test_over_ons_verschijnt_zodra_de_tekst_er_is(self) -> None:
        self.brandkit.about_text = "Wij bakken sinds 1926."
        self.brandkit.about_heading = "Ons verhaal"
        self.brandkit.save()

        html = self._html()

        self.assertIn("Ons verhaal", html)
        self.assertIn("Wij bakken sinds 1926.", html)

    def test_locaties_staan_op_de_pagina(self) -> None:
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel Voorbeelddorp",
            address="Molenstraat 1",
            opening_hours="Donderdag t/m zondag, 07:00 - 13:00",
            is_active=True,
        )

        html = self._html()

        self.assertIn("Waar je ons vindt", html)
        self.assertIn("Winkel Voorbeelddorp", html)
        self.assertIn("Donderdag t/m zondag", html)

    def test_aankondiging_staat_bovenaan(self) -> None:
        self.brandkit.announcement_text = "Zaterdag gesloten wegens de bruiloft."
        self.brandkit.announcement_active = True
        self.brandkit.save()

        html = self._html()

        self.assertIn("Zaterdag gesloten wegens de bruiloft.", html)

    def test_recensies_houden_de_volgorde_van_google(self) -> None:
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()
        samenvatting = {
            "rating": 4.9,
            "review_count": 127,
            "reviews": [
                {
                    "author_name": "Nieuwste",
                    "rating": 5,
                    "text": "Top",
                    "relative_time_description": "3 dagen geleden",
                },
                {
                    "author_name": "Ouder",
                    "rating": 5,
                    "text": "Ook top",
                    "relative_time_description": "2 weken geleden",
                },
            ],
        }
        with patch("core.services.google_reviews.get_review_summary", return_value=samenvatting):
            html = self._html()

        self.assertIn("127 Google-recensies", html)
        self.assertLess(html.index("Nieuwste"), html.index("Ouder"))


@override_settings(ROOT_URLCONF="shop.urls")
class ThemaHomepageProductenTest(MadeFlowTestCase):
    """Uitgelichte producten komen uit dezelfde builder als de bestaande pagina."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = True
        self.tenant.hosting_mode = self.tenant.HOSTING_FULL
        self.tenant.save()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Zuurdesem tarwe",
            short_description="Groot brood, 24 uur gerezen",
            is_active=True,
            is_featured=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("4.75"),
        )

    def test_product_staat_met_naam_en_prijs_op_de_pagina(self) -> None:
        html = self.client.get("/", follow=True).content.decode()

        self.assertIn("Zuurdesem tarwe", html)
        self.assertIn("Groot brood, 24 uur gerezen", html)
        # Twee decimalen, niet de rauwe 4,750000 uit de database.
        self.assertIn("4,75", html)
        self.assertNotIn("4,750000", html)

    def test_product_linkt_naar_het_assortiment(self) -> None:
        """Zelfde link als de bestaande homepage, geen eigen productpagina."""
        html = self.client.get("/", follow=True).content.decode()

        self.assertIn(f"?product={self.product.id}", html)
