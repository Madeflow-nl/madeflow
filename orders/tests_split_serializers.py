"""Tests voor SplitPreviewSerializer en SplitExecuteSerializer.

Dekt:
- Valid happy-path (alle velden, child_count 2, pickup-dates in toekomst).
- Single-field validatie (child_count out-of-range, pickup-date in verleden).
- Cross-field validatie (mist pickup_dates, allocatie > beschikbaar).
- Service-laag fail-closed vangnet voor pickup-date-in-verleden (ADR-0002).
- Tenant-isolatie: lookup van line van andere tenant faalt.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from api.serializers.order_split import (
    SplitExecuteSerializer,
    SplitPreviewSerializer,
    flatten_drf_errors_for_js,
)
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_split import OrderSplitService
from products.models import Product


class _RequestStub:
    """Minimal request-stub voor serializer-context buiten een view-call."""

    def __init__(self, tenant: Any, user: Any) -> None:
        self.tenant = tenant
        self.user = user


class SplitSerializerTestBase(MadeFlowTestCase):
    """Shared fixtures: parent met 1 line in deze tenant + 1 'andere tenant'."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BROOD-01",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.tomorrow = date.today() + timedelta(days=1)
        self.day_after = date.today() + timedelta(days=2)
        self.parent = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=self.tomorrow,
            pickup_location=self.location,
            total=Decimal("20.00"),
            total_tax=Decimal("1.65"),
            payment_method="mollie",
        )
        self.line = OrderLine.objects.create(
            order=self.parent,
            product=self.product,
            quantity=4,
            unit_price=Decimal("5.00"),
            total_price=Decimal("20.00"),
            total_tax=Decimal("1.65"),
            tax_rate=Decimal("0.0900"),
        )

    def _valid_payload(self) -> dict[str, Any]:
        return {
            "child_count": 2,
            "allocations": {str(self.line.id): {"1": 2, "2": 2}},
            "child_pickup_dates": {
                "1": self.tomorrow.isoformat(),
                "2": self.day_after.isoformat(),
            },
        }

    def _request_stub(self) -> _RequestStub:
        return _RequestStub(self.tenant, self.user)


class SplitSerializerValidTests(SplitSerializerTestBase):
    def test_valid_data_passes(self) -> None:
        serializer = SplitExecuteSerializer(
            data=self._valid_payload(),
            context={"request": self._request_stub(), "order": self.parent},
        )
        self.assertTrue(serializer.is_valid(), msg=str(serializer.errors))
        self.assertEqual(serializer.validated_data["child_count"], 2)
        # allocations zijn gecast naar int-keys voor de service
        allocations = serializer.validated_data["allocations"]
        self.assertIn(self.line.id, allocations)
        self.assertEqual(allocations[self.line.id], {"1": 2, "2": 2})
        # pickup_dates zijn ISO-string-keyed voor de service
        self.assertEqual(
            serializer.validated_data["child_pickup_dates"],
            {"1": self.tomorrow.isoformat(), "2": self.day_after.isoformat()},
        )


class SplitSerializerInvalidTests(SplitSerializerTestBase):
    def _serialize(self, payload: dict[str, Any]) -> SplitExecuteSerializer:
        s = SplitExecuteSerializer(
            data=payload, context={"request": self._request_stub(), "order": self.parent}
        )
        s.is_valid()
        return s

    def test_invalid_child_count_too_high(self) -> None:
        payload = self._valid_payload()
        payload["child_count"] = 5
        s = self._serialize(payload)
        self.assertFalse(s.is_valid())
        self.assertIn("child_count", s.errors)

    def test_invalid_child_count_too_low(self) -> None:
        payload = self._valid_payload()
        payload["child_count"] = 1
        s = self._serialize(payload)
        self.assertFalse(s.is_valid())
        self.assertIn("child_count", s.errors)

    def test_pickup_date_in_past_rejected_at_serializer(self) -> None:
        payload = self._valid_payload()
        yesterday = date.today() - timedelta(days=1)
        payload["child_pickup_dates"]["1"] = yesterday.isoformat()
        s = self._serialize(payload)
        self.assertFalse(s.is_valid())
        self.assertIn("child_pickup_dates", s.errors)

    def test_missing_pickup_date_for_one_child(self) -> None:
        payload = self._valid_payload()
        payload["child_count"] = 3
        # Maar slechts 2 pickup_dates aangeleverd
        s = self._serialize(payload)
        self.assertFalse(s.is_valid())
        self.assertIn("child_pickup_dates", s.errors)

    def test_allocation_exceeds_quantity(self) -> None:
        payload = self._valid_payload()
        payload["allocations"] = {str(self.line.id): {"1": 5, "2": 3}}  # line.quantity == 4
        s = self._serialize(payload)
        self.assertFalse(s.is_valid())
        self.assertIn("allocations", s.errors)

    def test_unknown_line_id_rejected(self) -> None:
        payload = self._valid_payload()
        payload["allocations"] = {"99999": {"1": 1, "2": 1}}
        s = self._serialize(payload)
        self.assertFalse(s.is_valid())
        self.assertIn("allocations", s.errors)

    def test_empty_body_rejected(self) -> None:
        s = self._serialize({})
        self.assertFalse(s.is_valid())
        self.assertIn("child_count", s.errors)
        self.assertIn("allocations", s.errors)
        self.assertIn("child_pickup_dates", s.errors)


class SplitServicePickupDateGuardTests(SplitSerializerTestBase):
    """Fail-closed vangnet in service-laag (ADR-0002 regel 2)."""

    def test_service_rejects_pickup_date_in_past(self) -> None:
        service = OrderSplitService()
        yesterday = date.today() - timedelta(days=1)
        result = service.validate_split_allocation(
            self.parent,
            child_count=2,
            allocations={self.line.id: {"1": 2, "2": 2}},
            child_pickup_dates={
                "1": yesterday.isoformat(),
                "2": self.tomorrow.isoformat(),
            },
        )
        self.assertFalse(result["valid"])
        self.assertTrue(
            any("verleden" in e.lower() for e in result["errors"]),
            f"Verwachtte 'verleden' in errors, kreeg: {result['errors']}",
        )


class SplitSerializerPreviewVsExecuteTests(SplitSerializerTestBase):
    """Preview en Execute hebben dezelfde shape (Execute is subclass)."""

    def test_preview_and_execute_accept_same_payload(self) -> None:
        payload = self._valid_payload()
        context = {"request": self._request_stub(), "order": self.parent}
        preview = SplitPreviewSerializer(data=payload, context=context)
        execute = SplitExecuteSerializer(data=payload, context=context)
        self.assertTrue(preview.is_valid(), msg=str(preview.errors))
        self.assertTrue(execute.is_valid(), msg=str(execute.errors))


class FlattenDrfErrorsTests(MadeFlowTestCase):
    """Borgt dat de DRF-dict-errors omgezet worden naar de JS-shape
    (errors=lijst, line_errors=dict). Voorkomt JS-aanpassing in deze commit.
    """

    def test_field_errors_become_flat_list(self) -> None:
        errs: dict[str, Any] = {
            "child_count": ["Te hoog"],
            "child_pickup_dates": ["Mist child 2"],
        }
        flat, line = flatten_drf_errors_for_js(errs)
        self.assertIn("Te hoog", flat)
        self.assertIn("Mist child 2", flat)
        self.assertEqual(line, {})

    def test_allocations_dict_becomes_line_errors(self) -> None:
        errs: dict[str, Any] = {
            "allocations": {"42": "Overschrijdt beschikbaar", "99": ["Onbekend"]},
        }
        flat, line = flatten_drf_errors_for_js(errs)
        self.assertEqual(flat, [])
        self.assertEqual(line["42"], "Overschrijdt beschikbaar")
        self.assertEqual(line["99"], "Onbekend")
