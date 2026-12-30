"""Tests voor de Redis soft-hold service (orders/services/slot_hold.py)."""

from __future__ import annotations

from datetime import date, time

from django.core.cache import cache

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import PickupLocation
from orders.services import slot_hold


class SlotHoldTests(TwoTenantTestCase):
    """Claim/extend/release/count met cache-isolatie per test."""

    SLOT_DATE = date(2026, 6, 8)
    SLOT_START = time(10, 0)

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel A",
        )
        self.other_location = PickupLocation.objects.create(
            tenant=self.other_tenant,
            name="Winkel B",
        )

    def _claim(
        self,
        session_key: str,
        *,
        tenant: Tenant | None = None,
        location: PickupLocation | None = None,
    ) -> bool:
        return slot_hold.claim_hold(
            tenant or self.tenant,
            location or self.location,
            self.SLOT_DATE,
            self.SLOT_START,
            session_key,
        )

    def test_claim_hold_happy(self) -> None:
        self.assertTrue(self._claim("sess-a"))

    def test_claim_hold_same_session_idempotent(self) -> None:
        self.assertTrue(self._claim("sess-a"))
        self.assertTrue(self._claim("sess-a"))
        self.assertEqual(
            slot_hold.active_holds_count(
                self.tenant, self.location, self.SLOT_DATE, self.SLOT_START
            ),
            1,
        )

    def test_different_sessions_both_hold(self) -> None:
        self.assertTrue(self._claim("sess-a"))
        self.assertTrue(self._claim("sess-b"))
        self.assertEqual(
            slot_hold.active_holds_count(
                self.tenant, self.location, self.SLOT_DATE, self.SLOT_START
            ),
            2,
        )

    def test_extend_hold_existing_and_absent(self) -> None:
        self._claim("sess-a")
        self.assertTrue(
            slot_hold.extend_hold(
                self.tenant, self.location, self.SLOT_DATE, self.SLOT_START, "sess-a"
            )
        )
        self.assertFalse(
            slot_hold.extend_hold(
                self.tenant, self.location, self.SLOT_DATE, self.SLOT_START, "ghost"
            )
        )

    def test_release_hold_frees_slot(self) -> None:
        self._claim("sess-a")
        slot_hold.release_hold(
            self.tenant, self.location, self.SLOT_DATE, self.SLOT_START, "sess-a"
        )
        self.assertEqual(
            slot_hold.active_holds_count(
                self.tenant, self.location, self.SLOT_DATE, self.SLOT_START
            ),
            0,
        )
        # Een andere sessie kan daarna gewoon claimen.
        self.assertTrue(self._claim("sess-b"))

    def test_active_holds_count_three_sessions(self) -> None:
        for sk in ("sess-a", "sess-b", "sess-c"):
            self._claim(sk)
        self.assertEqual(
            slot_hold.active_holds_count(
                self.tenant, self.location, self.SLOT_DATE, self.SLOT_START
            ),
            3,
        )

    def test_tenant_isolation(self) -> None:
        self._claim("sess-a")
        self._claim("sess-x", tenant=self.other_tenant, location=self.other_location)
        self.assertEqual(
            slot_hold.active_holds_count(
                self.tenant, self.location, self.SLOT_DATE, self.SLOT_START
            ),
            1,
        )
        self.assertEqual(
            slot_hold.active_holds_count(
                self.other_tenant, self.other_location, self.SLOT_DATE, self.SLOT_START
            ),
            1,
        )
