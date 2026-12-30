"""LabelHuisstijl: veilige default, één per tenant, tenant-isolatie, PNG-check (PLAN_HUISSTIJLLABEL)."""

from __future__ import annotations

from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from integrations.models import LabelHuisstijl
from integrations.models.label_huisstijl import PNG_HANDTEKENING, is_png


def _png_bytes() -> bytes:
    from PIL import Image

    uit = BytesIO()
    Image.new("RGBA", (148, 210), (0, 0, 0, 0)).save(uit, format="PNG")
    return uit.getvalue()


class LabelHuisstijlModelTests(TwoTenantTestCase):
    def test_standaard_uit_en_zonder_versiering(self) -> None:
        huisstijl = LabelHuisstijl.objects.create(tenant=self.tenant)
        self.assertFalse(huisstijl.aan)
        self.assertFalse(huisstijl.versiering)

    def test_een_per_tenant(self) -> None:
        LabelHuisstijl.objects.create(tenant=self.tenant)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            LabelHuisstijl.objects.create(tenant=self.tenant)

    def test_for_tenant_geeft_nooit_die_van_een_ander(self) -> None:
        LabelHuisstijl.objects.create(tenant=self.other_tenant, aan=True)
        self.assertFalse(LabelHuisstijl.objects.for_tenant(self.tenant).exists())

    def test_clean_weigert_niet_png_met_png_extensie(self) -> None:
        huisstijl = LabelHuisstijl(tenant=self.tenant)
        huisstijl.versiering = SimpleUploadedFile("tak.png", b"<svg onload=alert(1)>")
        with self.assertRaises(ValidationError):
            huisstijl.clean()

    def test_clean_accepteert_png(self) -> None:
        huisstijl = LabelHuisstijl(tenant=self.tenant)
        huisstijl.versiering = SimpleUploadedFile("tak.png", _png_bytes())
        huisstijl.clean()

    def test_is_png_kijkt_naar_bytes_en_zet_positie_terug(self) -> None:
        bestand = BytesIO(PNG_HANDTEKENING + b"rest")
        bestand.seek(3)
        self.assertTrue(is_png(bestand))
        self.assertEqual(bestand.tell(), 3)
        self.assertFalse(is_png(BytesIO(b"GIF89a")))
        self.assertFalse(is_png(None))
