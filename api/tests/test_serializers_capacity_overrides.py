"""Unit-tests voor DailyCapacityOverrideSerializer (read-only dag-override)."""

from __future__ import annotations

from datetime import date

from api.serializers.product_mgmt import DailyCapacityOverrideSerializer
from core.test_base import MadeFlowTestCase
from products.models import DailyCapacityOverride, Product


class DailyCapacityOverrideSerializerTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Brood", tenant=self.tenant)

    def test_serializes_date_and_capacity(self) -> None:
        override = DailyCapacityOverride.objects.create(
            product=self.product, date=date(2026, 5, 6), capacity=12, tenant=self.tenant
        )
        data = DailyCapacityOverrideSerializer(override).data
        self.assertEqual(data, {"date": "2026-05-06", "capacity": 12})

    def test_zero_capacity_serialized_as_zero(self) -> None:
        """Nul is een aantal: capacity 0 komt door als 0, niet als leeg/None."""
        override = DailyCapacityOverride.objects.create(
            product=self.product, date=date(2026, 5, 6), capacity=0, tenant=self.tenant
        )
        data = DailyCapacityOverrideSerializer(override).data
        self.assertEqual(data["capacity"], 0)

    def test_fields_are_read_only(self) -> None:
        """Schrijven loopt via de production dag-API; deze serializer valideert niets in."""
        serializer = DailyCapacityOverrideSerializer(data={"date": "2026-05-06", "capacity": 5})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data, {})
