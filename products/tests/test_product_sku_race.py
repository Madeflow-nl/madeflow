"""Tests voor race-bestendige SKU-toekenning in ``Product.save()``.

Gelijktijdige inserts kunnen dezelfde SKU genereren (check-then-insert race).
De savepoint-retry in ``_save_with_generated_sku`` herstelt dat met een verse
SKU i.p.v. een IntegrityError (unique_tenant_sku) naar buiten te gooien.
"""

from __future__ import annotations

from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from products.models import Product


class ProductSkuRaceTests(MadeFlowTestCase):
    def _make(self, name: str) -> Product:
        return Product.objects.create(tenant=self.tenant, name=name)

    def test_sequential_skus_are_unique(self) -> None:
        a = self._make("A")
        b = self._make("B")
        c = self._make("C")
        self.assertEqual([a.sku, b.sku, c.sku], ["SKU-0001", "SKU-0002", "SKU-0003"])

    def test_collision_retries_with_fresh_sku(self) -> None:
        first = self._make("Eerste")
        self.assertEqual(first.sku, "SKU-0001")

        # Forceer: eerst de al-bestaande SKU (botsing), dan een verse.
        with patch.object(Product, "_generate_sku", side_effect=["SKU-0001", "SKU-0099"]):
            second = Product(tenant=self.tenant, name="Tweede")
            second.save()

        self.assertEqual(second.sku, "SKU-0099")
        self.assertEqual(Product.objects.filter(tenant=self.tenant).count(), 2)
