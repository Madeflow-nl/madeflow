"""Tests voor GET /api/checkout-config/slots/ (publiek slot-availability endpoint)."""

from __future__ import annotations

from datetime import time

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Tenant
from orders.models import PickupLocation, PickupSlot

URL = "/api/checkout-config/slots/"
SLOT_DATE = "2026-06-08"  # maandag (isoweekday 1)


@override_settings(RATELIMIT_ENABLE=False)
class SlotAvailabilityEndpointTests(TestCase):
    """GET-endpoint: lijst, feature-gates, foutafhandeling, permissions."""

    def setUp(self) -> None:
        self.client = APIClient()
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

    def test_returns_slot_list(self) -> None:
        resp = self.client.get(URL, {"location_id": str(self.location.pk), "date": SLOT_DATE})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["start"], "10:00")
        self.assertEqual(data[0]["end"], "11:00")
        self.assertEqual(data[0]["available_count"], 5)
        self.assertFalse(data[0]["is_full"])

    def test_empty_when_location_feature_off(self) -> None:
        self.location.time_slots_enabled = False
        self.location.save(update_fields=["time_slots_enabled"])
        resp = self.client.get(URL, {"location_id": str(self.location.pk), "date": SLOT_DATE})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), [])

    def test_empty_when_tenant_feature_off(self) -> None:
        self.tenant.time_slots_enabled = False
        self.tenant.save(update_fields=["time_slots_enabled"])
        resp = self.client.get(URL, {"location_id": str(self.location.pk), "date": SLOT_DATE})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), [])

    def test_unknown_location_404(self) -> None:
        resp = self.client.get(URL, {"location_id": "999999", "date": SLOT_DATE})
        self.assertEqual(resp.status_code, 404)

    def test_invalid_date_400(self) -> None:
        resp = self.client.get(URL, {"location_id": str(self.location.pk), "date": "geen-datum"})
        self.assertEqual(resp.status_code, 400)

    def test_missing_params_400(self) -> None:
        resp = self.client.get(URL, {"location_id": str(self.location.pk)})
        self.assertEqual(resp.status_code, 400)

    def test_allow_any_no_login(self) -> None:
        # APIClient is niet ingelogd; publiek endpoint moet gewoon antwoorden.
        resp = self.client.get(URL, {"location_id": str(self.location.pk), "date": SLOT_DATE})
        self.assertEqual(resp.status_code, 200)


@override_settings(RATELIMIT_ENABLE=True)
class SlotAvailabilityRateLimitTests(TestCase):
    """Rate-limit (30/min/IP) slaat aan bij overschrijding."""

    def setUp(self) -> None:
        self.client = APIClient()
        cache.clear()
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True
        )

    def test_rate_limit_blocks_after_threshold(self) -> None:
        # django_ratelimit met block=True blokkeert via PermissionDenied (403).
        params = {"location_id": str(self.location.pk), "date": SLOT_DATE}
        statuses = [self.client.get(URL, params).status_code for _ in range(31)]
        self.assertIn(403, statuses)
        self.assertEqual(statuses[0], 200)
