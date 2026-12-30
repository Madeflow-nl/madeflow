"""End-to-end: tenant-feature-flag uit = 100% backwards-compatible (COMMIT_10).

Een bakkerij die de tijdsblokken-feature uitzet (of nooit aanzet) mag NERGENS een
afhaaltijd zien - ook niet voor een order die historisch nog een
``pickup_time_start`` heeft. Deze test loopt langs de plekken waar het slot
zichtbaar zou kunnen worden: bestellijst, pakbon, mail, orderdetail (info-row +
edit-kaart), checkout-beschikbaarheid. De instellingen-tab blijft wel bereikbaar
(anders kan de tenant de feature nooit aanzetten).
"""

from __future__ import annotations

import io
from datetime import date, time
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.context import build_order_confirmation_context
from orders.models import Order, OrderLine, PickupLocation, PickupSlot
from orders.packing_slip_context import _pickup_time_window
from orders.services.slot_availability import list_slots_for
from products.models import Product

MONDAY = date(2026, 6, 8)  # isoweekday 1


def _norm(s: str) -> str:
    return "".join((s or "").lower().split())


class FeatureFlagOffTests(MadeFlowTestCase):
    """Tenant-flag UIT, maar een locatie met blokken en een order met historische tijd."""

    def setUp(self) -> None:
        super().setUp()
        # Feature staat UIT op tenant-niveau (default), locatie heeft nog wel config.
        self.tenant.time_slots_enabled = False
        self.tenant.save(update_fields=["time_slots_enabled"])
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
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            pickup_date=MONDAY,
            pickup_location=self.location,
            pickup_time_start=time(10, 0),  # historische tijd
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("4.00"),
            total_price=Decimal("8.00"),
        )

    def test_list_pickup_time_empty(self) -> None:
        resp = self.client.get(
            reverse("orders:api_list"),
            {"from": MONDAY.isoformat(), "to": MONDAY.isoformat(), "show_all": "true"},
        )
        self.assertEqual(resp.status_code, 200)
        items = resp.json()["items"]
        item = next(i for i in items if i["id"] == self.order.id)
        self.assertEqual(item["pickup_time"], "")

    def test_pakbon_helper_empty(self) -> None:
        self.assertEqual(_pickup_time_window(self.order), "")

    def test_pakbon_pdf_no_tijdsblok(self) -> None:
        from pypdf import PdfReader

        resp = self.client.get(f"/orders/{self.order.id}/packing-slip/?format=pdf")
        self.assertEqual(resp.status_code, 200)
        text = "\n".join(
            (p.extract_text() or "") for p in PdfReader(io.BytesIO(resp.content)).pages
        )
        self.assertNotIn("tijdsblok", _norm(text))

    def test_mail_context_empty(self) -> None:
        ctx = build_order_confirmation_context(self.order)
        self.assertEqual(ctx["pickup_time_window"], "")

    def test_detail_no_afhaaltijd_or_slot_field(self) -> None:
        resp = self.client.get(reverse("orders:detail", kwargs={"order_id": self.order.id}))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertNotIn("Afhaaltijd", html)  # read-only info-row gated
        self.assertNotIn("Tijdsblok", html)  # edit-kaart slot-veld gated

    def test_checkout_no_slots(self) -> None:
        self.assertEqual(list_slots_for(self.tenant, self.location, MONDAY), [])

    def test_settings_tab_still_visible(self) -> None:
        resp = self.client.get(reverse("core:settings_tab", kwargs={"tab": "tijdsblokken"}))
        self.assertEqual(resp.status_code, 200)


class FeatureOnLocationOffTests(MadeFlowTestCase):
    """Tenant-flag AAN, maar geen enkele locatie met blokken -> idem geen slot-UI."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel B", time_slots_enabled=False, is_active=True
        )

    def test_checkout_no_slots_when_location_off(self) -> None:
        self.assertEqual(list_slots_for(self.tenant, self.location, MONDAY), [])
