"""``weergavenaam``: de naam waarmee een melding een product noemt, variant erbij."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from products.models import Product
from products.services.stock_layer import weergavenaam


class WeergavenaamTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.koffie = Product.objects.create(
            tenant=self.tenant, name="Colombia", is_active=True, vat_category=self.vat_laag
        )

    def test_los_product_is_zijn_naam(self) -> None:
        self.assertEqual(weergavenaam(self.koffie), "Colombia")

    def test_variant_krijgt_de_familienaam_ervoor(self) -> None:
        zak = Product.objects.create(
            tenant=self.tenant,
            name="Colombia kilozak",
            parent=self.koffie,
            variant_name="1 kg",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.assertEqual(weergavenaam(zak), "Colombia 1 kg")

    def test_variant_zonder_variantnaam_houdt_eigen_naam(self) -> None:
        zak = Product.objects.create(
            tenant=self.tenant,
            name="Colombia los",
            parent=self.koffie,
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.assertEqual(weergavenaam(zak), "Colombia los")
