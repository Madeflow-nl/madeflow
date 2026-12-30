"""Link "Meer over dit product" per product via de product-API (docs/features/winkelweergave.md)."""

from __future__ import annotations

from django.core.exceptions import ValidationError

from api.tests._base import ProductAPITestBase, _url
from products.models import Product, ProductChangeLog


class ProductMeerInfoTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.workshop = Product.objects.create(
            tenant=self.tenant, name="Workshop", is_active=True, vat_category=self.vat_laag
        )

    def test_pad_en_https_opslaan_en_loggen(self) -> None:
        for link in (" /workshop/ ", "https://korenschoof.example/workshop/"):
            with self.subTest(link=link):
                response = self.api.patch(
                    _url(self.workshop.pk), {"meer_info_url": link}, format="json"
                )
                self.assertEqual(response.status_code, 200, response.content)
                self.workshop.refresh_from_db()
                self.assertEqual(self.workshop.meer_info_url, link.strip())
        log = ProductChangeLog.objects.filter(product=self.workshop).latest("pk")
        self.assertIn("meer_info_url", str(log.changes))

    def test_onveilige_links_geweigerd(self) -> None:
        for link in (
            "javascript:alert(1)",
            "//evil.example/",
            "http://korenschoof.example/",
            "workshop",
            "/work shop/",
            "https://",
        ):
            with self.subTest(link=link):
                response = self.api.patch(
                    _url(self.workshop.pk), {"meer_info_url": link}, format="json"
                )
                self.assertEqual(response.status_code, 400)
        self.workshop.refresh_from_db()
        self.assertEqual(self.workshop.meer_info_url, "")

    def test_leeg_mag(self) -> None:
        Product.objects.filter(pk=self.workshop.pk).update(meer_info_url="/workshop/")
        response = self.api.patch(_url(self.workshop.pk), {"meer_info_url": ""}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.workshop.refresh_from_db()
        self.assertEqual(self.workshop.meer_info_url, "")

    def test_vangnet_product_clean(self) -> None:
        self.workshop.meer_info_url = "javascript:alert(1)"
        with self.assertRaises(ValidationError) as ctx:
            self.workshop.clean()
        self.assertIn("meer_info_url", ctx.exception.message_dict)
