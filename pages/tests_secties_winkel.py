"""Tests voor de blokken van een winkel-homepage: welkom, categorieen en nieuw.

Wat hier vastligt: de drie types zijn toe te voegen, alleen het welkomblok neemt
portret, filmpje en ondertekening over, een filmpje zonder portret kan niet (aan de
buitendeur en in het model), en een vervalst filmpje komt er niet in.
"""

from __future__ import annotations

import io
from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from pages.models import Page, PageSection

_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32


def _portret() -> SimpleUploadedFile:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buf, format="JPEG")
    return SimpleUploadedFile("jan.jpg", buf.getvalue(), content_type="image/jpeg")


def _filmpje(inhoud: bytes = _MP4) -> SimpleUploadedFile:
    return SimpleUploadedFile("welkom.mp4", inhoud, content_type="video/mp4")


class WinkelBlokkenBeheerTest(MadeFlowTestCase):
    """Toevoegen en bijwerken via het Pagina's-tabblad."""

    def setUp(self) -> None:
        super().setUp()
        eigenaar = get_user_model().objects.create_user(
            username="eigenaar", email="eigenaar@example.com", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=eigenaar, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.force_login(eigenaar)
        self.url = reverse("core:settings_tab", kwargs={"tab": "paginas"})
        self.page = Page.objects.create(
            tenant=self.tenant, title="Welkom", slug="welkom-test", page_type=Page.TYPE_CONTENT
        )

    def _welkom(self) -> PageSection:
        return PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_WELKOM
        )

    def _bijwerken(self, blok: PageSection, **velden: Any) -> None:
        data: dict[str, Any] = {"action": "sectie_update", "section_id": blok.pk}
        data.update(velden)
        self.client.post(self.url, data)

    def test_drie_nieuwe_types_zijn_toe_te_voegen(self) -> None:
        for soort in ("welkom", "categorieen", "nieuw"):
            self.client.post(
                self.url,
                {"action": "sectie_create", "page_id": self.page.pk, "section_type": soort},
            )

        soorten = set(
            PageSection.objects.filter(page=self.page).values_list("section_type", flat=True)
        )
        self.assertEqual(soorten, {"welkom", "categorieen", "nieuw"})

    def test_categorieen_en_nieuw_vullen_zichzelf(self) -> None:
        for soort in (PageSection.TYPE_CATEGORIEEN, PageSection.TYPE_NIEUW):
            self.assertTrue(PageSection(section_type=soort).vult_zichzelf)

    def test_welkom_neemt_portret_filmpje_en_ondertekening_over(self) -> None:
        blok = self._welkom()

        self._bijwerken(blok, ondertekening="Jan Hoekje", portret=_portret(), video=_filmpje())

        blok.refresh_from_db()
        self.assertEqual(blok.ondertekening, "Jan Hoekje")
        self.assertTrue(blok.portret)
        self.assertTrue(blok.video)
        self.assertIn(f"tenants/{self.tenant.pk}/pages/video/", blok.video.name)

    def test_filmpje_zonder_portret_wordt_geweigerd(self) -> None:
        blok = self._welkom()

        self._bijwerken(blok, video=_filmpje())

        blok.refresh_from_db()
        self.assertFalse(blok.video)

    def test_filmpje_erbij_en_portret_weg_wordt_geweigerd(self) -> None:
        blok = self._welkom()
        self._bijwerken(blok, portret=_portret())

        self._bijwerken(blok, video=_filmpje(), clear_portret="1")

        blok.refresh_from_db()
        self.assertTrue(blok.portret)
        self.assertFalse(blok.video)

    def test_vervalst_filmpje_wordt_geweigerd(self) -> None:
        blok = self._welkom()
        exe = b"MZ\x90\x00" + b"\x00" * 32

        self._bijwerken(blok, portret=_portret(), video=_filmpje(exe))

        blok.refresh_from_db()
        self.assertFalse(blok.video)

    def test_ander_blok_negeert_welkomvelden(self) -> None:
        blok = PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_TEKST
        )

        self._bijwerken(blok, ondertekening="Jan Hoekje", portret=_portret())

        blok.refresh_from_db()
        self.assertEqual(blok.ondertekening, "")
        self.assertFalse(blok.portret)

    def test_welkomblok_van_andere_bakkerij_is_onbereikbaar(self) -> None:
        andere = Tenant.objects.create(
            name="Andere Bakkerij", slug="andere-bak", domain="andere-bak.nl"
        )
        andere_pagina = Page.objects.create(
            tenant=andere, title="Elders", slug="elders", page_type=Page.TYPE_CONTENT
        )
        blok = PageSection.objects.create(
            tenant=andere, page=andere_pagina, section_type=PageSection.TYPE_WELKOM
        )

        self._bijwerken(blok, ondertekening="Inbreker")

        blok.refresh_from_db()
        self.assertEqual(blok.ondertekening, "")


class WelkomModelVangnetTest(MadeFlowTestCase):
    """De regel staat ook in het model, voor code die de buitendeur overslaat."""

    def test_model_weigert_filmpje_zonder_portret(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant, title="Welkom", slug="welkom-model", page_type=Page.TYPE_CONTENT
        )
        blok = PageSection(
            tenant=self.tenant, page=page, section_type=PageSection.TYPE_WELKOM, video=_filmpje()
        )

        with self.assertRaises(ValidationError):
            blok.clean()
