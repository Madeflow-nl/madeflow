"""Tests voor de Pages app."""

from __future__ import annotations

from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, override_settings

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from pages.context_processors import page_navigation
from pages.models import Page

SHOP_DOMAIN = "testbakkerij.nl"


class PageModelTests(MadeFlowTestCase):
    """Tests voor het Page model."""

    def setUp(self) -> None:
        super().setUp()
        Page.objects.filter(tenant=self.tenant, is_system=True).delete()

    def test_create_content_page(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant,
            title="Agenda",
            slug="agenda",
            page_type=Page.TYPE_CONTENT,
            content="<p>Onze agenda</p>",
        )
        assert page.page_type == Page.TYPE_CONTENT
        assert page.is_active is True
        assert page.show_in_nav is True

    def test_create_shop_page(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant,
            title="Bakkerij",
            slug="bakkerij",
            page_type=Page.TYPE_SHOP,
        )
        assert page.page_type == Page.TYPE_SHOP

    def test_unique_slug_per_tenant(self) -> None:
        Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda")
        with self.assertRaises(IntegrityError):
            Page.objects.create(tenant=self.tenant, title="Agenda 2", slug="agenda")

    def test_same_slug_different_tenants(self) -> None:
        other_tenant = Tenant.objects.create(
            domain_verified=True,
            name="Andere Bakkerij",
            slug="andere",
            domain="andere.example.com",
        )
        Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda")
        page2 = Page.objects.create(tenant=other_tenant, title="Agenda", slug="agenda")
        assert page2.pk is not None

    def test_is_landing_unsets_other(self) -> None:
        p1 = Page.objects.create(tenant=self.tenant, title="Home", slug="home", is_landing=True)
        p2 = Page.objects.create(
            tenant=self.tenant, title="Bakkerij", slug="bakkerij", is_landing=True
        )
        p1.refresh_from_db()
        assert p1.is_landing is False
        assert p2.is_landing is True

    def test_get_absolute_url(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda")
        assert page.get_absolute_url() == "/agenda/"

    def test_str(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Contact", slug="contact")
        assert str(page) == "Contact"

    def test_cannot_delete_system_page(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant, title="Assortiment", slug="assortiment", is_system=True
        )
        with self.assertRaises(ValidationError):
            page.delete()

    def test_can_delete_non_system_page(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda")
        page.delete()
        assert not Page.objects.filter(slug="agenda", tenant=self.tenant).exists()

    def test_cannot_change_system_page_slug(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant, title="Assortiment", slug="assortiment", is_system=True
        )
        page.slug = "nieuw"
        with self.assertRaises(ValidationError):
            page.full_clean()

    def test_can_change_system_page_title(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant, title="Assortiment", slug="assortiment", is_system=True
        )
        page.title = "Ons Assortiment"
        page.full_clean()  # geen error

    def test_assortiment_cannot_be_deactivated(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant, title="Assortiment", slug="assortiment", is_system=True
        )
        page.is_active = False
        with self.assertRaises(ValidationError):
            page.full_clean()

    def test_homepage_can_be_deactivated(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Home", slug="home", is_system=True)
        page.is_active = False
        page.full_clean()  # geen error

    def test_non_system_page_slug_changeable(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda")
        page.slug = "evenementen"
        page.full_clean()  # geen error


@override_settings(ALLOWED_HOSTS=["*"])
class PageViewTests(MadeFlowTestCase):
    """Tests voor page views."""

    def setUp(self) -> None:
        super().setUp()
        Page.objects.filter(tenant=self.tenant, is_system=True).delete()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save()

    def _get(self, path: str) -> HttpResponse:
        return self.client.get(path, HTTP_HOST=SHOP_DOMAIN)  # type: ignore[return-value]

    def test_content_page_returns_200(self) -> None:
        Page.objects.create(
            tenant=self.tenant,
            title="Agenda",
            slug="agenda",
            page_type=Page.TYPE_CONTENT,
            content="<p>Evenementen</p>",
        )
        response = self._get("/agenda/")
        assert response.status_code == 200
        assert b"Evenementen" in response.content

    def test_shop_page_returns_homepage(self) -> None:
        Page.objects.create(
            tenant=self.tenant,
            title="Bakkerij",
            slug="bakkerij",
            page_type=Page.TYPE_SHOP,
        )
        response = self._get("/bakkerij/")
        assert response.status_code == 200

    def test_uitgezette_pagina_stuurt_naar_de_winkel(self) -> None:
        """Het adres heeft bestaan, dus er komt verkeer op af.

        Een foutpagina laat die bezoeker vallen; de winkel vangt hem op.
        """
        Page.objects.create(
            tenant=self.tenant,
            title="Verborgen",
            slug="verborgen",
            is_active=False,
        )

        response = self._get("/verborgen/")

        assert response.status_code == 302
        assert response["Location"] == "/"

    def test_unknown_slug_returns_404(self) -> None:
        response = self._get("/onbekend/")
        assert response.status_code == 404

    def test_landingspagina_staat_op_de_root(self) -> None:
        """Geen tussenstap: / toont de landingspagina meteen."""
        Page.objects.create(
            tenant=self.tenant,
            title="Home",
            slug="home",
            page_type=Page.TYPE_CONTENT,
            content="<p>Welkom in de bakkerij</p>",
            is_landing=True,
        )

        response = self._get("/")

        assert response.status_code == 200
        assert b"Welkom in de bakkerij" in response.content

    def test_eigen_adres_van_de_landingspagina_gaat_naar_de_root(self) -> None:
        """Twee adressen voor dezelfde inhoud laat Google gokken welke de echte is."""
        Page.objects.create(
            tenant=self.tenant,
            title="Home",
            slug="home",
            page_type=Page.TYPE_CONTENT,
            content="<p>Welkom</p>",
            is_landing=True,
        )

        response = self._get("/home/")

        assert response.status_code == 302
        assert response["Location"] == "/"

    def test_startpagina_uit_opent_de_winkel_bij_het_assortiment(self) -> None:
        """De aan/uit in de editor moet doen wat hij zegt.

        Viel / terug op de oude webshop-homepage, dan zag de bakker geen enkel
        verschil na het uitzetten: dezelfde welkomsttekst bleef staan.
        """
        Page.objects.create(
            tenant=self.tenant,
            title="Home",
            slug="home",
            page_type=Page.TYPE_CONTENT,
            is_landing=True,
            is_active=False,
        )

        response = self._get("/")

        assert response.status_code == 302
        assert response["Location"] == "/assortiment/?browse=1"

    def test_startpagina_uit_met_twee_deuren_begint_bij_de_deuren(self) -> None:
        """Kale hoofdpagina met deuren aan: naar de deuren, niet de gemengde winkel."""
        Page.objects.create(
            tenant=self.tenant,
            title="Home",
            slug="home",
            page_type=Page.TYPE_CONTENT,
            is_landing=True,
            is_active=False,
        )

        with patch("shop.services.deur.deuren_aan", return_value=True):
            response = self._get("/")

        assert response.status_code == 302
        assert response["Location"] == "/bestellen/start/"

    def test_landing_redirect_fallback_to_shop(self) -> None:
        # Bakkerij zonder pagina's: fallback naar shop homepage
        Page.objects.filter(tenant=self.tenant).delete()

        response = self._get("/")

        assert response.status_code == 200


@override_settings(ALLOWED_HOSTS=["*"])
class RoutingTests(MadeFlowTestCase):
    """Tests dat bestaande URLs blijven werken en niet door catch-all worden gevangen."""

    def setUp(self) -> None:
        super().setUp()
        Page.objects.filter(tenant=self.tenant, is_system=True).delete()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save()

    def _get(self, path: str) -> HttpResponse:
        return self.client.get(path, HTTP_HOST=SHOP_DOMAIN)  # type: ignore[return-value]

    def test_assortiment_still_works(self) -> None:
        response = self._get("/assortiment/?browse=1")
        assert response.status_code == 200

    def test_privacy_still_works(self) -> None:
        response = self._get("/privacy/")
        assert response.status_code == 200

    def test_faq_has_no_standalone_page(self) -> None:
        """FAQ is a homepage section only, not a standalone page."""
        response = self._get("/faq/")
        assert response.status_code == 404

    def test_existing_url_wins_over_page_slug(self) -> None:
        """Een Page met slug 'privacy' wordt nooit bereikt - de expliciete URL wint."""
        Page.objects.create(
            tenant=self.tenant,
            title="Privacy pagina",
            slug="privacy",
            content="<p>Andere privacy tekst</p>",
        )
        response = self._get("/privacy/")
        # De response komt van de bestaande privacy view, niet van page_detail
        assert response.status_code == 200
        assert b"Andere privacy tekst" not in response.content

    def test_two_tenants_same_slug_correct_content(self) -> None:
        other_tenant = Tenant.objects.create(
            domain_verified=True,
            name="Andere Bakkerij",
            slug="andere",
            domain="andere.example.com",
        )
        Page.objects.create(
            tenant=self.tenant,
            title="Agenda Ons",
            slug="agenda",
            content="<p>Agenda tenant 1</p>",
        )
        Page.objects.create(
            tenant=other_tenant,
            title="Agenda Ander",
            slug="agenda",
            content="<p>Agenda tenant 2</p>",
        )
        resp1 = self._get("/agenda/")
        assert b"Agenda tenant 1" in resp1.content

        resp2 = self.client.get("/agenda/", HTTP_HOST="andere.example.com")
        assert b"Agenda tenant 2" in resp2.content


class ContextProcessorTests(MadeFlowTestCase):
    """Tests voor de page_navigation context processor."""

    def setUp(self) -> None:
        super().setUp()
        Page.objects.filter(tenant=self.tenant, is_system=True).delete()
        self.factory = RequestFactory()

    def _make_request(self, tenant: Tenant | None = None) -> HttpRequest:
        request = self.factory.get("/")
        request.tenant = tenant  # type: ignore[attr-defined]
        return request

    def test_nav_pages_contains_active_show_in_nav(self) -> None:
        Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda", show_in_nav=True)
        Page.objects.create(
            tenant=self.tenant, title="Verborgen", slug="verborgen", show_in_nav=False
        )
        Page.objects.create(tenant=self.tenant, title="Inactief", slug="inactief", is_active=False)
        result = page_navigation(self._make_request(self.tenant))
        slugs = [p["slug"] for p in result["nav_pages"]]
        assert "agenda" in slugs
        assert "verborgen" not in slugs
        assert "inactief" not in slugs

    def test_nav_pages_sorted_by_nav_order(self) -> None:
        Page.objects.create(tenant=self.tenant, title="Tweede", slug="tweede", nav_order=2)
        Page.objects.create(tenant=self.tenant, title="Eerste", slug="eerste", nav_order=1)
        result = page_navigation(self._make_request(self.tenant))
        titles = [p["title"] for p in result["nav_pages"]]
        assert titles == ["Eerste", "Tweede"]

    def test_no_tenant_returns_empty(self) -> None:
        result = page_navigation(self._make_request(None))
        assert result["nav_pages"] == []


class EnsureSystemPagesTests(MadeFlowTestCase):
    """Tests voor de ensure_system_pages service."""

    def setUp(self) -> None:
        super().setUp()
        Page.objects.filter(tenant=self.tenant, is_system=True).delete()

    def test_ensure_system_pages_creates_both(self) -> None:
        from pages.services import ensure_system_pages

        ensure_system_pages(self.tenant)
        home = Page.objects.get(tenant=self.tenant, slug="home")
        assortiment = Page.objects.get(tenant=self.tenant, slug="assortiment")
        assert home.is_system is True
        assert home.page_type == Page.TYPE_SHOP
        assert home.is_landing is True
        assert home.show_in_nav is False
        assert assortiment.is_system is True
        assert assortiment.page_type == Page.TYPE_CONTENT
        assert assortiment.show_in_nav is True

    def test_ensure_system_pages_idempotent(self) -> None:
        from pages.services import ensure_system_pages

        ensure_system_pages(self.tenant)
        ensure_system_pages(self.tenant)
        assert Page.objects.filter(tenant=self.tenant, slug="home").count() == 1
        assert Page.objects.filter(tenant=self.tenant, slug="assortiment").count() == 1

    def test_ensure_system_pages_existing_home_page(self) -> None:
        from pages.services import ensure_system_pages

        Page.objects.create(
            tenant=self.tenant, title="Mijn Home", slug="home", page_type=Page.TYPE_CONTENT
        )
        ensure_system_pages(self.tenant)
        home = Page.objects.get(tenant=self.tenant, slug="home")
        assert home.is_system is True
        assert home.title == "Mijn Home"  # originele titel behouden

    def test_ensure_system_pages_nav_order_conflict(self) -> None:
        from pages.services import ensure_system_pages

        custom = Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda", nav_order=0)
        ensure_system_pages(self.tenant)
        custom.refresh_from_db()
        assert custom.nav_order == 2  # opgeschoven van 0 naar 2

    def test_data_migration_all_tenants(self) -> None:
        """Na ensure_system_pages heeft elke tenant systeempagina's."""
        from pages.services import ensure_system_pages

        other_tenant = Tenant.objects.create(
            domain_verified=True, name="Andere Bakkerij", slug="andere", domain="andere.example.com"
        )
        for tenant in Tenant.objects.all():
            ensure_system_pages(tenant)
        for tenant in Tenant.objects.all():
            assert Page.objects.filter(tenant=tenant, slug="home", is_system=True).exists()
            assert Page.objects.filter(tenant=tenant, slug="assortiment", is_system=True).exists()
