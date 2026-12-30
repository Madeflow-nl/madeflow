"""Welk jasje een winkelpagina krijgt (ADR-0016, shop/services/winkel_jasje.py).

Wat hier vastligt: op het webshopdomein het webshopjasje (kop, mandje, mandbalk), via de proxy
het thema-jasje; de mandjecontext heeft dezelfde sleutels als het assortiment.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore
from django.test import RequestFactory, TestCase, override_settings

from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory
from shop.services.winkel_jasje import dagvenster_aan, in_webshopjasje, webshopjasje_context
from shop.services.winkeloverzicht import winkelpagina_ids

BESTEL = "bestellen.korenschoof.test"
TOKEN = "geheim-token-123"


@override_settings(ALLOWED_HOSTS=["*"], WINKEL_PROXY_TOKEN=TOKEN)
class WinkelJasjeTests(TestCase):
    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="De Korenschoof",
            slug="korenschoof",
            domain="korenschoof.test",
            domain_verified=True,
            hosting_mode="module",
            winkelpaginas_aan=True,
            free_shipping_threshold=Decimal("50.00"),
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

    def _get(self, **headers: Any) -> str:
        resp = self.client.get(self.url, HTTP_HOST=BESTEL, **headers)
        self.assertEqual(resp.status_code, 200)
        return str(resp.content.decode())

    def test_jasje_volgt_het_publieke_domein(self) -> None:
        self.assertFalse(in_webshopjasje(self.tenant))
        self.tenant.winkel_op_hoofddomein = False
        self.assertTrue(in_webshopjasje(self.tenant))
        self.tenant.winkel_op_hoofddomein = True
        self.tenant.hosting_mode = "full"
        self.assertTrue(in_webshopjasje(self.tenant))

    def test_mandjecontext(self) -> None:
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        request.session = SessionStore()
        context = webshopjasje_context(request, self.tenant)
        self.assertEqual(context["free_shipping_threshold_js"], "50.00")
        self.assertFalse(context["allows_on_account"])
        # Altijd de rijen-opmaak (mandje rechts), ook bij een rasterwinkel.
        self.tenant.winkel_weergave = "raster"
        self.assertEqual(webshopjasje_context(request, self.tenant)["winkel"]["weergave"], "rijen")
        self.tenant.free_shipping_threshold = None
        self.assertEqual(
            webshopjasje_context(request, self.tenant)["free_shipping_threshold_js"], "null"
        )

    def test_op_het_bestel_domein_het_webshopjasje(self) -> None:
        self.tenant.winkel_op_hoofddomein = False
        self.tenant.save()
        html = self._get()
        self.assertIn("cart-sidebar", html)
        self.assertIn("_winkelpagina.css", html)
        self.assertIn('class="winkel-boven wp-zoekkop"', html)
        self.assertIn(f'data-product="{self.product.pk}"', html)
        self.assertNotIn("css/webshop/winkel.css", html)

    def test_vers_brood_met_eerst_de_dag_krijgt_het_dagvenster(self) -> None:
        self.tenant.winkel_op_hoofddomein = False
        self.tenant.save()
        html = self._get()  # meel: altijd direct in het mandje
        self.assertNotIn("data-dag-eerst", html)
        self.assertNotIn("winkel-dagvenster.js", html)
        Product.objects.filter(pk=self.product.pk).update(niet_per_post=True)
        Tenant.objects.filter(pk=self.tenant.pk).update(webshop_dag_vooraf=False)
        self.assertNotIn("data-dag-eerst", self._get())
        Tenant.objects.filter(pk=self.tenant.pk).update(webshop_dag_vooraf=True)
        html = self._get()
        self.assertIn('data-dag-eerst="1"', html)
        self.assertIn('data-dagvenster="1"', html)
        self.assertIn('data-deur-ophalen="/bestellen/deur/ophalen/"', html)
        self.assertIn("winkel-dagvenster.js", html)
        self.assertIn("winkel-product.js", html)

    def _verzoek(self) -> Any:
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        request.session = SessionStore()
        return request

    def test_dagvenster_alleen_voor_vers_brood_met_eerst_de_dag(self) -> None:
        self.tenant.webshop_dag_vooraf = True
        self.assertFalse(dagvenster_aan(self._verzoek(), self.tenant, self.product))  # meel
        self.product.niet_per_post = True
        self.assertTrue(dagvenster_aan(self._verzoek(), self.tenant, self.product))
        self.tenant.webshop_dag_vooraf = False
        self.assertFalse(dagvenster_aan(self._verzoek(), self.tenant, self.product))

    def test_dagvenster_niet_zonder_afhalen_of_in_de_rondleiding(self) -> None:
        self.tenant.webshop_dag_vooraf = True
        self.product.niet_per_post = True
        self.tenant.fulfilment_mode = "delivery_only"
        self.assertFalse(dagvenster_aan(self._verzoek(), self.tenant, self.product))
        self.tenant.fulfilment_mode = "pickup_only"
        rondleiding = self._verzoek()
        rondleiding.session["demo_tour"] = True
        self.assertFalse(dagvenster_aan(rondleiding, self.tenant, self.product))

    def test_dagvenster_niet_voor_een_zakelijke_klant(self) -> None:
        self.tenant.webshop_dag_vooraf = True
        self.product.niet_per_post = True
        zakelijk = SimpleNamespace(
            is_active=True,
            fulfilment_mode_override="",
            customer=SimpleNamespace(price_category=SimpleNamespace(slug="horeca")),
        )
        with patch("accounts.utils.get_customer_account", return_value=zakelijk):
            self.assertFalse(dagvenster_aan(self._verzoek(), self.tenant, self.product))

    def test_overige_winkelpaginas_volgen_dezelfde_regel(self) -> None:
        zijbalk = 'class="page-sidebar cart-sidebar"'
        paden = ("/winkel/", "/winkel/kennis/watertemperatuur/")
        for pad in paden:
            via_proxy = self.client.get(pad, HTTP_HOST=BESTEL, HTTP_X_WEBSITE_PROXY=TOKEN)
            self.assertEqual(via_proxy.status_code, 200, pad)
            self.assertNotIn(zijbalk, via_proxy.content.decode(), pad)
        self.tenant.winkel_op_hoofddomein = False
        self.tenant.save()
        for pad in paden:
            antwoord = self.client.get(pad, HTTP_HOST=BESTEL)
            self.assertEqual(antwoord.status_code, 200, pad)
            html = antwoord.content.decode()
            self.assertIn(zijbalk, html, pad)
            self.assertIn("wp-thema", html, pad)

    def test_overzicht_en_categorie_zien_eruit_als_het_assortiment(self) -> None:
        """Zelfde opmaak als het assortiment (webshop/products/_rijen.html): op /winkel/ per
        categorie een schuifrij, op een categorie het blok met raster, met dezelfde kaart.
        De productlinks staan in de HTML, voor zoekmachines zonder JavaScript."""
        meel = ProductCategory.objects.create(tenant=self.tenant, name="Meel & bloem", slug="meel")
        self.product.categories.add(meel)
        self.tenant.winkel_op_hoofddomein = False
        self.tenant.save()
        productlink = f'href="/winkel/{self.product.slug}/"'
        for pad, vak, vorm in (
            ("/winkel/", "Alle producten", "winkel-rij__baan"),
            ("/winkel/meel/", "Meel &amp; bloem", "winkel-blok__raster"),
        ):
            antwoord = self.client.get(pad, HTTP_HOST=BESTEL)
            self.assertEqual(antwoord.status_code, 200, pad)
            html = antwoord.content.decode()
            self.assertIn('class="winkel-boven wp-zoekkop"', html, pad)
            self.assertIn(vorm, html, pad)
            self.assertIn('class="card wp-kaartje"', html, pad)
            self.assertIn(productlink, html, pad)
            self.assertInHTML(f'<span class="winkel-vak__naam">{vak}</span>', html)
            self.assertNotIn("wk-plank", html, pad)
            self.assertNotIn("css/webshop/winkel.css", html, pad)
        overzicht = self.client.get("/winkel/", HTTP_HOST=BESTEL).content.decode()
        self.assertIn('href="/winkel/meel/"', overzicht)
        self.assertIn("winkel-overzicht.js", overzicht)
        self.assertIn("<h1", overzicht)

    def test_winkelpagina_ids_volgt_wie_een_pagina_heeft(self) -> None:
        self.assertEqual(winkelpagina_ids(self.tenant), frozenset({self.product.pk}))
        Product.objects.filter(pk=self.product.pk).update(hide_from_webshop=True)
        self.assertEqual(winkelpagina_ids(self.tenant), frozenset())
        self.tenant.winkelpaginas_aan = False
        with self.assertNumQueries(0):
            self.assertEqual(winkelpagina_ids(self.tenant), frozenset())

    def test_via_de_proxy_het_thema_jasje(self) -> None:
        html = self._get(HTTP_X_WEBSITE_PROXY=TOKEN)
        self.assertIn("css/webshop/winkel.css", html)
        self.assertNotIn("cart-sidebar", html)
