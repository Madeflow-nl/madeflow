"""Auto-gesplitst uit api/tests_product_api.py (3.2.4b, 2026-05-03)."""

from __future__ import annotations

from decimal import Decimal

from api.tests._base import ProductAPITestBase, _url
from products.models import (
    Product,
    ProductPrice,
)


class ProductImageRaceConditionAPITest(ProductAPITestBase):
    """Tests for image/price race condition fix."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Image Race Test", sku="IR-001", tenant=self.tenant
        )

    def test_patch_prices_does_not_overwrite_image(self) -> None:
        """Een prijs-only PATCH mag het image veld niet overschrijven."""
        # Simuleer een image door het veld direct te vullen
        self.product.image = "products/images/test.jpg"
        self.product.save()

        # Prijs-only PATCH (geen image in request)
        resp = self.api.patch(
            _url(self.product.pk),
            {"category": self.retail_cat.pk, "price": "5.00", "is_available": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)

        self.product.refresh_from_db()
        self.assertEqual(str(self.product.image), "products/images/test.jpg")

    def test_patch_image_preserves_prices(self) -> None:
        """Een image-only PATCH mag bestaande prijzen niet verwijderen."""
        ProductPrice.objects.create(
            product=self.product, category=self.retail_cat, price=Decimal("6.50")
        )

        # Simuleer image upload door veld direct te zetten (geen multipart nodig)
        self.product.image = "products/images/upload.jpg"
        self.product.save()

        # PATCH met alleen naam (simuleert non-price field update)
        resp = self.api.patch(
            _url(self.product.pk),
            {"name": "Image Race Test"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)

        # Prijs moet nog bestaan
        self.assertEqual(
            ProductPrice.objects.filter(product=self.product, category=self.retail_cat).count(), 1
        )

    def test_product_image_url_in_api_response(self) -> None:
        """Image URL in API response moet /media/ bevatten."""
        self.product.image = "products/images/brood.jpg"
        self.product.save()

        data = self.api.get(_url(self.product.pk)).json()
        self.assertIn(
            "/media/",
            data["image"],
            f"Image URL moet /media/ bevatten maar is '{data['image']}'",
        )


class ProductImageRemoveAPITest(ProductAPITestBase):
    """Verwijderen in het productformulier stuurt ``null``: de server wist dan de foto."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Rochers", sku="IR-002", tenant=self.tenant)
        self.product.image = "products/images/hoofd.webp"
        self.product.image_secondary = "products/images/tweede.jpg"
        self.product.save()

    def test_null_wist_alleen_de_tweede_foto(self) -> None:
        resp = self.api.patch(_url(self.product.pk), {"image_secondary": None}, format="json")

        self.assertEqual(resp.status_code, 200, resp.json())
        self.product.refresh_from_db()
        self.assertFalse(self.product.image_secondary)
        self.assertEqual(str(self.product.image), "products/images/hoofd.webp")
        self.assertIsNone(resp.json()["image_secondary"])

    def test_null_wist_de_hoofdfoto(self) -> None:
        resp = self.api.patch(_url(self.product.pk), {"image": None}, format="json")

        self.assertEqual(resp.status_code, 200, resp.json())
        self.product.refresh_from_db()
        self.assertFalse(self.product.image)
        self.assertEqual(str(self.product.image_secondary), "products/images/tweede.jpg")
