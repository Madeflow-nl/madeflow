"""Tests voor POST /api/checkout-config/slot-hold/ (publiek hold-endpoint)."""

from __future__ import annotations

from datetime import time

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Tenant
from orders.models import PickupLocation, PickupSlot

HOLD_URL = "/api/checkout-config/slot-hold/"
SLOTS_URL = "/api/checkout-config/slots/"
SLOT_DATE = "2026-06-08"  # maandag


@override_settings(RATELIMIT_ENABLE=False)
class SlotHoldEndpointTests(TestCase):
    """Hold claimen/verlengen + tenant-isolatie."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

    def _payload(self) -> dict[str, object]:
        return {"location_id": self.location.pk, "date": SLOT_DATE, "slot_start": "10:00"}

    def test_claim_hold_returns_200(self) -> None:
        resp = APIClient().post(HOLD_URL, self._payload(), format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])

    def test_two_sessions_both_count(self) -> None:
        APIClient().post(HOLD_URL, self._payload(), format="json")
        APIClient().post(HOLD_URL, self._payload(), format="json")
        avail = (
            APIClient().get(SLOTS_URL, {"location_id": self.location.pk, "date": SLOT_DATE}).json()
        )
        self.assertEqual(avail[0]["available_count"], 3)

    def test_same_session_idempotent(self) -> None:
        client = APIClient()
        client.post(HOLD_URL, self._payload(), format="json")
        client.post(HOLD_URL, self._payload(), format="json")
        avail = (
            APIClient().get(SLOTS_URL, {"location_id": self.location.pk, "date": SLOT_DATE}).json()
        )
        self.assertEqual(avail[0]["available_count"], 4)

    def test_invalid_input_400(self) -> None:
        resp = APIClient().post(HOLD_URL, {"location_id": self.location.pk}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_other_tenant_location_404(self) -> None:
        other_tenant = Tenant.objects.create(name="Andere", slug="andere-hold")
        other_location = PickupLocation.objects.create(
            tenant=other_tenant, name="Winkel B", time_slots_enabled=True
        )
        resp = APIClient().post(
            HOLD_URL,
            {"location_id": other_location.pk, "date": SLOT_DATE, "slot_start": "10:00"},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)
