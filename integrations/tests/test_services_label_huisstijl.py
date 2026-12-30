"""Huisstijllabel instellen: form, upload-eisen in twee lagen, voorbeeld, audit (PLAN_HUISSTIJLLABEL)."""

from __future__ import annotations

import shutil
import tempfile
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from integrations.models import LabelHuisstijl
from integrations.services.label_huisstijl import (
    DOEL,
    controleer_versiering,
    huisstijl_van_tenant,
    sla_huisstijl_op,
)
from integrations.services.label_opmaak import _layout_bekend
from integrations.services.label_voorbeeld import voorbeeldlabel

MEDIA = tempfile.mkdtemp()


def png(breedte: int = 148, hoogte: int = 210, naam: str = "tak.png") -> SimpleUploadedFile:
    uit = BytesIO()
    Image.new("RGBA", (breedte, hoogte), (204, 188, 131, 255)).save(uit, format="PNG")
    return SimpleUploadedFile(naam, uit.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=MEDIA)
class HuisstijllabelTests(TwoTenantTestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    # --- service (tweede laag) ----------------------------------------------------------------

    def test_service_weigert_ook_zonder_form(self) -> None:
        with self.assertRaises(ValidationError):
            sla_huisstijl_op(
                tenant=self.tenant,
                actor=self.user,
                aan=True,
                versiering=SimpleUploadedFile("x.png", b"GIF89a"),
            )
        self.assertFalse(LabelHuisstijl.objects.filter(tenant=self.tenant).exists())

    def test_pixelbom_geweigerd(self) -> None:
        with patch_max_pixels(10):
            with self.assertRaises(ValidationError):
                controleer_versiering(png())

    def test_opslaan_zet_aan_bewaart_png_en_voorbeeld(self) -> None:
        huisstijl = sla_huisstijl_op(
            tenant=self.tenant, actor=self.user, aan=True, versiering=png(2000, 2838)
        )
        self.assertTrue(huisstijl.aan)
        self.assertRegex(huisstijl.versiering.name, r"versiering-[0-9a-f]{32}\.png$")
        self.assertIn(f"tenants/{self.tenant.pk}/", huisstijl.versiering.name)
        with huisstijl.versiering.open("rb") as bestand:
            opgeslagen = Image.open(bestand)
            self.assertEqual(opgeslagen.format, "PNG")
            self.assertLessEqual(opgeslagen.size[1], DOEL[1])
        self.assertTrue(huisstijl.voorbeeld)
        log = ActivityLog.objects.get(action="huisstijllabel_gewijzigd")
        self.assertEqual(log.tenant, self.tenant)

    def test_verwijderen_wist_de_versiering(self) -> None:
        sla_huisstijl_op(tenant=self.tenant, actor=self.user, aan=True, versiering=png())
        huisstijl = sla_huisstijl_op(
            tenant=self.tenant, actor=self.user, aan=True, verwijderen=True
        )
        self.assertFalse(huisstijl.versiering)
        self.assertTrue(huisstijl.voorbeeld)

    def test_alleen_de_eigen_tenant(self) -> None:
        sla_huisstijl_op(tenant=self.tenant, actor=self.user, aan=True, versiering=png())
        self.assertFalse(huisstijl_van_tenant(self.other_tenant).aan)

    def test_voorbeeldlabel_wordt_niet_afgeknipt(self) -> None:
        """Het liggende template moet zijn hele breedte tonen, tot en met Franco."""
        import pypdfium2 as pdfium

        from integrations.services.label_opmaak import ANKERS, LIGGEND_B

        beeld = pdfium.PdfDocument(voorbeeldlabel())[0].render(scale=2).to_pil().convert("L")
        # Franco staat in het template op x=354 (liggend); op de staande pagina is dat y = 421 - 354
        x_pt, y_pt = ANKERS["Franco"][1], ANKERS["Franco"][0]
        strook = beeld.crop(
            (int((x_pt - 2) * 2), int((y_pt - 30) * 2), int((x_pt + 12) * 2), int((y_pt + 2) * 2))
        )
        self.assertLess(min(strook.getdata()), 100)
        self.assertGreater(LIGGEND_B, 400)

    def test_voorbeeldlabel_heeft_bekende_layout(self) -> None:
        from pypdf import PdfReader

        self.assertTrue(_layout_bekend(PdfReader(BytesIO(voorbeeldlabel())).pages[0]))


def patch_max_pixels(waarde: int):  # type: ignore[no-untyped-def]
    from unittest.mock import patch

    return patch("integrations.services.label_huisstijl.MAX_PIXELS", waarde)


class SjabloonTests(TwoTenantTestCase):
    def test_sjabloon_is_staand_a5_met_rood_postnl_deel(self) -> None:
        from integrations.services.label_huisstijlvel import A5_H, naar_vel
        from integrations.services.label_voorbeeld import sjabloon_png

        beeld = Image.open(BytesIO(sjabloon_png())).convert("RGB")
        breedte, hoogte = beeld.size
        self.assertAlmostEqual(breedte / hoogte, 148 / 210, places=2)
        schaal = hoogte / A5_H
        links, onder, b, h = naar_vel(40, 90, 41, 91)  # midden in de barcode
        pixel = beeld.getpixel(
            (int((links + b / 2) * schaal), int((A5_H - onder - h / 2) * schaal))
        )
        assert isinstance(pixel, tuple)
        self.assertGreater(int(pixel[0]), int(pixel[1]) + 40)  # rood: hier niet
