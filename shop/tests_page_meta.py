"""Tests voor meta_description override vanuit system pages."""

from __future__ import annotations

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from pages.models import Page


@override_settings(ALLOWED_HOSTS=["*"])
class AssortimentPageMetaTest(MadeFlowTestCase):
    """Tests dat assortiment view meta_description uit Page haalt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "test.nl"
        self.tenant.save(update_fields=["domain"])

    def test_assortiment_page_meta_description_in_html(self) -> None:
        """Page.meta_description verschijnt als meta tag op assortiment."""
        Page.objects.update_or_create(
            tenant=self.tenant,
            slug="assortiment",
            defaults={
                "title": "Assortiment",
                "is_system": True,
                "is_active": True,
                "meta_description": "Vers brood en gebak van onze bakkerij",
            },
        )
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="test.nl")
        self.assertContains(
            response,
            '<meta name="description" content="Vers brood en gebak van onze bakkerij">',
        )

    def test_assortiment_without_page_works(self) -> None:
        """Assortiment pagina werkt normaal zonder Page."""
        Page.objects.filter(tenant=self.tenant, slug="assortiment").delete()
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST="test.nl")
        assert response.status_code == 200
        self.assertContains(response, '<meta name="description"')


@override_settings(ALLOWED_HOSTS=["*"])
class HomepagePageMetaTest(MadeFlowTestCase):
    """Tests dat homepage view meta_description uit Page haalt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "test.nl"
        self.tenant.save(update_fields=["domain"])

    def test_homepage_meta_description_in_html(self) -> None:
        """Page.meta_description verschijnt als meta tag op homepage."""
        Page.objects.update_or_create(
            tenant=self.tenant,
            slug="home",
            defaults={
                "title": "Home",
                "is_system": True,
                "is_active": True,
                "meta_description": "Welkom bij onze ambachtelijke bakkerij",
            },
        )
        # De homepage staat op /; haar eigen adres stuurt daarheen door.
        response = self.client.get("/", HTTP_HOST="test.nl")
        self.assertContains(
            response,
            '<meta name="description" content="Welkom bij onze ambachtelijke bakkerij">',
        )
