"""Tests voor de product-beeldverwerking (niveau 0: EXIF auto-orient).

Verifieert dat ``ImageOps.exif_transpose()`` scheef-geuploade foto's rechtzet
voordat de bestaande center-crop/WebP-conversie draait, en dat foto's zonder
orientatie-tag ongewijzigd door de pijplijn gaan. Zie
``docs/features/foto-rotatie.md``.
"""

from __future__ import annotations

import shutil
import tempfile
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from core.test_base import MadeFlowTestCase
from products.models.product import Product
from products.services import image_processing


def _half_red_half_blue_jpeg(orientation: int | None) -> SimpleUploadedFile:
    """Bouw een 200x200 JPEG: linkerhelft rood, rechterhelft blauw.

    Een verticale kleur-naad maakt de orientatie na rotatie eenduidig te meten.
    ``orientation`` zet, indien niet None, de EXIF-orientatie-flag.
    """
    img = Image.new("RGB", (200, 200), "white")
    pixels = img.load()
    assert pixels is not None  # narrow PixelAccess | None voor mypy
    for x in range(200):
        color = (255, 0, 0) if x < 100 else (0, 0, 255)
        for y in range(200):
            pixels[x, y] = color
    buffer = BytesIO()
    if orientation is None:
        img.save(buffer, format="JPEG")
    else:
        exif = img.getexif()
        exif[image_processing.EXIF_ORIENTATION_TAG] = orientation
        img.save(buffer, format="JPEG", exif=exif)
    buffer.seek(0)
    return SimpleUploadedFile("photo.jpg", buffer.read(), content_type="image/jpeg")


class ProductExifAutoOrientTest(MadeFlowTestCase):
    """Niveau 0: productfoto's komen rechtop binnen via EXIF auto-orient."""

    def setUp(self) -> None:
        super().setUp()
        self._media_root = tempfile.mkdtemp()
        self._override = override_settings(MEDIA_ROOT=self._media_root)
        self._override.enable()

    def tearDown(self) -> None:
        self._override.disable()
        shutil.rmtree(self._media_root, ignore_errors=True)
        super().tearDown()

    def _save_product_with_image(self, orientation: int | None) -> Image.Image:
        """Maak een product met de fixture-foto en geef de opgeslagen WebP terug."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.image = _half_red_half_blue_jpeg(orientation)
        product.save()
        product.image.open("rb")
        out = Image.open(BytesIO(product.image.read()))
        out.load()
        return out

    def _color_at(self, out: Image.Image, xy: tuple[int, int]) -> str:
        """Geef 'red'/'blue' voor een verzadigde pixel, anders een debug-string."""
        px = out.getpixel(xy)
        assert isinstance(px, tuple)
        red, blue = px[0], px[2]
        if red > 150 and blue < 100:
            return "red"
        if blue > 150 and red < 100:
            return "blue"
        return f"other{px}"

    def test_orientation_6_rights_the_photo(self) -> None:
        """Orientatie 6 (90 CW): verticale naad wordt horizontaal, rood boven."""
        out = self._save_product_with_image(orientation=6)
        self.assertEqual(out.format, "WEBP")
        self.assertEqual(out.size, (800, 800))
        self.assertEqual(self._color_at(out, (400, 100)), "red")
        self.assertEqual(self._color_at(out, (400, 700)), "blue")

    def test_orientation_8_rights_the_photo(self) -> None:
        """Orientatie 8 (90 CCW): horizontale naad, blauw boven, rood onder."""
        out = self._save_product_with_image(orientation=8)
        self.assertEqual(self._color_at(out, (400, 100)), "blue")
        self.assertEqual(self._color_at(out, (400, 700)), "red")

    def test_no_exif_tag_is_noop(self) -> None:
        """Zonder EXIF-tag blijft de naad verticaal: transpose is een no-op."""
        out = self._save_product_with_image(orientation=None)
        self.assertEqual(out.size, (800, 800))
        self.assertEqual(self._color_at(out, (100, 400)), "red")
        self.assertEqual(self._color_at(out, (700, 400)), "blue")

    def test_product_keeps_tenant_context(self) -> None:
        """De fixture-flow draait met tenant-context en levert een WebP op."""
        product = Product.objects.create(name="Stokbrood", tenant=self.tenant)
        product.image = _half_red_half_blue_jpeg(orientation=6)
        product.save()
        product.refresh_from_db()
        self.assertEqual(product.tenant, self.tenant)
        self.assertTrue(product.image.name.endswith(".webp"))
