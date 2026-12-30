"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation


class PickupLocationEndpointTest(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )

    def test_pickup_locations_returns_200(self) -> None:
        response = self.client.get("/api/pickup-locations/")
        self.assertEqual(response.status_code, 200)

    def test_only_active_locations(self) -> None:
        inactive = PickupLocation.objects.create(
            name="Gesloten", type="shop", is_active=False, tenant=self.tenant
        )
        response = self.client.get("/api/pickup-locations/")
        location_ids = [loc["id"] for loc in response.json()]
        self.assertIn(self.location.id, location_ids)
        self.assertNotIn(inactive.id, location_ids)


class PickupLocationOpenDaysTest(TestCase):
    """Tests for open_days in PickupLocation API."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)

    def test_pickup_locations_response_includes_open_days(self) -> None:
        """GET /api/pickup-locations/ includes open_days in response."""
        location = PickupLocation.objects.create(
            name="Test Location",
            type="shop",
            is_active=True,
            open_days=[1, 2, 3, 4, 5],  # Mon-Fri
            tenant=self.tenant,
        )

        response = self.client.get("/api/pickup-locations/")
        data = response.json()

        self.assertEqual(response.status_code, 200)
        loc_data = next(loc for loc in data if loc["id"] == location.id)
        self.assertIn("open_days", loc_data)
        self.assertEqual(loc_data["open_days"], [1, 2, 3, 4, 5])


class PickupLocationFormattedHoursTest(TestCase):
    """Tests for formatted_opening_hours in PickupLocation API."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)

    def test_opening_hours_returns_formatted_schedule(self) -> None:
        """opening_hours in API response uses formatted_opening_hours property."""
        schedule = {
            "1": {"open": True, "from": "08:00", "until": "17:00"},
            "2": {"open": True, "from": "08:00", "until": "17:00"},
            "3": {"open": False, "from": "", "until": ""},
            "4": {"open": False, "from": "", "until": ""},
            "5": {"open": True, "from": "09:00", "until": "15:00"},
            "6": {"open": False, "from": "", "until": ""},
            "7": {"open": False, "from": "", "until": ""},
        }
        location = PickupLocation.objects.create(
            name="Schedule Test",
            type="shop",
            is_active=True,
            opening_schedule=schedule,
            tenant=self.tenant,
        )

        response = self.client.get("/api/pickup-locations/")
        loc_data = next(loc for loc in response.json() if loc["id"] == location.id)
        self.assertEqual(loc_data["opening_hours"], location.formatted_opening_hours)
        self.assertIn("Ma-Di", loc_data["opening_hours"])

    def test_opening_hours_falls_back_to_free_text(self) -> None:
        """opening_hours falls back to free text when no schedule exists."""
        location = PickupLocation.objects.create(
            name="Fallback Test",
            type="shop",
            is_active=True,
            opening_hours="Ma-Vr 9-17",
            tenant=self.tenant,
        )

        response = self.client.get("/api/pickup-locations/")
        loc_data = next(loc for loc in response.json() if loc["id"] == location.id)
        self.assertEqual(loc_data["opening_hours"], "Ma-Vr 9-17")


class OpenDaysForLocationTenantIsolationTest(TestCase):
    """Test that _get_open_days_for_location only returns locations for the given tenant."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.other_tenant = Tenant.objects.create(
            name="Other Bakery",
            slug="other-bakery",
            domain="other.example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Saturday Market",
            type="market",
            is_active=True,
            open_days=[6],
            tenant=self.tenant,
        )

    def test_returns_open_days_for_own_tenant(self) -> None:
        """Location open_days are returned when tenant matches."""
        from api.views.webshop_dates import _get_open_days_for_location

        result = _get_open_days_for_location(str(self.location.pk), self.tenant)
        self.assertEqual(result, [6])

    def test_returns_none_for_other_tenant(self) -> None:
        """Location is invisible to a different tenant."""
        from api.views.webshop_dates import _get_open_days_for_location

        result = _get_open_days_for_location(str(self.location.pk), self.other_tenant)
        self.assertIsNone(result)


class PickupLocationApiTests(MadeFlowTestCase):
    """Tests for GET /api/pickup-locations/."""

    def setUp(self) -> None:
        super().setUp()
        self.api_client = APIClient()

    def test_excluded_payment_methods_in_response(self) -> None:
        """Location response includes excluded_payment_methods field."""
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Reseller",
            type="reseller",
            is_active=True,
            excluded_payment_methods=["cod"],
        )
        response = self.api_client.get("/api/pickup-locations/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["excluded_payment_methods"], ["cod"])

    def test_empty_excluded_payment_methods_in_response(self) -> None:
        """Location with no exclusions returns empty list."""
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
        )
        response = self.api_client.get("/api/pickup-locations/")
        data = response.json()
        self.assertEqual(data[0]["excluded_payment_methods"], [])


class PickupLocationDayLabelsTest(MadeFlowTestCase):
    """Dagblokjes: één afhaaldag voluit, meerdere dagen kort."""

    def setUp(self) -> None:
        super().setUp()
        self.api_client = APIClient()

    def _labels(self, open_days: list[int]) -> list[str]:
        location = PickupLocation.objects.create(
            tenant=self.tenant, name=f"Locatie {open_days}", is_active=True, open_days=open_days
        )
        data = self.api_client.get("/api/pickup-locations/").json()
        labels: list[str] = next(loc for loc in data if loc["id"] == location.id)["open_day_labels"]
        return labels

    def test_een_dag_voluit(self) -> None:
        self.assertEqual(self._labels([5]), ["vrijdag"])

    def test_meerdere_dagen_kort(self) -> None:
        self.assertEqual(self._labels([4, 6]), ["do", "za"])

    def test_geen_dagen_geen_blokjes(self) -> None:
        self.assertEqual(self._labels([]), [])
