"""Kaart "Huisstijllabel" op de tab Koppelingen: zichtbaarheid, opslaan, fouten, sjabloon."""

from __future__ import annotations

import shutil
import tempfile
from io import BytesIO
from typing import Any

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from core.test_base import TwoTenantTestCase
from integrations.models import LabelHuisstijl, VervoerderKoppeling

URL = reverse("core:settings_tab", kwargs={"tab": "koppelingen"})
MEDIA = tempfile.mkdtemp()


def png(breedte: int = 148, hoogte: int = 210) -> SimpleUploadedFile:
    uit = BytesIO()
    Image.new("RGBA", (breedte, hoogte), (204, 188, 131, 255)).save(uit, format="PNG")
    return SimpleUploadedFile("tak.png", uit.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=MEDIA)
class HuisstijllabelKaartTests(TwoTenantTestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def _koppel(self) -> None:
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")

    def _post(self, data: dict[str, Any]) -> Any:
        return self.client.post(URL, {"huisstijllabel": "1", **data}, follow=True)

    def test_aanzetten_met_versiering(self) -> None:
        self._koppel()
        response = self._post({"aan": "on", "versiering": png()})
        self.assertContains(response, "Het huisstijllabel is opgeslagen.")
        huisstijl = LabelHuisstijl.objects.get(tenant=self.tenant)
        self.assertTrue(huisstijl.aan)
        self.assertTrue(huisstijl.versiering)

    def test_liggende_afbeelding_geweigerd(self) -> None:
        self._koppel()
        response = self._post({"aan": "on", "versiering": png(210, 148)})
        self.assertContains(response, "De afbeelding moet staand A5 zijn (verhouding 148 x 210).")
        self.assertFalse(LabelHuisstijl.objects.filter(tenant=self.tenant, aan=True).exists())

    def test_uitzetten(self) -> None:
        self._koppel()
        self._post({"aan": "on"})
        self._post({})
        self.assertFalse(LabelHuisstijl.objects.get(tenant=self.tenant).aan)

    def test_andere_tenant_ziet_en_wijzigt_niets(self) -> None:
        self._koppel()
        self._post({"aan": "on"})
        self.assertFalse(LabelHuisstijl.objects.filter(tenant=self.other_tenant).exists())

    def test_sjabloon_is_een_png(self) -> None:
        response = self.client.get(URL, {"huisstijl_sjabloon": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        beeld = Image.open(BytesIO(response.content))
        self.assertGreater(beeld.size[1], beeld.size[0])

    def test_sjabloon_niet_zonder_inloggen(self) -> None:
        self.client.logout()
        response = self.client.get(URL, {"huisstijl_sjabloon": "1"})
        self.assertNotEqual(response.get("Content-Type"), "image/png")

    def test_zonder_koppeling_geen_kaart(self) -> None:
        self.assertNotContains(self.client.get(URL), "Huisstijllabel gebruiken")

    def test_met_koppeling_kaart_uit(self) -> None:
        self._koppel()
        response = self.client.get(URL)
        self.assertContains(response, "Huisstijllabel gebruiken")
        self.assertContains(response, "Je labels worden het gewone PostNL-label, 4 per A4-vel.")

    def test_voorbeeld_na_aanzetten(self) -> None:
        self._koppel()
        response = self._post({"aan": "on", "versiering": png()})
        self.assertContains(response, "Voorbeeld van het A5-vel met je label")
        self.assertContains(response, "Met je versiering. Zo komt elk pakket uit de printer.")
