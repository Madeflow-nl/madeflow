"""Naam en portret van de bakker op de tab Teksten (docs/features/winkelweergave.md)."""

from __future__ import annotations

from io import BytesIO

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from branding.forms import TextenForm
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from core.test_utils import TempMediaMixin

URL = reverse("core:settings_tab", kwargs={"tab": "teksten"})


def _foto(breed: int = 600, hoog: int = 300, naam: str = "bakker.jpg") -> SimpleUploadedFile:
    buf = BytesIO()
    Image.new("RGB", (breed, hoog), color="green").save(buf, format="JPEG")
    return SimpleUploadedFile(naam, buf.getvalue(), content_type="image/jpeg")


@override_settings(BRANDKIT_ENABLED=True)
class BakkerPortretTests(TempMediaMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def _brandkit(self) -> BrandKit:
        cache.clear()
        return BrandKit.objects.get(tenant=self.tenant)

    def test_naam_en_portret_vierkant_opgeslagen(self) -> None:
        self.client.post(
            URL, {"action": "save_texts", "bakker_naam": " Sanne ", "bakker_portret": _foto()}
        )
        bk = self._brandkit()
        self.assertEqual(bk.bakker_naam, "Sanne")
        self.assertTrue(bk.bakker_portret.name.endswith(".webp"), bk.bakker_portret.name)
        with Image.open(bk.bakker_portret) as img:
            self.assertEqual(img.size, (400, 400))

    def test_portret_wissen(self) -> None:
        self.client.post(URL, {"action": "save_texts", "bakker_portret": _foto()})
        self.client.post(URL, {"action": "save_texts", "clear_bakker_portret": "on"})
        self.assertFalse(self._brandkit().bakker_portret)

    def test_geen_afbeelding_geweigerd(self) -> None:
        nep = SimpleUploadedFile("bakker.jpg", b"geen foto", content_type="image/jpeg")
        form = TextenForm({}, {"bakker_portret": nep}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("bakker_portret", form.errors)

    def test_kaart_toont_velden(self) -> None:
        response = self.client.get(URL)
        self.assertContains(response, 'name="bakker_naam"')
        self.assertContains(response, 'name="bakker_portret"')

    def test_tip_aan_en_kop(self) -> None:
        self.client.post(
            URL, {"action": "save_texts", "tip_aan": "on", "tip_kop": " Tip van Sanne "}
        )
        bk = self._brandkit()
        self.assertEqual((bk.tip_aan, bk.tip_kop), (True, "Tip van Sanne"))
        self.client.post(URL, {"action": "save_texts", "tip_kop": ""})
        bk = self._brandkit()
        self.assertEqual((bk.tip_aan, bk.tip_kop), (False, "Tip van de bakker"))

    def test_welkomstteksten_opslaan_en_alleen_zichtbaar_met_welkomstscherm(self) -> None:
        self.assertNotContains(self.client.get(URL), 'name="welkom_intro"')
        self.tenant.welcome_screen_enabled = True
        self.tenant.save(update_fields=["welcome_screen_enabled"])
        self.assertContains(self.client.get(URL), 'name="welkom_intro"')

        self.client.post(
            URL,
            {
                "action": "save_texts",
                "welkom_intro": " Ik bak elke ochtend je brood. ",
                "welkom_bestel_uitleg": "Ons deeg rust een nacht.",
                "maandbericht_tekst": "Stuur me nieuws over de bakkerij.",
            },
        )

        bk = self._brandkit()
        self.assertEqual(bk.welkom_intro, "Ik bak elke ochtend je brood.")
        self.assertEqual(bk.welkom_bestel_uitleg, "Ons deeg rust een nacht.")
        self.assertEqual(bk.maandbericht_tekst, "Stuur me nieuws over de bakkerij.")

    def test_verkooppunten_intro_opslaan_met_standaard_als_voorbeeld(self) -> None:
        from shop.services.verkooppunten import VERKOOP_INTRO

        self.assertContains(self.client.get(URL), f'placeholder="{VERKOOP_INTRO}"')
        self.client.post(
            URL, {"action": "save_texts", "verkooppunten_intro": " Haal je brood bij ons op. "}
        )
        self.assertEqual(self._brandkit().verkooppunten_intro, "Haal je brood bij ons op.")

    def test_welkomstteksten_te_lang_geweigerd(self) -> None:
        form = TextenForm({"welkom_intro": "x" * 301}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("welkom_intro", form.errors)
