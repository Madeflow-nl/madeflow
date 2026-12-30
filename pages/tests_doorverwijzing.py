"""Tests voor een menuregel die naar een andere site wijst.

Het geval waarvoor dit bestaat: de bakkerij-pagina komt uit MadeFlow, maar de
bezoeker komt van de hoofdsite en moet daar ook weer terug kunnen. Zonder deze
regels eindigt hij op een pagina waar de rest van het menu ontbreekt.
"""

from __future__ import annotations

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from pages.models import Page


class DoorverwijzingModelTest(MadeFlowTestCase):
    """Een ingevuld adres maakt van de regel een doorverwijzing."""

    def test_zonder_adres_is_het_een_gewone_pagina(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant, title="Over ons", slug="over-dv", page_type=Page.TYPE_CONTENT
        )

        self.assertFalse(page.is_doorverwijzing)
        self.assertEqual(page.get_absolute_url(), "/over-dv/")

    def test_een_systeempagina_kan_geen_doorverwijzing_worden(self) -> None:
        """Een omgeleid assortiment maakt de bestelstroom onbereikbaar."""
        page = Page.objects.create(
            tenant=self.tenant,
            title="Assortiment",
            slug="assortiment-dv",
            page_type=Page.TYPE_CONTENT,
            is_system=True,
            external_url="https://ergens-anders.nl/",
        )

        page.refresh_from_db()
        self.assertEqual(page.external_url, "")
        self.assertFalse(page.is_doorverwijzing)

    def test_met_adres_wijst_de_regel_naar_buiten(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant,
            title="Horsemanship",
            slug="horsemanship-dv",
            page_type=Page.TYPE_CONTENT,
            external_url="https://korenschoof.example/horsemanship/",
        )

        self.assertTrue(page.is_doorverwijzing)
        self.assertEqual(page.get_absolute_url(), "https://korenschoof.example/horsemanship/")


@override_settings(ROOT_URLCONF="shop.urls")
class DoorverwijzingInHetMenuTest(MadeFlowTestCase):
    """De regel staat in het menu, maar er zit geen pagina achter."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = True
        self.tenant.save()
        self.eigen = Page.objects.create(
            tenant=self.tenant,
            title="Bakkerij",
            slug="bakkerij-dv",
            page_type=Page.TYPE_CONTENT,
            content="<p>Ons brood.</p>",
            show_in_nav=True,
            nav_order=1,
        )
        self.extern = Page.objects.create(
            tenant=self.tenant,
            title="Horsemanship",
            slug="horsemanship-dv",
            page_type=Page.TYPE_CONTENT,
            external_url="https://korenschoof.example/horsemanship/",
            show_in_nav=True,
            nav_order=2,
        )

    def test_het_menu_wijst_naar_de_andere_site(self) -> None:
        html = self.client.get("/bakkerij-dv/").content.decode()

        self.assertIn("https://korenschoof.example/horsemanship/", html)
        self.assertNotIn('href="/horsemanship-dv/"', html)

    def test_een_gewone_pagina_houdt_haar_eigen_pad(self) -> None:
        html = self.client.get("/bakkerij-dv/").content.decode()

        self.assertIn('href="/bakkerij-dv/"', html)

    def test_de_doorverwijzing_heeft_geen_eigen_pagina(self) -> None:
        """Anders staat er een lege pagina achter een regel die naar buiten wijst."""
        response = self.client.get("/horsemanship-dv/")

        self.assertEqual(response.status_code, 404)

    def test_beide_regels_staan_in_het_menu(self) -> None:
        html = self.client.get("/bakkerij-dv/").content.decode()

        self.assertIn("Bakkerij", html)
        self.assertIn("Horsemanship", html)
