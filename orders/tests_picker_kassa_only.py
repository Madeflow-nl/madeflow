"""Borging: de kassa-picker negeert de alleen-kassa-vlag.

Een alleen-kassa-product moet juist WEL aan de balie te kiezen en af te rekenen
zijn; alleen de webshop verbergt het. ``_filter_products`` mag de vlag dus niet
filteren (het gebruikt bewust ``.active()``, geen ``not_kassa_only()``).
"""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from orders.services.picker_query import _filter_products
from products.models import Product, ProductCategory


class PickerIgnoresKassaOnlyTests(MadeFlowTestCase):
    def _picker_ids(self) -> list[int]:
        return list(_filter_products(self.tenant, "").values_list("id", flat=True))

    def test_own_flag_product_still_in_picker(self) -> None:
        product = Product.objects.create(
            name="Balie-brood", tenant=self.tenant, hide_from_webshop=True
        )
        self.assertIn(product.id, self._picker_ids())

    def test_category_flag_product_still_in_picker(self) -> None:
        cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        product = Product.objects.create(name="Taart", tenant=self.tenant)
        product.categories.add(cat)
        self.assertIn(product.id, self._picker_ids())
