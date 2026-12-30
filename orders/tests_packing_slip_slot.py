"""Tests voor het tijdsblok op de pakbon-PDF (COMMIT_9).

Dekt de context-helper (`_pickup_time_window`) en de gerenderde PDF-meta-regel
"Tijdsblok: 10:00 - 11:00". Een order zonder slot mag de regel NIET tonen.
"""

from __future__ import annotations

import io
from datetime import date, time
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation, PickupSlot
from orders.packing_slip_context import _pickup_time_window
from products.models import Product

# Maandag 8 juni 2026 (isoweekday 1).
MONDAY = date(2026, 6, 8)


def _norm(s: str) -> str:
    """Collapse whitespace (pypdf-extractie introduceert rare spaties/linebreaks)."""
    return "".join((s or "").lower().split())


class PackingSlipSlotTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True, is_active=True
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )
        self.product = Product.objects.create(tenant=self.tenant, name="Brood")

    def _make_order(self, *, pickup_time_start: time | None) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            pickup_date=MONDAY,
            pickup_location=self.location,
            pickup_time_start=pickup_time_start,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("4.00"),
            total_price=Decimal("8.00"),
        )
        return order

    def test_helper_with_slot(self) -> None:
        order = self._make_order(pickup_time_start=time(10, 0))
        self.assertEqual(_pickup_time_window(order), "10:00 - 11:00")

    def test_helper_without_slot(self) -> None:
        order = self._make_order(pickup_time_start=None)
        self.assertEqual(_pickup_time_window(order), "")

    def _pdf_text(self, order: Order) -> str:
        from pypdf import PdfReader

        resp = self.client.get(f"/orders/{order.id}/packing-slip/?format=pdf")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b"%PDF"))
        reader = PdfReader(io.BytesIO(resp.content))
        return "\n".join((p.extract_text() or "") for p in reader.pages)

    def test_pdf_contains_tijdsblok_line(self) -> None:
        order = self._make_order(pickup_time_start=time(10, 0))
        norm = _norm(self._pdf_text(order))
        self.assertIn("tijdsblok", norm)
        self.assertIn("10:00-11:00", norm)

    def test_pdf_without_slot_has_no_tijdsblok_line(self) -> None:
        order = self._make_order(pickup_time_start=None)
        norm = _norm(self._pdf_text(order))
        self.assertNotIn("tijdsblok", norm)
