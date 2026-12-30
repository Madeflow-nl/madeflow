"""Het werkvel toont het logo van de bakkerij.

Regressie: het logoveld werd twee keer gelezen (eerst voor de maat, daarna voor de
afbeelding zelf). Na de eerste keer was het bestand dicht, de tweede keer faalde, en het
werkvel kwam zonder logo uit de printer met alleen een waarschuwing in de log.
"""

from __future__ import annotations

import tempfile
from io import BytesIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image as PilImage
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image

from core.test_base import MadeFlowTestCase
from production.pdfs import bereiding_v2_werkvel_header as header
from production.pdfs.bereiding_v2_werkvel_styles import USABLE_W
from site_settings.services import get_bakery_settings


def _png() -> bytes:
    buffer = BytesIO()
    PilImage.new("RGB", (120, 40), (204, 188, 131)).save(buffer, format="PNG")
    return buffer.getvalue()


class WerkvelLogoTests(MadeFlowTestCase):
    def test_logo_uit_bestandsveld_wordt_een_bruikbare_afbeelding(self) -> None:
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            settings = get_bakery_settings(self.tenant)
            settings.logo = SimpleUploadedFile("logo.png", _png(), content_type="image/png")
            settings.save()
            with patch.object(header, "get_packbon_logo", return_value=settings.logo):
                afbeelding = header._logo_flowable(self.tenant)
            self.assertIsNotNone(afbeelding)
            assert afbeelding is not None
            # wrap dwingt reportlab het beeld echt in te lezen.
            breedte, hoogte = afbeelding.wrap(400, 400)
            self.assertAlmostEqual(hoogte, header.LOGO_H)
            self.assertAlmostEqual(breedte, header.LOGO_H * 3)

    def test_zonder_logo_geen_afbeelding(self) -> None:
        with patch.object(header, "get_packbon_logo", return_value=None):
            self.assertIsNone(header._logo_flowable(self.tenant))


class WerkvelLogoKolomTests(MadeFlowTestCase):
    """Filmopname 7 dec 2026: een breed woordmerk liep over de bakkerijnaam heen."""

    def _breed_logo(self) -> Image:
        buffer = BytesIO()
        PilImage.new("RGB", (900, 100), (80, 90, 80)).save(buffer, format="PNG")
        buffer.seek(0)
        return Image(buffer, width=header.LOGO_H * 9, height=header.LOGO_H)

    def test_breed_logo_past_in_zijn_kolom(self) -> None:
        logo = self._breed_logo()
        maximum = USABLE_W * header.LOGO_MAX_W
        breedte = header._pas_logo_in(logo, maximum)
        self.assertAlmostEqual(breedte, maximum)
        self.assertAlmostEqual(logo.drawWidth / logo.drawHeight, 9.0)

    def test_kop_geeft_het_logo_een_kolom_van_zijn_eigen_breedte(self) -> None:
        from unittest.mock import MagicMock

        logo = self._breed_logo()
        ctx = MagicMock()
        ctx.bakery_name = "Test Bakker (feature)"
        ctx.summary.total_dough_kg = 361
        stijlen = {"title": ParagraphStyle("t"), "meta": ParagraphStyle("m")}
        with (
            patch.object(header, "_logo_flowable", return_value=logo),
            patch.object(header, "date_range_nl", return_value="8 december 2026"),
        ):
            tabel = header.build_header(ctx, self.tenant, MagicMock(), stijlen)
        kolommen = tabel._colWidths
        self.assertAlmostEqual(kolommen[2], logo.drawWidth)
        self.assertAlmostEqual(sum(kolommen), USABLE_W)
