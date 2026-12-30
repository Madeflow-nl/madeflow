"""De catalogusimport zet het productgewicht via ``zet_productgetallen`` (COMMIT_R11d)."""

from __future__ import annotations

import copy
from unittest.mock import patch

from core.test_base import TwoTenantTestCase
from products.models import Product
from products.services.catalog_import import importeer_catalogus
from products.tests.test_services_catalog_import import CATALOGUS
from recipes.services import productgewicht


class CatalogusImportProductgetallenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.price_category.is_default = True
        self.price_category.save(update_fields=["is_default"])

    def _import(self, data: dict) -> None:  # type: ignore[type-arg]
        importeer_catalogus(self.tenant, copy.deepcopy(data), toepassen=True, actor=self.user)

    def test_nieuw_en_gewijzigd_gewicht_via_de_service(self) -> None:
        with patch(
            "recipes.services.productgewicht.zet_productgetallen",
            wraps=productgewicht.zet_productgetallen,
        ) as service:
            self._import(CATALOGUS)
        self.assertEqual(service.call_count, 3)  # hoofdproduct en twee varianten
        self.assertEqual(Product.objects.get(sku="BOOT-COL-B250").weight_grams, 250)

        gewijzigd = copy.deepcopy(CATALOGUS)
        gewijzigd["producten"][0]["varianten"][0]["gewicht_g"] = 300
        with patch(
            "recipes.services.productgewicht.zet_productgetallen",
            wraps=productgewicht.zet_productgetallen,
        ) as service:
            self._import(gewijzigd)
        self.assertEqual(service.call_count, 1)
        self.assertEqual(Product.objects.get(sku="BOOT-COL-B250").weight_grams, 300)
        self.assertEqual(Product.objects.get(sku="BOOT-COL-E1000").weight_grams, 1000)
