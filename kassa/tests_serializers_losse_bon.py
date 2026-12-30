"""Buitendeur voor ``extra_bij_order_id`` (``_ExtraBijOrderSerializer``), ADR-0002.

Gedeeld door de vier start-serializers van de toonbankverkoop; hier getoetst via
``CheckoutSerializer``. Zie ``docs/features/kassa-upsell-gefactureerd.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from kassa.serializers import CheckoutSerializer, PickupEditLinesSerializer
from orders.models import Invoice, Order, PickupLocation
from orders.services.order_edit import INVOICED_LINES_LOCKED


def _afhaal(tenant: Any, customer: Any) -> Order:
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        order_date=timezone.now(),
        pickup_date=timezone.localdate(),
        pickup_location=PickupLocation.objects.create(tenant=tenant, name="Winkel"),
        fulfilment_type="pickup",
        payment_method="mollie",
        total=Decimal("10.00"),
    )


class ExtraBijOrderSerializerTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.afhaal = _afhaal(self.tenant, self.customer)

    def _serializer(self, extra_bij: Any) -> CheckoutSerializer:
        request = MagicMock(tenant=self.tenant)
        data: dict[str, Any] = {
            "lines": [{"product_id": 1, "quantity": 1}],
            "method": "contant",
            "idempotency_key": str(uuid4()),
        }
        if extra_bij is not None:
            data["extra_bij_order_id"] = extra_bij
        return CheckoutSerializer(data=data, context={"request": request})

    def test_zonder_veld_is_none(self) -> None:
        s = self._serializer(None)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIsNone(s.validated_data["extra_bij_order_id"])

    def test_eigen_afhaalorder_geldig(self) -> None:
        s = self._serializer(self.afhaal.pk)
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["extra_bij_order_id"], self.afhaal.pk)

    def test_afhaalorder_van_andere_tenant_ongeldig(self) -> None:
        vreemd = _afhaal(self.other_tenant, self.other_customer)
        s = self._serializer(vreemd.pk)
        self.assertFalse(s.is_valid())
        self.assertIn("extra_bij_order_id", s.errors)

    def test_geannuleerde_order_ongeldig(self) -> None:
        self.afhaal.status = "cancelled"
        self.afhaal.save(update_fields=["status"])
        s = self._serializer(self.afhaal.pk)
        self.assertFalse(s.is_valid())
        self.assertIn("extra_bij_order_id", s.errors)


class PickupEditLinesGefactureerdTests(TwoTenantTestCase):
    """Aantallen/regels van een gefactureerde afhaalorder liggen vast (buitendeur)."""

    def test_gefactureerde_order_weigert_met_duidelijke_melding(self) -> None:
        order = _afhaal(self.tenant, self.customer)
        order.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="KRS-TEST-0111",
            invoice_date=date.today(),
            due_date=date.today(),
            total_excl_vat=Decimal("9.17"),
            total_vat=Decimal("0.83"),
            total_incl_vat=Decimal("10.00"),
        )
        order.save(update_fields=["invoice"])
        s = PickupEditLinesSerializer(
            data={"order_id": order.pk, "lines": [{"line_id": 1, "quantity": 2}]},
            context={"request": MagicMock(tenant=self.tenant)},
        )
        self.assertFalse(s.is_valid())
        self.assertEqual(str(s.errors["order_id"][0]), INVOICED_LINES_LOCKED)
