"""Pixelgrens tegen decompressiebommen (BakteamROOD okt 2026, B10).

Synthetische PNG's: een echt 1x1-plaatje waarvan de header gigantische afmetingen
claimt. Het bestand blijft klein; Pillow mag het niet openen als afbeelding.
"""

from __future__ import annotations

import io
import struct
import zlib

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import Image

from core.apps import MAX_IMAGE_PIXELS
from core.validators import validate_uploaded_image


def _png_claiming(width: int, height: int) -> bytes:
    """Een geldige 1x1-PNG met in de IHDR-chunk de opgegeven afmetingen (CRC klopt)."""
    buf = io.BytesIO()
    Image.new("RGB", (1, 1)).save(buf, format="PNG")
    data = bytearray(buf.getvalue())
    ihdr = bytearray(data[12:29])  # type (4) + data (13)
    ihdr[4:12] = struct.pack(">II", width, height)
    data[12:29] = ihdr
    data[29:33] = struct.pack(">I", zlib.crc32(bytes(ihdr)) & 0xFFFFFFFF)
    return bytes(data)


def _upload(content: bytes) -> SimpleUploadedFile:
    return SimpleUploadedFile("foto.png", content, content_type="image/png")


class ImagePixelLimitTests(SimpleTestCase):
    def test_grens_staat_aan(self) -> None:
        self.assertEqual(Image.MAX_IMAGE_PIXELS, MAX_IMAGE_PIXELS)

    def test_bom_ver_boven_de_grens_geweigerd(self) -> None:
        with self.assertRaisesMessage(ValidationError, "te veel pixels"):
            validate_uploaded_image(_upload(_png_claiming(20_000, 20_000)))

    def test_net_boven_de_grens_ook_geweigerd(self) -> None:
        """Tussen 1x en 2x de grens geeft Pillow alleen een waarschuwing; die is een fout."""
        with self.assertRaisesMessage(ValidationError, "te veel pixels"):
            validate_uploaded_image(_upload(_png_claiming(12_000, 11_000)))

    def test_gewone_foto_mag(self) -> None:
        validate_uploaded_image(_upload(_png_claiming(4_000, 3_000)))

    def test_telefoonfotos_van_48_tot_108_mp_mogen(self) -> None:
        for width, height in ((8_064, 6_048), (8_160, 6_120), (12_000, 9_000)):
            with self.subTest(mp=width * height):
                validate_uploaded_image(_upload(_png_claiming(width, height)))
