"""Tests voor de pagina-editor in Settings."""

from __future__ import annotations

from io import StringIO

from django.core.management import call_command
from django.http import HttpResponse
from django.test import override_settings

from core.test_base import MadeFlowTestCase
from pages.models import Page


@override_settings(ALLOWED_HOSTS=["*"])
class PageEditorCRUDTests(MadeFlowTestCase):
    """Tests voor CRUD operaties op pagina's via Settings."""

    URL = "/settings/paginas/"

    def _post(self, data: dict[str, str]) -> HttpResponse:
        return self.client.post(self.URL, data)  # type: ignore[return-value]

    def test_create_page(self) -> None:
        response = self._post(
            {
                "action": "create",
                "title": "Agenda",
                "slug": "agenda",
                "page_type": "content",
                "content": "<p>Evenementen</p>",
                "meta_description": "Onze agenda",
                "show_in_nav": "on",
            }
        )
        assert response.status_code == 302
        page = Page.objects.get(tenant=self.tenant, slug="agenda")
        assert page.title == "Agenda"
        assert page.content == "<p>Evenementen</p>"
        assert page.meta_description == "Onze agenda"
        assert page.show_in_nav is True

    def test_create_auto_slug(self) -> None:
        self._post(
            {
                "action": "create",
                "title": "Over De Korenschoof",
                "slug": "",
                "page_type": "content",
            }
        )
        assert Page.objects.filter(tenant=self.tenant, slug="over-de-korenschoof").exists()

    def test_create_reserved_slug_rejected(self) -> None:
        self._post(
            {
                "action": "create",
                "title": "Privacy",
                "slug": "privacy",
                "page_type": "content",
            }
        )
        assert not Page.objects.filter(tenant=self.tenant, slug="privacy").exists()

    def test_create_duplicate_slug_rejected(self) -> None:
        Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda")
        self._post(
            {
                "action": "create",
                "title": "Agenda 2",
                "slug": "agenda",
                "page_type": "content",
            }
        )
        assert Page.objects.filter(tenant=self.tenant, slug="agenda").count() == 1

    def test_update_page(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant, title="Agenda", slug="agenda", content="<p>Oud</p>"
        )
        self._post(
            {
                "action": "update",
                "page_id": str(page.pk),
                "title": "Nieuwe Agenda",
                "slug": "agenda",
                "content": "<p>Nieuw</p>",
                "meta_description": "Bijgewerkt",
                "show_in_nav": "on",
                "is_active": "on",
            }
        )
        page.refresh_from_db()
        assert page.title == "Nieuwe Agenda"
        assert page.content == "<p>Nieuw</p>"
        assert page.meta_description == "Bijgewerkt"

    def test_delete_page(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda")
        self._post(
            {
                "action": "delete",
                "page_id": str(page.pk),
            }
        )
        assert not Page.objects.filter(pk=page.pk).exists()

    def test_content_is_sanitized(self) -> None:
        self._post(
            {
                "action": "create",
                "title": "Test",
                "slug": "test",
                "page_type": "content",
                "content": '<p>OK</p><script>alert("xss")</script>',
            }
        )
        page = Page.objects.get(tenant=self.tenant, slug="test")
        assert "<script>" not in page.content
        assert "<p>OK</p>" in page.content

    def test_shop_page_content_not_sanitized(self) -> None:
        """Shop pages don't store content, so sanitization is skipped."""
        self._post(
            {
                "action": "create",
                "title": "Shop",
                "slug": "winkel",
                "page_type": "shop",
                "content": "ignored",
            }
        )
        page = Page.objects.get(tenant=self.tenant, slug="winkel")
        assert page.page_type == Page.TYPE_SHOP


@override_settings(ALLOWED_HOSTS=["*"])
class PageReorderTests(MadeFlowTestCase):
    """Tests voor het herordenen van pagina's."""

    URL = "/settings/paginas/"

    def setUp(self) -> None:
        super().setUp()
        Page.objects.filter(tenant=self.tenant, is_system=True).delete()
        self.p1 = Page.objects.create(
            tenant=self.tenant, title="Eerste", slug="eerste", nav_order=0
        )
        self.p2 = Page.objects.create(
            tenant=self.tenant, title="Tweede", slug="tweede", nav_order=1
        )
        self.p3 = Page.objects.create(tenant=self.tenant, title="Derde", slug="derde", nav_order=2)

    def test_move_down(self) -> None:
        self.client.post(
            self.URL,
            {
                "action": "reorder",
                "page_id": str(self.p1.pk),
                "direction": "down",
            },
        )
        self.p1.refresh_from_db()
        self.p2.refresh_from_db()
        assert self.p2.nav_order < self.p1.nav_order

    def test_move_up(self) -> None:
        self.client.post(
            self.URL,
            {
                "action": "reorder",
                "page_id": str(self.p2.pk),
                "direction": "up",
            },
        )
        self.p1.refresh_from_db()
        self.p2.refresh_from_db()
        assert self.p2.nav_order < self.p1.nav_order

    def test_move_first_up_no_change(self) -> None:
        self.client.post(
            self.URL,
            {
                "action": "reorder",
                "page_id": str(self.p1.pk),
                "direction": "up",
            },
        )
        self.p1.refresh_from_db()
        assert self.p1.nav_order == 0

    def test_move_last_down_no_change(self) -> None:
        self.client.post(
            self.URL,
            {
                "action": "reorder",
                "page_id": str(self.p3.pk),
                "direction": "down",
            },
        )
        self.p3.refresh_from_db()
        assert self.p3.nav_order == 2


@override_settings(ALLOWED_HOSTS=["*"])
class PageLandingTests(MadeFlowTestCase):
    """Tests voor het instellen van de landingspagina."""

    URL = "/settings/paginas/"

    def setUp(self) -> None:
        super().setUp()
        Page.objects.filter(tenant=self.tenant, is_system=True).delete()

    def test_set_landing(self) -> None:
        p1 = Page.objects.create(tenant=self.tenant, title="Home", slug="home", is_landing=True)
        p2 = Page.objects.create(tenant=self.tenant, title="Bakkerij", slug="bakkerij")
        self.client.post(
            self.URL,
            {
                "action": "set_landing",
                "page_id": str(p2.pk),
            },
        )
        p1.refresh_from_db()
        p2.refresh_from_db()
        assert p2.is_landing is True
        assert p1.is_landing is False

    def test_only_one_landing_per_tenant(self) -> None:
        for slug in ["a", "b", "c"]:
            Page.objects.create(tenant=self.tenant, title=slug, slug=slug)
        page_c = Page.objects.get(tenant=self.tenant, slug="c")
        self.client.post(
            self.URL,
            {
                "action": "set_landing",
                "page_id": str(page_c.pk),
            },
        )
        assert Page.objects.filter(tenant=self.tenant, is_landing=True).count() == 1


@override_settings(ALLOWED_HOSTS=["*"])
class SystemPageGuardTests(MadeFlowTestCase):
    """Tests voor systeempagina guards in Settings CRUD."""

    URL = "/settings/paginas/"

    def setUp(self) -> None:
        super().setUp()
        Page.objects.filter(tenant=self.tenant, is_system=True).delete()

    def _post(self, data: dict[str, str]) -> HttpResponse:
        return self.client.post(self.URL, data)  # type: ignore[return-value]

    def test_delete_system_page_via_settings_rejected(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Home", slug="home", is_system=True)
        self._post({"action": "delete", "page_id": str(page.pk)})
        assert Page.objects.filter(pk=page.pk).exists()

    def test_delete_custom_page_via_settings_works(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Agenda", slug="agenda")
        self._post({"action": "delete", "page_id": str(page.pk)})
        assert not Page.objects.filter(pk=page.pk).exists()

    def test_update_system_page_slug_ignored(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant, title="Assortiment", slug="assortiment", is_system=True
        )
        self._post(
            {
                "action": "update",
                "page_id": str(page.pk),
                "title": "Assortiment",
                "slug": "nieuw-slug",
                "meta_description": "",
                "show_in_nav": "on",
                "is_active": "on",
            }
        )
        page.refresh_from_db()
        assert page.slug == "assortiment"

    def test_update_system_page_meta_description_works(self) -> None:
        page = Page.objects.create(tenant=self.tenant, title="Home", slug="home", is_system=True)
        self._post(
            {
                "action": "update",
                "page_id": str(page.pk),
                "title": "Home",
                "slug": "home",
                "meta_description": "Welkom bij onze bakkerij",
                "show_in_nav": "on",
                "is_active": "on",
            }
        )
        page.refresh_from_db()
        assert page.meta_description == "Welkom bij onze bakkerij"

    def test_assortiment_deactivation_rejected(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant,
            title="Assortiment",
            slug="assortiment",
            is_system=True,
            is_active=True,
        )
        self._post(
            {
                "action": "update",
                "page_id": str(page.pk),
                "title": "Assortiment",
                "slug": "assortiment",
                "meta_description": "",
                "show_in_nav": "on",
                # is_active NOT included → checkbox unchecked → False
            }
        )
        page.refresh_from_db()
        assert page.is_active is True


class SeedPagesCommandTests(MadeFlowTestCase):
    """Tests voor het seed_pages management command."""

    def setUp(self) -> None:
        super().setUp()
        Page.objects.filter(tenant=self.tenant, is_system=True).delete()

    def test_creates_all_seed_pages(self) -> None:
        out = StringIO()
        call_command("seed_pages", f"--tenant-id={self.tenant.pk}", stdout=out)
        assert Page.objects.filter(tenant=self.tenant).count() == 7
        assert Page.objects.filter(tenant=self.tenant, is_landing=True).count() == 1
        assert "Done." in out.getvalue()

    def test_idempotent(self) -> None:
        call_command("seed_pages", f"--tenant-id={self.tenant.pk}", stdout=StringIO())
        call_command("seed_pages", f"--tenant-id={self.tenant.pk}", stdout=StringIO())
        assert Page.objects.filter(tenant=self.tenant).count() == 7
