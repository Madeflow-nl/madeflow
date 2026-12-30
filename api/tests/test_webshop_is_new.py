"""Regressie-guard: de webshop-catalog-serializer stuurt `is_new` o.b.v. is_new_until.

Borgt de bron-koppeling van de "Nieuw"-badge (COMMIT_2 tonen-als-nieuw): de webshop
leest `product.is_new`, dat 1-op-1 op de model-property hangt. Als iemand later de
serializer aanraakt en `is_new` per ongeluk loskoppelt, faalt deze test.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Tenant
from products.models import PriceCategory, Product, ProductPrice


@override_settings(ROOT_URLCONF="shop.urls")
class WebshopIsNewSerializerTest(TestCase):
    """De catalog-serializer-output (`/api/products/`) reflecteert is_new_until."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        if not self.retail.is_default:
            self.retail.is_default = True
            self.retail.save(update_fields=["is_default"])

    def _make_product(self, name: str, sku: str, is_new_until: date | None) -> Product:
        product = Product.objects.create(
            name=name,
            sku=sku,
            weight_grams=500,
            tenant=self.tenant,
            is_new_until=is_new_until,
        )
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("3.50"))
        return product

    def _is_new_for(self, sku: str) -> bool:
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)
        row = next(p for p in response.json() if p["sku"] == sku)
        return bool(row["is_new"])

    def test_future_date_is_new_true(self) -> None:
        """is_new_until in de toekomst → is_new=True in de serializer-output."""
        self._make_product("Nieuw brood", "NB-001", timezone.localdate() + timedelta(days=10))
        self.assertTrue(self._is_new_for("NB-001"))

    def test_expired_date_is_new_false(self) -> None:
        """is_new_until in het verleden → is_new=False."""
        self._make_product("Oud brood", "OB-001", timezone.localdate() - timedelta(days=1))
        self.assertFalse(self._is_new_for("OB-001"))

    def test_null_date_is_new_false(self) -> None:
        """Geen is_new_until → is_new=False."""
        self._make_product("Gewoon brood", "GB-001", None)
        self.assertFalse(self._is_new_for("GB-001"))
