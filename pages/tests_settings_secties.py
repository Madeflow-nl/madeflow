"""Tests voor het beheer van blokken in het Pagina's-tabblad.

Wat hier vastligt: elke actie loopt langs een form, blokken van een andere
bakkerij zijn onbereikbaar, en elke wijziging komt in het activiteitenlog.
"""

from __future__ import annotations

import io
from typing import Any

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from pages.models import Page, PageSection


class SectieBeheerTest(MadeFlowTestCase):
    """Toevoegen, bijwerken, verplaatsen, verbergen en verwijderen."""

    def setUp(self) -> None:
        super().setUp()
        UserModel = get_user_model()
        self.eigenaar = UserModel.objects.create_user(
            username="eigenaar", email="eigenaar@example.com", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(
            user=self.eigenaar, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.client.force_login(self.eigenaar)
        self.url = reverse("core:settings_tab", kwargs={"tab": "paginas"})
        self.page = Page.objects.create(
            tenant=self.tenant, title="Bakkerij", slug="bakkerij-test", page_type=Page.TYPE_CONTENT
        )

    def _blok(self, **velden: Any) -> PageSection:
        return PageSection.objects.create(tenant=self.tenant, page=self.page, **velden)

    def test_blok_toevoegen(self) -> None:
        self.client.post(
            self.url,
            {"action": "sectie_create", "page_id": self.page.pk, "section_type": "tekst_foto"},
        )

        blok = PageSection.objects.get(page=self.page)
        self.assertEqual(blok.section_type, PageSection.TYPE_TEKST_FOTO)

    def test_toegevoegd_blok_komt_onderaan(self) -> None:
        self._blok(order=1)

        self.client.post(
            self.url, {"action": "sectie_create", "page_id": self.page.pk, "section_type": "tekst"}
        )

        volgorde = list(PageSection.objects.filter(page=self.page).values_list("order", flat=True))
        self.assertEqual(volgorde, [1, 2])

    def test_onbekend_bloktype_wordt_geweigerd(self) -> None:
        self.client.post(
            self.url,
            {"action": "sectie_create", "page_id": self.page.pk, "section_type": "raket"},
        )

        self.assertEqual(PageSection.objects.filter(page=self.page).count(), 0)

    def test_blok_bijwerken(self) -> None:
        blok = self._blok()

        self.client.post(
            self.url,
            {
                "action": "sectie_update",
                "section_id": blok.pk,
                "kicker": "Uit de bakkerij",
                "heading": "Brood is om te delen",
                "body": "<p>Wij bakken elke ochtend.</p>",
                "image_alt": "",
                "link_url": "",
                "link_text": "",
            },
        )

        blok.refresh_from_db()
        self.assertEqual(blok.heading, "Brood is om te delen")
        self.assertEqual(blok.kicker, "Uit de bakkerij")
        self.assertIn("Wij bakken elke ochtend.", blok.body)

    @staticmethod
    def _foto() -> SimpleUploadedFile:
        buf = io.BytesIO()
        Image.new("RGB", (10, 10), color="red").save(buf, format="PNG")
        return SimpleUploadedFile(
            name="brood.png", content=buf.getvalue(), content_type="image/png"
        )

    def test_foto_bij_het_openingsbeeld_wordt_bewaard(self) -> None:
        """Het openingsbeeld toont een foto, dus moet die er ook in kunnen."""
        blok = self._blok(section_type=PageSection.TYPE_HERO)

        self.client.post(
            self.url,
            {
                "action": "sectie_update",
                "section_id": blok.pk,
                "kicker": "",
                "heading": "Voor mensen die van brood houden",
                "body": "",
                "image": self._foto(),
                "image_alt": "Broden op een plank",
                "link_url": "",
                "link_text": "",
            },
        )

        blok.refresh_from_db()
        self.assertTrue(blok.image)
        self.assertEqual(blok.image_alt, "Broden op een plank")

    def test_het_openingsbeeld_krijgt_een_fotoveld_in_de_editor(self) -> None:
        """Zonder veld in het scherm kan de bakker de foto niet kiezen."""
        blok = self._blok(section_type=PageSection.TYPE_HERO)

        antwoord = self.client.get(self.url)

        self.assertContains(antwoord, f'id="image-{blok.pk}"')

    def test_knoptekst_zonder_bestemming_wordt_geweigerd(self) -> None:
        blok = self._blok()

        self.client.post(
            self.url,
            {
                "action": "sectie_update",
                "section_id": blok.pk,
                "kicker": "",
                "heading": "",
                "body": "",
                "image_alt": "",
                "link_url": "",
                "link_text": "Lees meer",
            },
        )

        blok.refresh_from_db()
        self.assertEqual(blok.link_text, "")

    def test_blok_verbergen_en_weer_tonen(self) -> None:
        blok = self._blok()

        self.client.post(self.url, {"action": "sectie_toggle", "section_id": blok.pk})
        blok.refresh_from_db()
        self.assertFalse(blok.is_active)

        self.client.post(self.url, {"action": "sectie_toggle", "section_id": blok.pk})
        blok.refresh_from_db()
        self.assertTrue(blok.is_active)

    def test_blok_verplaatsen(self) -> None:
        eerste = self._blok(order=1, heading="Eerste")
        tweede = self._blok(order=2, heading="Tweede")

        self.client.post(
            self.url, {"action": "sectie_reorder", "section_id": tweede.pk, "direction": "up"}
        )

        koppen = list(
            PageSection.objects.filter(page=self.page)
            .order_by("order")
            .values_list("heading", flat=True)
        )
        self.assertEqual(koppen, ["Tweede", "Eerste"])
        eerste.refresh_from_db()
        self.assertEqual(eerste.order, 2)

    def test_verplaatsen_voorbij_de_rand_doet_niets(self) -> None:
        blok = self._blok(order=1)

        self.client.post(
            self.url, {"action": "sectie_reorder", "section_id": blok.pk, "direction": "up"}
        )

        blok.refresh_from_db()
        self.assertEqual(blok.order, 1)

    def test_blok_verwijderen(self) -> None:
        blok = self._blok()

        self.client.post(self.url, {"action": "sectie_delete", "section_id": blok.pk})

        self.assertFalse(PageSection.objects.filter(pk=blok.pk).exists())

    def test_elke_wijziging_komt_in_het_activiteitenlog(self) -> None:
        from core.models import ActivityLog

        self.client.post(
            self.url, {"action": "sectie_create", "page_id": self.page.pk, "section_type": "tekst"}
        )

        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="page_section_created").exists()
        )


class SectieTenantIsolatieTest(MadeFlowTestCase):
    """Een blok van een andere bakkerij is onbereikbaar, ook met het juiste id."""

    def setUp(self) -> None:
        super().setUp()
        UserModel = get_user_model()
        self.eigenaar = UserModel.objects.create_user(
            username="eigenaar2",
            email="eigenaar2@example.com",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=self.eigenaar, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.client.force_login(self.eigenaar)
        self.url = reverse("core:settings_tab", kwargs={"tab": "paginas"})

        self.andere_tenant = Tenant.objects.create(
            name="Andere Bakkerij", slug="andere-bak", domain="andere-bak.nl"
        )
        andere_pagina = Page.objects.create(
            tenant=self.andere_tenant,
            title="Van de buren",
            slug="buren",
            page_type=Page.TYPE_CONTENT,
        )
        self.vreemd_blok = PageSection.objects.create(
            tenant=self.andere_tenant, page=andere_pagina, heading="Niet van jou"
        )

    def test_bijwerken_van_een_vreemd_blok_doet_niets(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "sectie_update",
                "section_id": self.vreemd_blok.pk,
                "kicker": "",
                "heading": "Gekaapt",
                "body": "",
                "image_alt": "",
                "link_url": "",
                "link_text": "",
            },
        )

        self.vreemd_blok.refresh_from_db()
        self.assertEqual(self.vreemd_blok.heading, "Niet van jou")

    def test_verwijderen_van_een_vreemd_blok_doet_niets(self) -> None:
        self.client.post(self.url, {"action": "sectie_delete", "section_id": self.vreemd_blok.pk})

        self.assertTrue(PageSection.objects.filter(pk=self.vreemd_blok.pk).exists())

    def test_blok_toevoegen_aan_een_vreemde_pagina_doet_niets(self) -> None:
        vreemde_pagina = Page.objects.get(tenant=self.andere_tenant, slug="buren")

        self.client.post(
            self.url,
            {"action": "sectie_create", "page_id": vreemde_pagina.pk, "section_type": "tekst"},
        )

        self.assertEqual(PageSection.objects.filter(page=vreemde_pagina).count(), 1)
