"""Tests voor de tijdslot-kolom + sort in de bestellingenlijst-API (COMMIT_7a)."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, PickupLocation, PickupSlot


class OrderListSlotColumnTests(MadeFlowTestCase):
    """Tijd-veld in de API-respons, sort en N+1-vangnet."""

    SLOT_DATE = date(2026, 6, 8)  # maandag

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("orders:api_list")
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )
        for start, end in (
            (time(9, 0), time(10, 0)),
            (time(10, 0), time(11, 0)),
            (time(11, 0), time(12, 0)),
        ):
            PickupSlot.objects.create(
                tenant=self.tenant,
                location=self.location,
                weekday=1,
                start_time=start,
                end_time=end,
            )

    def _order(self, start: time | None) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=self.SLOT_DATE,
            pickup_location=self.location,
            pickup_time_start=start,
        )

    def _list(self, **params: str) -> list[dict[str, Any]]:
        # Expliciet venster rond SLOT_DATE (default-venster = [vandaag, zondag]).
        items: list[dict[str, Any]] = self.client.get(
            self.url, {"from": "2026-06-01", "to": "2026-06-30", **params}
        ).json()["items"]
        return items

    def test_field_present_with_window(self) -> None:
        self._order(time(10, 0))
        self.assertEqual(self._list()[0]["pickup_time"], "10:00–11:00")

    def test_field_empty_without_slot(self) -> None:
        self._order(None)
        self.assertEqual(self._list()[0]["pickup_time"], "")

    def test_date_sort_orders_same_day_by_time(self) -> None:
        # Geen aparte tijd-sort: sorteren op datum zet binnen dezelfde dag de
        # tijdslots chronologisch (ochtend eerst), orders zonder tijd achteraan.
        self._order(time(11, 0))
        self._order(None)
        self._order(time(9, 0))
        times = [i["pickup_time"] for i in self._list(sort="pickup_date", dir="desc")]
        self.assertEqual(times[0], "09:00–10:00")
        self.assertEqual(times[1], "11:00–12:00")
        self.assertEqual(times[2], "")

    def test_default_sort_orders_same_day_by_time(self) -> None:
        self._order(time(11, 0))
        self._order(time(9, 0))
        times = [i["pickup_time"] for i in self._list()]
        self.assertEqual(times[0], "09:00–10:00")
        self.assertEqual(times[1], "11:00–12:00")

    def test_no_n_plus_one(self) -> None:
        for _ in range(50):
            self._order(time(10, 0))
        # Vast aantal queries onafhankelijk van het aantal orders: build_slot_lookup
        # is 1 extra query, format_pickup_time_window doet er geen (pure dict-lookup).
        # Zou de display N+1 doen, dan waren het er 50+.
        # 12 -> 14: twee onafhankelijke +1's na de feature-kassa merge:
        # (a) voltooi-herinnering-teller count_for_tenant (get_sidebar_counts),
        # (b) prefetch_related("payments") voor de betaal-status-badge (COMMIT_5).
        # 14 -> 15: heen-zending-prefetch voor de verzendstap per rij (verzendflow COMMIT_09).
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        with self.assertNumQueries(18):
            self.client.get(self.url, {"from": "2026-06-01", "to": "2026-06-30"})


class OrderListSlotColumnIsolationTests(TwoTenantTestCase):
    """Tenant B's orders verschijnen niet in tenant A's lijst."""

    SLOT_DATE = date(2026, 6, 8)

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("orders:api_list")
        for t in (self.tenant, self.other_tenant):
            t.time_slots_enabled = True
            t.save(update_fields=["time_slots_enabled"])
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant, name="B", time_slots_enabled=True
        )
        Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=self.SLOT_DATE,
            pickup_location=self.other_location,
            pickup_time_start=time(10, 0),
        )

    def test_other_tenant_order_not_listed(self) -> None:
        items = self.client.get(self.url).json()["items"]
        self.assertEqual(items, [])
