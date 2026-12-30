"""De webshop-catalogus geeft naast de volle foto de kleine versie mee.

Zie docs/features/snelle-productfotos.md: tegels, mandje en zoeken gebruiken
``image_small``; het productvenster blijft ``image`` gebruiken.
"""

from __future__ import annotations

from django.core.files.storage import default_storage
from django.test import RequestFactory

from api.serializers.webshop_catalog import ProductSerializer
from products.models.product import Product
from products.services import thumbnails
from products.tests_services_thumbnails import ThumbnailTestCase, _photo


class WebshopCatalogImageSmallTest(ThumbnailTestCase):
    def _data(self, product: Product) -> dict[str, object]:
        request = RequestFactory().get("/api/products/")
        return dict(ProductSerializer(product, context={"request": request}).data)

    def test_image_small_is_thumbnail_and_image_stays_full(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.image = _photo()
        product.image_secondary = _photo("tweede.jpg")
        product.save()
        data = self._data(product)
        self.assertTrue(str(data["image_small"]).endswith("-360.webp"))
        self.assertTrue(str(data["image_secondary_small"]).endswith("-360.webp"))
        self.assertTrue(str(data["image"]).endswith(product.image.url))
        self.assertTrue(str(data["image_small"]).startswith("http://testserver/media/"))

    def test_image_small_falls_back_to_full_photo(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        product.image = _photo()
        product.save()
        default_storage.delete(thumbnails.thumbnail_name(product.image.name))
        data = self._data(product)
        self.assertEqual(data["image_small"], data["image"])

    def test_no_photo_gives_none(self) -> None:
        product = Product.objects.create(name="Kaal", tenant=self.tenant)
        data = self._data(product)
        self.assertIsNone(data["image_small"])
        self.assertIsNone(data["image_secondary_small"])
