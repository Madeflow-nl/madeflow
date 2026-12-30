"""Tests voor de upload-validators (B4, #9): content boven extensie.

Borgt dat magic-byte-validatie en de Pillow-verificatie kwaadaardige uploads weren
en geldige bestanden doorlaten. Pure validators, geen DB nodig.
"""

from __future__ import annotations

import io
from unittest import TestCase

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from core.validators import (
    sniff_upload_kind,
    validate_pakbon_upload,
    validate_recipe_upload,
    validate_uploaded_image,
    validate_uploaded_video,
)


def _image_bytes(fmt: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), "white").save(buf, format=fmt)
    return buf.getvalue()


# Echte, door Pillow te openen afbeeldingen.
_PNG = _image_bytes("PNG")
_JPEG = _image_bytes("JPEG")
_GIF = _image_bytes("GIF")
_WEBP = _image_bytes("WEBP")
# Echte PDF- en xlsx-headers (Pillow wordt hier niet aangeroepen).
_PDF = b"%PDF-1.4\n%minimal\n"
_XLSX = b"PK\x03\x04" + b"\x00" * 32
# Kwaadaardig / fout.
_SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
_EXE = b"MZ\x90\x00" + b"\x00" * 32  # Windows-executable
_CORRUPT_JPEG = b"\xff\xd8\xff" + b"niet echt een plaatje"  # geldige magic, kapotte inhoud


# Video: mp4 heeft 'ftyp' op byte 4, webm begint met de EBML-header.
_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
_WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x82\x84webm" + b"\x00" * 32
_MOV = b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 32  # iPhone-filmpje, speelt niet overal
_MKV = b"\x1a\x45\xdf\xa3\x9f\x42\x82\x88matroska" + b"\x00" * 32


def _upload(content: bytes, name: str) -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content)


class SniffUploadKindTests(TestCase):
    def test_detects_real_types(self) -> None:
        self.assertEqual(sniff_upload_kind(_upload(_PNG, "x.png")), "png")
        self.assertEqual(sniff_upload_kind(_upload(_JPEG, "x.jpg")), "jpeg")
        self.assertEqual(sniff_upload_kind(_upload(_GIF, "x.gif")), "gif")
        self.assertEqual(sniff_upload_kind(_upload(_WEBP, "x.webp")), "webp")
        self.assertEqual(sniff_upload_kind(_upload(_PDF, "x.pdf")), "pdf")
        self.assertEqual(sniff_upload_kind(_upload(_XLSX, "x.xlsx")), "xlsx")

    def test_svg_and_unknown(self) -> None:
        self.assertEqual(sniff_upload_kind(_upload(_SVG, "x.svg")), "svg")
        self.assertEqual(sniff_upload_kind(_upload(_EXE, "x.jpg")), "unknown")

    def test_extension_does_not_fool_sniffer(self) -> None:
        """Een .png-naam op exe-inhoud wordt niet als png gezien."""
        self.assertEqual(sniff_upload_kind(_upload(_EXE, "foto.png")), "unknown")


class ValidateUploadedImageTests(TestCase):
    def test_real_images_pass(self) -> None:
        for content, name in (
            (_PNG, "a.png"),
            (_JPEG, "a.jpg"),
            (_GIF, "a.gif"),
            (_WEBP, "a.webp"),
        ):
            validate_uploaded_image(_upload(content, name))  # geen exception

    def test_svg_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            validate_uploaded_image(_upload(_SVG, "payload.svg"))

    def test_renamed_exe_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            validate_uploaded_image(_upload(_EXE, "virus.jpg"))

    def test_corrupt_jpeg_fails_pillow(self) -> None:
        """Geldige JPEG-magic maar kapotte inhoud sneuvelt op de Pillow-verify."""
        with self.assertRaises(ValidationError):
            validate_uploaded_image(_upload(_CORRUPT_JPEG, "x.jpg"))

    def test_pdf_is_not_an_image(self) -> None:
        with self.assertRaises(ValidationError):
            validate_uploaded_image(_upload(_PDF, "x.pdf"))


class ValidateRecipeUploadTests(TestCase):
    def test_excel_image_pdf_pass(self) -> None:
        validate_recipe_upload(_upload(_XLSX, "recept.xlsx"))
        validate_recipe_upload(_upload(_PNG, "recept.png"))
        validate_recipe_upload(_upload(_PDF, "recept.pdf"))

    def test_svg_and_exe_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            validate_recipe_upload(_upload(_SVG, "recept.svg"))
        with self.assertRaises(ValidationError):
            validate_recipe_upload(_upload(_EXE, "recept.xlsx"))


class ValidatePakbonUploadTests(TestCase):
    def test_image_and_pdf_pass(self) -> None:
        validate_pakbon_upload(_upload(_JPEG, "pakbon.jpg"))
        validate_pakbon_upload(_upload(_PDF, "pakbon.pdf"))

    def test_excel_not_allowed_for_pakbon(self) -> None:
        """Pakbon accepteert geen Excel (alleen foto/PDF)."""
        with self.assertRaises(ValidationError):
            validate_pakbon_upload(_upload(_XLSX, "pakbon.xlsx"))

    def test_svg_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            validate_pakbon_upload(_upload(_SVG, "pakbon.svg"))


class ValidateUploadedVideoTests(TestCase):
    """Een welkomstfilmpje: alleen mp4 of webm, en niet groter dan het maximum."""

    def test_mp4_en_webm_mogen(self) -> None:
        validate_uploaded_video(_upload(_MP4, "welkom.mp4"))
        validate_uploaded_video(_upload(_WEBM, "welkom.webm"))

    def test_sniffer_herkent_video(self) -> None:
        self.assertEqual(sniff_upload_kind(_upload(_MP4, "x.bin")), "mp4")
        self.assertEqual(sniff_upload_kind(_upload(_WEBM, "x.bin")), "webm")

    def test_hernoemde_exe_met_mp4_extensie_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            validate_uploaded_video(_upload(_EXE, "welkom.mp4"))

    def test_quicktime_en_matroska_zijn_geen_mp4_of_webm(self) -> None:
        for inhoud, naam in ((_MOV, "welkom.mp4"), (_MKV, "welkom.webm")):
            with self.subTest(naam=naam), self.assertRaises(ValidationError):
                validate_uploaded_video(_upload(inhoud, naam))

    def test_extensie_moet_mp4_of_webm_zijn(self) -> None:
        with self.assertRaises(ValidationError):
            validate_uploaded_video(_upload(_MP4, "welkom.mov"))

    def test_afbeelding_is_geen_video(self) -> None:
        with self.assertRaises(ValidationError):
            validate_uploaded_video(_upload(_JPEG, "welkom.mp4"))

    def test_te_groot_filmpje_geweigerd(self) -> None:
        from core.validators import MAX_VIDEO_BYTES

        groot = _MP4 + b"\x00" * MAX_VIDEO_BYTES
        with self.assertRaisesRegex(ValidationError, "groter dan"):
            validate_uploaded_video(_upload(groot, "welkom.mp4"))
