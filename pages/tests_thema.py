"""Tests voor de opmaakkeuze van een content-pagina.

De vlag op de tenant bepaalt welke opmaak een pagina krijgt. Uit is de
bestaande webshop-huid, aan is het website-thema. Dat onderscheid is het
vangnet onder de uitrol: acht bestaande tenants mogen niet ongevraagd van
uiterlijk veranderen.
"""

from __future__ import annotations

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from pages.models import Page


@override_settings(ROOT_URLCONF="shop.urls")
class PaginaOpmaakKeuzeTest(MadeFlowTestCase):
    """De vlag kiest het template, de inhoud blijft hetzelfde."""

    def setUp(self) -> None:
        super().setUp()
        self.page = Page.objects.create(
            tenant=self.tenant,
            title="Over ons",
            slug="over-onze-bakkerij",
            page_type=Page.TYPE_CONTENT,
            content="<p>Wij bakken sinds 1926.</p>",
            meta_description="Over onze bakkerij",
        )

    def test_vlag_uit_geeft_de_bestaande_opmaak(self) -> None:
        self.tenant.website_theme_enabled = False
        self.tenant.save()

        response = self.client.get("/over-onze-bakkerij/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/page.html")
        self.assertTemplateNotUsed(response, "webshop/thema/page.html")

    def test_vlag_aan_geeft_het_thema(self) -> None:
        self.tenant.website_theme_enabled = True
        self.tenant.save()

        response = self.client.get("/over-onze-bakkerij/")

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "webshop/thema/page.html")
        self.assertTemplateUsed(response, "webshop/thema/base.html")

    def test_de_inhoud_staat_er_in_beide_opmaken(self) -> None:
        for vlag in (False, True):
            with self.subTest(vlag=vlag):
                self.tenant.website_theme_enabled = vlag
                self.tenant.save()

                html = self.client.get("/over-onze-bakkerij/").content.decode()

                self.assertIn("Over ons", html)
                self.assertIn("Wij bakken sinds 1926.", html)

    def test_het_thema_laadt_de_tokens_van_de_bakkerij(self) -> None:
        self.tenant.website_theme_enabled = True
        self.tenant.save()

        html = self.client.get("/over-onze-bakkerij/").content.decode()

        self.assertIn("branding/thema.css", html)
        self.assertIn("css/webshop/thema.css", html)

    def test_de_bekeken_pagina_is_gemarkeerd_in_het_menu(self) -> None:
        self.tenant.website_theme_enabled = True
        self.tenant.save()

        html = self.client.get("/over-onze-bakkerij/").content.decode()

        self.assertIn('aria-current="page"', html)

    def test_standaard_staat_de_vlag_uit(self) -> None:
        """Een nieuwe tenant krijgt de bestaande opmaak, niet ineens het thema."""
        from core.models import Tenant

        verse_tenant = Tenant(name="Verse Bakkerij", slug="vers")

        self.assertFalse(verse_tenant.website_theme_enabled)
