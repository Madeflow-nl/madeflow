"""COMMIT_3: de webshop-checkout weigert alleen-kassa-producten; de kassa mag ze wel.

Twee lagen (ADR-0002): de serializer-validatie (buitendeur) + het fail-closed
vangnet in ``create_order_view``. De regel hergebruikt ``ProductQuerySet.kassa_only``
(COMMIT_2). ``create_order`` blijft ongemoeid (gedeeld met de kassa).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.test import RequestFactory

from api.serializers import OrderCreateSerializer
from api.tests._base import OrderCreateEndpointTestBase
from core.models import Tenant
from orders.models import Order
from products.models import Product, ProductCategory


class _KassaOnlyBase(OrderCreateEndpointTestBase):
    """Deelt de flag-helpers; ``self.product``/``self.tenant`` komen uit de base."""

    def _flag_product_own(self) -> None:
        self.product.hide_from_webshop = True
        self.product.save(update_fields=["hide_from_webshop"])

    def _flag_product_via_category(self) -> None:
        cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        self.product.categories.add(cat)


class OrderCreateSerializerKassaOnlyTests(_KassaOnlyBase):
    """Buitendeur: dedicated serializer-test (ADR-0002, valid + invalid)."""

    def _serializer(self, data: dict[str, object]) -> OrderCreateSerializer:
        request = RequestFactory().post("/api/orders/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return OrderCreateSerializer(data=data, context={"request": request})

    def test_normal_product_valid(self) -> None:
        serializer = self._serializer(self._pickup_order_data())
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_own_flag_product_invalid(self) -> None:
        self._flag_product_own()
        serializer = self._serializer(self._pickup_order_data())
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)

    def test_category_flag_product_invalid(self) -> None:
        self._flag_product_via_category()
        serializer = self._serializer(self._pickup_order_data())
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)

    def test_other_tenant_kassa_only_not_blocked(self) -> None:
        """Tenant-isolatie: een kassa-only product van een andere tenant valt buiten
        de for_tenant-scope, dus de kassa-only-regel blokkeert deze tenant er niet op.
        (create_order weigert het cross-tenant product later op een andere grond.)
        """
        other = Tenant.objects.create(name="Andere", slug="andere-bk", domain="andere.test")
        other_product = Product.objects.create(
            name="Balie-B", tenant=other, is_active=True, hide_from_webshop=True
        )
        data = self._pickup_order_data()
        data["lines"] = [{"product_id": other_product.pk, "quantity": 1}]
        serializer = self._serializer(data)
        self.assertTrue(serializer.is_valid(), serializer.errors)


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CreateOrderKassaOnlyEndpointTests(_KassaOnlyBase):
    """Endpoint: alleen-kassa-product wordt geweigerd, gewoon product blijft 201."""

    def test_own_flag_blocked_400_no_order(self, _mock: MagicMock) -> None:
        self._flag_product_own()
        before = Order.objects.count()
        resp = self.client.post("/api/orders/", self._pickup_order_data(), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Order.objects.count(), before)

    def test_category_flag_blocked_400(self, _mock: MagicMock) -> None:
        self._flag_product_via_category()
        before = Order.objects.count()
        resp = self.client.post("/api/orders/", self._pickup_order_data(), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Order.objects.count(), before)

    def test_normal_product_still_201(self, _mock: MagicMock) -> None:
        resp = self.client.post("/api/orders/", self._pickup_order_data(), format="json")
        self.assertEqual(resp.status_code, 201)
