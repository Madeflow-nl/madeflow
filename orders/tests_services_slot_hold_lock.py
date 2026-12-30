"""Gelijktijdige cacheclaims bewaren IP-grens en sessie/indexconsistentie."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, time
from threading import Barrier, BrokenBarrierError
from unittest.mock import patch

from django.core.cache import cache
from django.db import connections
from django.test import TransactionTestCase

from core.models import Tenant
from orders.models import PickupLocation
from orders.services import slot_hold


class SlotHoldConcurrencyTests(TransactionTestCase):
    """Geen TestCase outer atomic: workers moeten elkaars commits kunnen zien."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant = Tenant.objects.create(name="Slotproef", slug="slotproef")
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Testwinkel")
        self.day = date(2026, 5, 8)
        self.ip = "203.0.113.7"

    def _claim(self, session: str, start: time = time(10)) -> bool:
        return slot_hold.claim_hold(
            tenant=self.tenant,
            location=self.location,
            date=self.day,
            slot_start=start,
            session_key=session,
            client_ip=self.ip,
        )

    def test_serialized_hold_bewaart_ipgrens_bij_overlap(self) -> None:
        self._claim("a")
        self._claim("b")
        original = slot_hold._ip_holds_elsewhere
        overlap = Barrier(2)

        def snapshot(tenant_id: int, client_ip: str, session_key: str) -> int:
            count = original(tenant_id, client_ip, session_key)
            if count < 3:
                # Oude code laat beide snapshots tegelijk passeren. Onder de
                # mutex vervalt deze rendez-vous begrensd; tweede lezer ziet 3.
                try:
                    overlap.wait(timeout=0.3)
                except BrokenBarrierError:
                    pass
            return count

        def run(session: str) -> bool:
            try:
                return self._claim(session)
            finally:
                connections.close_all()

        with patch.object(slot_hold, "_ip_holds_elsewhere", side_effect=snapshot):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(run, ("c", "d")))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(
            slot_hold.active_holds_count(self.tenant, self.location, self.day, time(10)), 3
        )

    def test_serialized_hold_bewaart_een_blok_per_sessie(self) -> None:
        barrier = Barrier(2)

        def choose(start: time) -> bool:
            try:
                barrier.wait(timeout=2)
                return self._claim("zelfde", start)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertTrue(all(pool.map(choose, (time(10), time(11)))))
        count = sum(
            slot_hold.active_holds_count(self.tenant, self.location, self.day, start)
            for start in (time(10), time(11))
        )
        self.assertEqual(count, 1)
