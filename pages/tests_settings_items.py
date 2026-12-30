"""Tests voor het beheer van kaarten en vragen in het Pagina's-tabblad.

Zelfde contract als bij de blokken: elke actie via een form, en items van een
andere bakkerij zijn onbereikbaar.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from pages.models import Page, PageSection, PageSectionItem


class ItemBeheerTest(MadeFlowTestCase):
    """Toevoegen, bijwerken, verplaatsen en verwijderen."""

    def setUp(self) -> None:
        super().setUp()
        UserModel = get_user_model()
        self.eigenaar = UserModel.objects.create_user(
            username="itemuser", email="item@example.com", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(
            user=self.eigenaar, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.client.force_login(self.eigenaar)
        self.url = reverse("core:settings_tab", kwargs={"tab": "paginas"})
        self.page = Page.objects.create(
            tenant=self.tenant, title="Bakkerij", slug="items-beheer", page_type=Page.TYPE_CONTENT
        )
        self.blok = PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_KAARTEN
        )

    def _item(self, titel: str = "Bestel vooraf", **velden: Any) -> PageSectionItem:
        return PageSectionItem.objects.create(
            tenant=self.tenant, section=self.blok, title=titel, **velden
        )

    def test_item_toevoegen(self) -> None:
        self.client.post(
            self.url,
            {"action": "item_create", "section_id": self.blok.pk, "title": "Loop binnen"},
        )

        self.assertEqual(PageSectionItem.objects.get(section=self.blok).title, "Loop binnen")

    def test_toegevoegd_item_komt_onderaan(self) -> None:
        self._item(order=1)

        self.client.post(
            self.url, {"action": "item_create", "section_id": self.blok.pk, "title": "Tweede"}
        )

        volgorde = list(
            PageSectionItem.objects.filter(section=self.blok).values_list("order", flat=True)
        )
        self.assertEqual(volgorde, [1, 2])

    def test_item_bijwerken(self) -> None:
        item = self._item()

        self.client.post(
            self.url,
            {
                "action": "item_update",
                "item_id": item.pk,
                "title": "Bestel vooraf",
                "body": "Twee dagen van tevoren.",
                "link_url": "",
                "link_text": "",
            },
        )

        item.refresh_from_db()
        self.assertIn("Twee dagen van tevoren.", item.body)

    def test_linktekst_zonder_bestemming_wordt_geweigerd(self) -> None:
        item = self._item()

        self.client.post(
            self.url,
            {
                "action": "item_update",
                "item_id": item.pk,
                "title": "Kaart",
                "body": "",
                "link_url": "",
                "link_text": "Lees meer",
            },
        )

        item.refresh_from_db()
        self.assertEqual(item.link_text, "")

    def test_item_verplaatsen(self) -> None:
        eerste = self._item("Eerste", order=1)
        tweede = self._item("Tweede", order=2)

        self.client.post(
            self.url, {"action": "item_reorder", "item_id": tweede.pk, "direction": "up"}
        )

        titels = list(
            PageSectionItem.objects.filter(section=self.blok)
            .order_by("order")
            .values_list("title", flat=True)
        )
        self.assertEqual(titels, ["Tweede", "Eerste"])
        eerste.refresh_from_db()
        self.assertEqual(eerste.order, 2)

    def test_item_verwijderen(self) -> None:
        item = self._item()

        self.client.post(self.url, {"action": "item_delete", "item_id": item.pk})

        self.assertFalse(PageSectionItem.objects.filter(pk=item.pk).exists())

    def test_de_wijziging_komt_in_het_activiteitenlog(self) -> None:
        from core.models import ActivityLog

        self.client.post(
            self.url,
            {"action": "item_create", "section_id": self.blok.pk, "title": "Loop binnen"},
        )

        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, target_type="page_section_item").exists()
        )


class ItemTenantIsolatieTest(MadeFlowTestCase):
    """Een item van een andere bakkerij is onbereikbaar, ook met het juiste id."""

    def setUp(self) -> None:
        super().setUp()
        UserModel = get_user_model()
        self.eigenaar = UserModel.objects.create_user(
            username="itemuser2", email="item2@example.com", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(
            user=self.eigenaar, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.client.force_login(self.eigenaar)
        self.url = reverse("core:settings_tab", kwargs={"tab": "paginas"})

        self.andere = Tenant.objects.create(
            name="Andere Bakkerij", slug="andere-item", domain="andere-item.nl"
        )
        pagina = Page.objects.create(
            tenant=self.andere, title="Buren", slug="buren-it", page_type=Page.TYPE_CONTENT
        )
        blok = PageSection.objects.create(
            tenant=self.andere, page=pagina, section_type=PageSection.TYPE_KAARTEN
        )
        self.vreemd_item = PageSectionItem.objects.create(
            tenant=self.andere, section=blok, title="Niet van jou"
        )
        self.vreemd_blok = blok

    def test_bijwerken_van_een_vreemd_item_doet_niets(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "item_update",
                "item_id": self.vreemd_item.pk,
                "title": "Gekaapt",
                "body": "",
                "link_url": "",
                "link_text": "",
            },
        )

        self.vreemd_item.refresh_from_db()
        self.assertEqual(self.vreemd_item.title, "Niet van jou")

    def test_verwijderen_van_een_vreemd_item_doet_niets(self) -> None:
        self.client.post(self.url, {"action": "item_delete", "item_id": self.vreemd_item.pk})

        self.assertTrue(PageSectionItem.objects.filter(pk=self.vreemd_item.pk).exists())

    def test_toevoegen_aan_een_vreemd_blok_doet_niets(self) -> None:
        self.client.post(
            self.url,
            {"action": "item_create", "section_id": self.vreemd_blok.pk, "title": "Ingeslopen"},
        )

        self.assertEqual(PageSectionItem.objects.filter(section=self.vreemd_blok).count(), 1)
