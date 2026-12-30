"""Recepten per mail in de checkout (COMMIT_05, docs/features/digitale-download.md).

Twee lagen (ADR-0002): de serializer-validatie (buitendeur) + het fail-closed vangnet
vooraan in ``place_webshop_order``. De regels zitten in ``orders.services.digitaal``.
"""

from __future__ import annotations

import shutil
import tempfile
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.files.base import ContentFile
from django.test import RequestFactory, override_settings

from api.serializers import OrderCreateSerializer
from api.tests._base import OrderCreateEndpointTestBase
from core.models import Tenant
from customers.models import Customer
from orders.models import Order
from orders.services.digitaal import (
    ALLEEN_RECEPTEN_MELDING,
    DAGGRENS_MELDING,
    DAGGRENS_PER_ADRES,
)
from orders.services.webshop_checkout import CheckoutValidationError, place_webshop_order
from products.models import Product, ProductPrice

PDF = b"%PDF-1.4\n%%EOF\n"


class _DigitaalBase(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        self._media = tempfile.mkdtemp()
        self._override = override_settings(MEDIA_ROOT=self._media)
        self._override.enable()
        super().setUp()
        self.recept = self._recept("Speltbrood, recept")

    def tearDown(self) -> None:
        super().tearDown()
        self._override.disable()
        shutil.rmtree(self._media, ignore_errors=True)

    def _recept(self, naam: str, tenant: Tenant | None = None) -> Product:
        product = Product.objects.create(
            name=naam,
            tenant=tenant or self.tenant,
            is_active=True,
            is_digitaal=True,
            vat_category=self.vat_laag,
        )
        product.download_bestand.save("r.pdf", ContentFile(PDF))
        return product

    def _alleen_recept(self, **extra: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "customer_name": "Thuisbakker",
            "customer_email": "thuis@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.recept.pk, "quantity": 1}],
            "fulfilment_type": "digital",
            "payment_method": "mollie",
        }
        data.update(extra)
        return data

    def _gemengd(self) -> dict[str, Any]:
        data = self._pickup_order_data()
        data["lines"].append({"product_id": self.recept.pk, "quantity": 1})
        return data


class OrderCreateSerializerDigitaalTests(_DigitaalBase):
    def _serializer(self, data: dict[str, Any]) -> OrderCreateSerializer:
        request = RequestFactory().post("/api/orders/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return OrderCreateSerializer(data=data, context={"request": request})

    def test_alleen_recept_zonder_datum_of_adres_geldig_en_zonder_betaalwijze(self) -> None:
        serializer = self._serializer(self._alleen_recept())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["payment_method"], "")

    def test_brood_met_digital_ongeldig(self) -> None:
        data = self._alleen_recept()
        data["lines"].append({"product_id": self.product.pk, "quantity": 1})
        serializer = self._serializer(data)
        self.assertFalse(serializer.is_valid())
        self.assertIn(ALLEEN_RECEPTEN_MELDING, str(serializer.errors["lines"]))

    def test_gemengd_afhalen_geldig(self) -> None:
        serializer = self._serializer(self._gemengd())
        self.assertTrue(serializer.is_valid(), serializer.errors)


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CreateOrderDigitaalEndpointTests(_DigitaalBase):
    def test_alleen_recept_201_gratis_digital(self, _mock: MagicMock) -> None:
        # Ook een (per ongeluk) ingevulde prijs maakt het recept niet betaald.
        ProductPrice.objects.create(product=self.recept, category=self.retail, price=Decimal("5"))
        resp = self.client.post("/api/orders/", self._alleen_recept(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(customer__email="thuis@example.com")
        self.assertEqual(order.fulfilment_type, "digital")
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual(order.payment_method, "")
        self.assertIsNone(order.pickup_date)
        self.assertIsNone(order.pickup_location)
        self.assertTrue(order.is_seen)

    def test_minimumbedrag_geldt_niet_voor_alleen_recepten(self, _mock: MagicMock) -> None:
        self.tenant.minimum_order_amount = Decimal("15.00")
        self.tenant.save(update_fields=["minimum_order_amount"])
        resp = self.client.post("/api/orders/", self._alleen_recept(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_gemengd_recept_is_regel_van_nul(self, _mock: MagicMock) -> None:
        ProductPrice.objects.create(product=self.recept, category=self.retail, price=Decimal("5"))
        resp = self.client.post("/api/orders/", self._gemengd(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        order = Order.objects.get(customer__email="test@example.com")
        regel = order.lines.get(product=self.recept)
        self.assertEqual(regel.total_price, Decimal("0.00"))
        self.assertEqual(order.fulfilment_type, "pickup")

    def test_elfde_recept_bestelling_op_een_dag_400(self, _mock: MagicMock) -> None:
        for i in range(DAGGRENS_PER_ADRES):
            recept = self._recept(f"Recept {i}")
            data = self._alleen_recept(lines=[{"product_id": recept.pk, "quantity": 1}])
            resp = self.client.post("/api/orders/", data, format="json")
            self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post("/api/orders/", self._alleen_recept(), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn(DAGGRENS_MELDING, str(resp.json()))

    def test_daggrens_kijkt_niet_naar_hoofdletters(self, _mock: MagicMock) -> None:
        for i in range(DAGGRENS_PER_ADRES):
            recept = self._recept(f"Recept {i}")
            data = self._alleen_recept(lines=[{"product_id": recept.pk, "quantity": 1}])
            self.client.post("/api/orders/", data, format="json")
        resp = self.client.post(
            "/api/orders/", self._alleen_recept(customer_email="THUIS@example.com"), format="json"
        )
        self.assertEqual(resp.status_code, 400)


class PlaceWebshopOrderDigitaalVangnetTests(_DigitaalBase):
    """Vangnet: ook zonder serializer weigert de service, vóór er een klant ontstaat."""

    def test_service_weigert_brood_als_digital(self) -> None:
        data = self._alleen_recept()
        data["lines"].append({"product_id": self.product.pk, "quantity": 1})
        customers_before = Customer.objects.count()
        with self.assertRaises(CheckoutValidationError) as ctx:
            place_webshop_order(
                tenant=self.tenant,
                data=data,
                account=None,
                idempotency_key=None,
                session_key=None,
                build_absolute_uri=lambda path: path,
            )
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(str(ctx.exception), ALLEEN_RECEPTEN_MELDING)
        self.assertEqual(Customer.objects.count(), customers_before)
