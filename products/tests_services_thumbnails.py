"""Tests voor de kleine versies van productfoto's (docs/features/snelle-productfotos.md)."""

from __future__ import annotations

import os
import shutil
import tempfile
from io import BytesIO

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from core.test_base import MadeFlowTestCase
from core.tests_image_pixel_limit import _png_claiming
from products.models.product import Product
from products.services import thumbnails


def _photo(name: str = "photo.jpg", size: tuple[int, int] = (1200, 900)) -> SimpleUploadedFile:
    """Een JPEG met een kleurverloop, groot genoeg om echt verkleind te worden."""
    img = Image.new("RGB", size)
    pixels = img.load()
    assert pixels is not None  # narrow PixelAccess | None voor mypy
    for x in range(0, size[0], 4):
        for y in range(0, size[1], 4):
            pixels[x, y] = (x % 256, y % 256, (x + y) % 256)
    buffer = BytesIO()
    img.save(buffer, format="JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


class ThumbnailTestCase(MadeFlowTestCase):
    """Basis: eigen MEDIA_ROOT per test, zodat er niets in media/ belandt."""

    def setUp(self) -> None:
        super().setUp()
        self._media_root = tempfile.mkdtemp()
        self._override = override_settings(MEDIA_ROOT=self._media_root)
        self._override.enable()

    def tearDown(self) -> None:
        self._override.disable()
        shutil.rmtree(self._media_root, ignore_errors=True)
        super().tearDown()

    def _product_with_image(self) -> Product:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.image = _photo()
        product.save()
        return product

    def _open(self, name: str) -> Image.Image:
        with default_storage.open(name, "rb") as handle:
            img = Image.open(BytesIO(handle.read()))
            img.load()
        return img


class ThumbnailNameTest(ThumbnailTestCase):
    def test_name_sits_next_to_images_folder_within_tenant(self) -> None:
        self.assertEqual(
            thumbnails.thumbnail_name("tenants/7/products/images/brood_ab12.webp"),
            "tenants/7/products/thumbs/brood_ab12-360.webp",
        )

    def test_double_nested_legacy_path_stays_out_of_images_folder(self) -> None:
        self.assertEqual(
            thumbnails.thumbnail_name("tenants/1/products/images/products/images/brood.webp"),
            "tenants/1/products/thumbs/products/images/brood-360.webp",
        )

    def test_other_folder_puts_thumbs_next_to_it(self) -> None:
        self.assertEqual(
            thumbnails.thumbnail_name("shared/foto/brood.jpg"),
            "shared/thumbs/brood-360.webp",
        )

    def test_name_for_legacy_path_without_tenant(self) -> None:
        self.assertEqual(
            thumbnails.thumbnail_name("products/images/brood.jpg"),
            "products/thumbs/brood-360.webp",
        )


class ThumbnailOnUploadTest(ThumbnailTestCase):
    def test_upload_creates_square_webp_thumbnail(self) -> None:
        product = self._product_with_image()
        small = thumbnails.thumbnail_name(product.image.name)
        self.assertTrue(small.startswith(f"tenants/{self.tenant.pk}/products/thumbs/"))
        self.assertTrue(default_storage.exists(small))
        img = self._open(small)
        self.assertEqual(img.format, "WEBP")
        self.assertEqual(img.size, (thumbnails.THUMB_SIZE, thumbnails.THUMB_SIZE))

    def test_thumbnail_is_smaller_than_full_photo(self) -> None:
        product = self._product_with_image()
        small = thumbnails.thumbnail_name(product.image.name)
        self.assertLess(default_storage.size(small), default_storage.size(product.image.name))

    def test_secondary_image_gets_thumbnail_too(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.image_secondary = _photo("tweede.jpg")
        product.save()
        small = thumbnails.thumbnail_name(product.image_secondary.name)
        self.assertTrue(default_storage.exists(small))
        self.assertEqual(product.image_secondary_small_url, default_storage.url(small))

    def test_replacing_photo_creates_new_thumbnail(self) -> None:
        product = self._product_with_image()
        first = thumbnails.thumbnail_name(product.image.name)
        product.image = _photo("nieuw.jpg")
        product.save()
        second = thumbnails.thumbnail_name(product.image.name)
        self.assertNotEqual(first, second)
        self.assertTrue(default_storage.exists(second))

    def test_save_without_changes_keeps_thumbnail(self) -> None:
        product = self._product_with_image()
        self.assertFalse(thumbnails.ensure_thumbnail(product.image))

    def test_stale_thumbnail_is_regenerated(self) -> None:
        product = self._product_with_image()
        small = thumbnails.thumbnail_name(product.image.name)
        old = os.path.getmtime(default_storage.path(product.image.name)) - 60
        os.utime(default_storage.path(small), (old, old))
        self.assertTrue(thumbnails.ensure_thumbnail(product.image))

    def test_broken_photo_does_not_break_save(self) -> None:
        product = self._product_with_image()
        with default_storage.open(product.image.name, "wb") as handle:
            handle.write(b"geen foto")
        default_storage.delete(thumbnails.thumbnail_name(product.image.name))
        product.name = "Brood (nieuw)"
        with self.assertLogs("products.services.thumbnails", level="WARNING"):
            product.save()
        self.assertEqual(product.image_small_url, product.image.url)

    def test_photo_over_pixel_limit_does_not_break_save(self) -> None:
        product = self._product_with_image()
        with default_storage.open(product.image.name, "wb") as handle:
            handle.write(_png_claiming(12_000, 11_000))
        default_storage.delete(thumbnails.thumbnail_name(product.image.name))
        with self.assertLogs("products.services.thumbnails", level="WARNING"):
            self.assertFalse(thumbnails.ensure_thumbnail_safely(product.image))


class ThumbnailUrlTest(ThumbnailTestCase):
    def test_small_url_points_to_thumbnail(self) -> None:
        product = self._product_with_image()
        small = thumbnails.thumbnail_name(product.image.name)
        self.assertEqual(product.image_small_url, default_storage.url(small))
        self.assertNotEqual(product.image_small_url, product.image.url)

    def test_falls_back_to_full_photo_without_thumbnail(self) -> None:
        product = self._product_with_image()
        default_storage.delete(thumbnails.thumbnail_name(product.image.name))
        self.assertEqual(product.image_small_url, product.image.url)

    def test_none_without_photo(self) -> None:
        product = Product.objects.create(name="Kaal", tenant=self.tenant)
        self.assertIsNone(product.image_small_url)
        self.assertIsNone(product.image_secondary_small_url)

    def test_url_for_name_empty_is_empty(self) -> None:
        self.assertEqual(thumbnails.thumbnail_url_for_name("", default_storage), "")


class ThumbnailRenderTest(ThumbnailTestCase):
    def test_render_square_photo_to_360(self) -> None:
        """De vierkante 800x800 van de upload wordt 360x360."""
        img = Image.new("RGB", (800, 800), (0, 255, 0))
        out = Image.open(BytesIO(thumbnails.render_thumbnail(img)))
        self.assertEqual(out.format, "WEBP")
        self.assertEqual(out.size, (thumbnails.THUMB_SIZE, thumbnails.THUMB_SIZE))

    def test_render_keeps_ratio_of_legacy_non_square_photo(self) -> None:
        """Een oude 800x531-foto wordt niet vierkant: de tegel moet hetzelfde tonen."""
        out = Image.open(BytesIO(thumbnails.render_thumbnail(Image.new("RGB", (800, 531)))))
        self.assertEqual(out.size, (542, 360))

    def test_render_never_upscales_small_photo(self) -> None:
        out = Image.open(BytesIO(thumbnails.render_thumbnail(Image.new("RGB", (200, 264)))))
        self.assertEqual(out.size, (200, 264))

    def test_thumbnail_url_direct(self) -> None:
        product = self._product_with_image()
        self.assertEqual(
            thumbnails.thumbnail_url(product.image),
            default_storage.url(thumbnails.thumbnail_name(product.image.name)),
        )
        self.assertIsNone(thumbnails.thumbnail_url(None))

    def test_ensure_safely_without_photo_is_noop(self) -> None:
        product = Product.objects.create(name="Kaal", tenant=self.tenant)
        self.assertFalse(thumbnails.ensure_thumbnail_safely(product.image))

    def test_is_current_follows_thumbnail(self) -> None:
        product = self._product_with_image()
        self.assertTrue(thumbnails.is_current(product.image))
        default_storage.delete(thumbnails.thumbnail_name(product.image.name))
        self.assertFalse(thumbnails.is_current(product.image))
