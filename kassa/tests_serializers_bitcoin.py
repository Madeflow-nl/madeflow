"""Tests voor de buitendeur van de bitcoin-toonbankbetaling (serializer).

Losse validatie zonder HTTP: welke payload komt binnen, welke wordt geweigerd.
De view eromheen staat in ``kassa/tests_bitcoin.py``.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from core.test_base import MadeFlowTestCase
from kassa.serializers import BitcoinStartSerializer, PickupBitcoinStartSerializer


class BitcoinStartSerializerTests(MadeFlowTestCase):
    """Buitendeur-validatie los van HTTP."""

    def test_geldige_payload(self) -> None:
        s = BitcoinStartSerializer(
            data={"lines": [{"product_id": 1, "quantity": 2}], "idempotency_key": str(uuid4())}
        )
        self.assertTrue(s.is_valid(), s.errors)

    def test_lege_regels_ongeldig(self) -> None:
        s = BitcoinStartSerializer(data={"lines": [], "idempotency_key": str(uuid4())})
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_zonder_idempotentiesleutel_ongeldig(self) -> None:
        s = BitcoinStartSerializer(data={"lines": [{"product_id": 1, "quantity": 1}]})
        self.assertFalse(s.is_valid())
        self.assertIn("idempotency_key", s.errors)

    def test_method_veld_wordt_genegeerd(self) -> None:
        # Geen methode-keuze aan de buitendeur: de knop betekent bitcoin.
        s = BitcoinStartSerializer(
            data={
                "lines": [{"product_id": 1, "quantity": 1}],
                "idempotency_key": str(uuid4()),
                "method": "contant",
            }
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertNotIn("method", s.validated_data)


class PickupBitcoinStartSerializerTests(MadeFlowTestCase):
    """Buitendeur voor bitcoin tegen een bestaande afhaal-order."""

    def setUp(self) -> None:
        super().setUp()
        from datetime import date
        from decimal import Decimal

        from django.utils import timezone

        from orders.models import Order, PickupLocation

        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            payment_method="cod",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )

    def _serializer(self, **data: object) -> PickupBitcoinStartSerializer:
        # De buitendeur leest de tenant uit de request; een lichte stub volstaat.
        request = SimpleNamespace(tenant=self.tenant)
        return PickupBitcoinStartSerializer(data=data, context={"request": request})

    def test_geldige_afhaalorder(self) -> None:
        s = self._serializer(order_id=self.order.pk)
        self.assertTrue(s.is_valid(), s.errors)

    def test_onbekende_order_ongeldig(self) -> None:
        s = self._serializer(order_id=999999)
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)

    def test_expected_total_is_optioneel(self) -> None:
        from decimal import Decimal

        s = self._serializer(order_id=self.order.pk, expected_total=Decimal("12.50"))
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["expected_total"], Decimal("12.50"))
