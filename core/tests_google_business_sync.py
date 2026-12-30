"""Tests voor de Google-openingstijden-sync (service + inline-trigger + cron).

Dekt: opening_schedule -> regularHours-conversie (dichte dag overgeslagen),
gemockte PATCH van gekoppelde locaties, diff-bewustheid (geen PATCH bij
ongewijzigd), fail-open inline-trigger, fail-closed zonder token, de
vangnet-cron (tenant-gescoped, inactieve config overgeslagen) en extra open
dagen als open specialHours (sluiting wint).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from announcements.models import Announcement
from core.models import GoogleBusinessConfig, Tenant
from core.services.google_business_oauth import store_tokens
from core.services.google_business_sync import (
    blocked_dates_to_special_hours,
    schedule_to_regular_hours,
    sync_location_inline,
    sync_regular_hours,
    sync_special_hours,
    sync_special_hours_inline,
)
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import PickupLocation

# Ma 08:00-17:00, Za 09:00-16:00 open; rest dicht.
SCHEDULE = {
    "1": {"open": True, "from": "08:00", "until": "17:00"},
    "2": {"open": False, "from": "", "until": ""},
    "3": {"open": False, "from": "", "until": ""},
    "4": {"open": False, "from": "", "until": ""},
    "5": {"open": False, "from": "", "until": ""},
    "6": {"open": True, "from": "09:00", "until": "16:00"},
    "7": {"open": False, "from": "", "until": ""},
}


def _ok_response() -> MagicMock:
    resp = MagicMock(status_code=200)
    resp.raise_for_status = lambda: None
    return resp


def _response(status: int) -> MagicMock:
    """Mock-response met dezelfde raise_for_status-belofte als requests."""
    resp = MagicMock(status_code=status)
    if status >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(f"HTTP {status}")
    else:
        resp.raise_for_status = lambda: None
    return resp


def _make_config(tenant: Tenant, *, active: bool = True) -> GoogleBusinessConfig:
    config = GoogleBusinessConfig.objects.create(tenant=tenant, is_active=active)
    # Geldig (niet-verlopen) token zodat get_valid_token geen HTTP doet.
    store_tokens(config, "at-token", "rt-token", expires_in=3600)
    return config


class ScheduleConversionTests(MadeFlowTestCase):
    """opening_schedule -> Google regularHours."""

    def test_skips_closed_days_and_maps_times(self) -> None:
        periods = schedule_to_regular_hours(SCHEDULE)["periods"]
        self.assertEqual(len(periods), 2)  # alleen Ma + Za
        self.assertEqual(periods[0]["openDay"], "MONDAY")
        self.assertEqual(periods[0]["openTime"], {"hours": 8, "minutes": 0})
        self.assertEqual(periods[0]["closeTime"], {"hours": 17, "minutes": 0})
        self.assertEqual(periods[1]["openDay"], "SATURDAY")
        self.assertEqual(periods[1]["closeTime"], {"hours": 16, "minutes": 0})


class SyncRegularHoursTests(MadeFlowTestCase):
    """PATCH-gedrag: push, diff-bewust, fail-closed."""

    @patch("core.services.google_business_sync.requests.patch")
    def test_patches_coupled_location(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        config = _make_config(self.tenant)
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            google_location_name="locations/1",
            opening_schedule=SCHEDULE,
        )
        sync_regular_hours(config)

        self.assertEqual(mock_patch.call_count, 1)
        args, kwargs = mock_patch.call_args
        self.assertIn("locations/1", args[0])
        self.assertEqual(kwargs["params"], {"updateMask": "regularHours"})
        self.assertIn("regularHours", kwargs["json"])
        config.refresh_from_db()
        self.assertIsNotNone(config.last_sync_at)

    @patch("core.services.google_business_sync.requests.patch")
    def test_diff_aware_no_patch_when_unchanged(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        config = _make_config(self.tenant)
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            google_location_name="locations/1",
            opening_schedule=SCHEDULE,
        )
        sync_regular_hours(config)
        sync_regular_hours(config)  # ongewijzigd -> geen tweede PATCH
        self.assertEqual(mock_patch.call_count, 1)

    @patch("core.services.google_business_sync.requests.patch")
    def test_no_token_fail_closed(self, mock_patch: MagicMock) -> None:
        # Config zonder tokens -> get_valid_token raised -> fail-closed.
        config = GoogleBusinessConfig.objects.create(tenant=self.tenant, is_active=True)
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            google_location_name="locations/1",
            opening_schedule=SCHEDULE,
        )
        sync_regular_hours(config)
        mock_patch.assert_not_called()
        config.refresh_from_db()
        self.assertTrue(config.last_error)

    @patch("core.services.google_business_sync.requests.patch")
    def test_per_location_error_sets_last_error_not_fatal(self, mock_patch: MagicMock) -> None:
        mock_patch.side_effect = RuntimeError("google 500")
        config = _make_config(self.tenant)
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            google_location_name="locations/1",
            opening_schedule=SCHEDULE,
        )
        sync_regular_hours(config)  # mag niet raisen
        config.refresh_from_db()
        self.assertIn("mislukt", config.last_error)


class InlineTriggerTests(MadeFlowTestCase):
    """De inline-trigger is fail-open: nooit een exception naar de view."""

    def test_inline_skips_when_not_coupled(self) -> None:
        _make_config(self.tenant)
        loc = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        with patch("core.services.google_business_sync.requests.patch") as mock_patch:
            sync_location_inline(self.tenant, loc)
        mock_patch.assert_not_called()

    def test_inline_swallows_exceptions(self) -> None:
        _make_config(self.tenant)
        loc = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            google_location_name="locations/1",
            opening_schedule=SCHEDULE,
        )
        # Zelfs als de hele sync ontploft mag de inline-trigger niet raisen.
        with patch(
            "core.services.google_business_sync.sync_regular_hours",
            side_effect=RuntimeError("kapot"),
        ):
            sync_location_inline(self.tenant, loc)  # geen exception = geslaagd


class CronCommandTests(TwoTenantTestCase):
    """Vangnet-cron: tenant-gescoped, inactieve config overgeslagen."""

    @patch("core.management.commands.sync_google_business.time.sleep")
    @patch("core.services.google_business_sync.requests.patch")
    def test_syncs_active_skips_inactive(
        self, mock_patch: MagicMock, _mock_sleep: MagicMock
    ) -> None:
        mock_patch.return_value = _ok_response()
        active = _make_config(self.tenant)
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="A",
            google_location_name="locations/1",
            opening_schedule=SCHEDULE,
        )
        inactive = _make_config(self.other_tenant, active=False)
        PickupLocation.objects.create(
            tenant=self.other_tenant,
            name="B",
            google_location_name="locations/2",
            opening_schedule=SCHEDULE,
        )

        call_command("sync_google_business")

        self.assertEqual(mock_patch.call_count, 1)  # alleen de actieve tenant
        active.refresh_from_db()
        inactive.refresh_from_db()
        self.assertIsNotNone(active.last_sync_at)
        self.assertIsNone(inactive.last_sync_at)


def _patched_location_names(mock_patch: MagicMock) -> set[str]:
    """De locatie-resource-namen waarvoor een PATCH is gedaan."""
    return {call.args[0].rsplit("/v1/", 1)[-1] for call in mock_patch.call_args_list}


def _closure(
    tenant: Tenant,
    start: date,
    end: date,
    *,
    locations: list[PickupLocation] | None = None,
) -> Announcement:
    ann = Announcement.objects.create(
        tenant=tenant,
        title="Gesloten",
        body="",
        start_date=start,
        end_date=end,
        blocks_orders=True,
        is_active=True,
    )
    if locations:
        ann.pickup_locations.set(locations)
    return ann


class SpecialHoursConversionTests(MadeFlowTestCase):
    """blocked_dates -> Google specialHours."""

    def test_dates_to_special_hour_periods(self) -> None:
        blocked = {date(2026, 12, 26): "Kerst", date(2026, 12, 25): "Kerst"}
        periods = blocked_dates_to_special_hours(blocked)["specialHourPeriods"]
        self.assertEqual(len(periods), 2)
        # Gesorteerd op datum; hele dag dicht.
        self.assertEqual(
            periods[0],
            {"startDate": {"year": 2026, "month": 12, "day": 25}, "closed": True},
        )


class SyncSpecialHoursTests(MadeFlowTestCase):
    """specialHours-push: venster, scoping, diff-bewust."""

    def setUp(self) -> None:
        super().setUp()
        self.config = _make_config(self.tenant)
        self.today = timezone.localdate()

    def _loc(self, name: str, google: str) -> PickupLocation:
        return PickupLocation.objects.create(
            tenant=self.tenant, name=name, google_location_name=google
        )

    @patch("core.services.google_business_sync.requests.patch")
    def test_pushes_closure_within_window(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        self._loc("A", "locations/A")
        day = self.today + timedelta(days=10)
        _closure(self.tenant, day, day)
        sync_special_hours(self.config)

        self.assertEqual(mock_patch.call_count, 1)
        kwargs = mock_patch.call_args.kwargs
        self.assertEqual(kwargs["params"], {"updateMask": "specialHours"})
        periods = kwargs["json"]["specialHours"]["specialHourPeriods"]
        self.assertEqual(len(periods), 1)

    @patch("core.services.google_business_sync.requests.patch")
    def test_horizon_exactly_120_days(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        self._loc("A", "locations/A")
        day120 = self.today + timedelta(days=120)
        day121 = self.today + timedelta(days=121)
        _closure(self.tenant, day120, day120)
        _closure(self.tenant, day121, day121)
        sync_special_hours(self.config)

        periods = mock_patch.call_args.kwargs["json"]["specialHours"]["specialHourPeriods"]
        self.assertEqual(len(periods), 1)  # dag 120 wel, dag 121 niet
        self.assertEqual(
            periods[0]["startDate"],
            {"year": day120.year, "month": day120.month, "day": day120.day},
        )

    @patch("core.services.google_business_sync.requests.patch")
    def test_location_specific_closure_only_on_that_location(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        loc_a = self._loc("A", "locations/A")
        self._loc("B", "locations/B")
        day = self.today + timedelta(days=5)
        _closure(self.tenant, day, day, locations=[loc_a])
        sync_special_hours(self.config)

        patched = _patched_location_names(mock_patch)
        self.assertIn("locations/A", patched)
        self.assertNotIn("locations/B", patched)  # B heeft geen closure -> geen PATCH

    @patch("core.services.google_business_sync.requests.patch")
    def test_tenant_wide_closure_on_all_coupled(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        self._loc("A", "locations/A")
        self._loc("B", "locations/B")
        day = self.today + timedelta(days=5)
        _closure(self.tenant, day, day)  # geen locaties = tenant-breed
        sync_special_hours(self.config)

        patched = _patched_location_names(mock_patch)
        self.assertEqual(patched, {"locations/A", "locations/B"})

    @patch("core.services.google_business_sync.requests.patch")
    def test_diff_aware_no_patch_when_unchanged(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        self._loc("A", "locations/A")
        day = self.today + timedelta(days=5)
        _closure(self.tenant, day, day)
        sync_special_hours(self.config)
        sync_special_hours(self.config)  # ongewijzigd -> geen tweede PATCH
        self.assertEqual(mock_patch.call_count, 1)

    @patch("core.services.google_business_sync.requests.patch")
    def test_no_closures_no_patch(self, mock_patch: MagicMock) -> None:
        self._loc("A", "locations/A")
        sync_special_hours(self.config)  # nooit closures -> niets te wissen
        mock_patch.assert_not_called()


class SpecialHoursInlineTriggerTests(MadeFlowTestCase):
    """Announcement-trigger: fail-open, no-op zonder config."""

    def test_inline_noop_without_config(self) -> None:
        with patch("core.services.google_business_sync.requests.patch") as mock_patch:
            sync_special_hours_inline(self.tenant)
        mock_patch.assert_not_called()

    def test_inline_swallows_exceptions(self) -> None:
        _make_config(self.tenant)
        PickupLocation.objects.create(
            tenant=self.tenant, name="A", google_location_name="locations/A"
        )
        with patch(
            "core.services.google_business_sync.sync_special_hours",
            side_effect=RuntimeError("kapot"),
        ):
            sync_special_hours_inline(self.tenant)  # geen exception = geslaagd

    def test_announcement_save_triggers_special_sync(self) -> None:
        _make_config(self.tenant)
        PickupLocation.objects.create(
            tenant=self.tenant, name="A", google_location_name="locations/A"
        )
        day = (timezone.localdate() + timedelta(days=5)).isoformat()
        with patch("core.services.google_business_sync.sync_special_hours_inline") as mock_inline:
            resp = self.client.post(
                "/mededelingen/nieuw/",
                {
                    "title": "Vakantie",
                    "body": "Dicht",
                    "start_date": day,
                    "end_date": day,
                    "blocks_orders": "on",
                },
            )
        self.assertEqual(resp.status_code, 302)
        mock_inline.assert_called_once_with(self.tenant)


class TransientGoogleErrorTests(MadeFlowTestCase):
    """Een Google-storing (429/5xx/timeout) is geen kapotte koppeling."""

    def setUp(self) -> None:
        super().setUp()
        self.config = _make_config(self.tenant)
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            google_location_name="locations/1",
            opening_schedule=SCHEDULE,
        )

    @patch("core.services.google_business_sync.time.sleep")
    @patch("core.services.google_business_sync.requests.patch")
    def test_503_wordt_opnieuw_geprobeerd_en_slaagt_alsnog(
        self, mock_patch: MagicMock, mock_sleep: MagicMock
    ) -> None:
        mock_patch.side_effect = [_response(503), _response(503), _ok_response()]
        sync_regular_hours(self.config)

        self.assertEqual(mock_patch.call_count, 3)
        self.assertEqual([c.args[0] for c in mock_sleep.call_args_list], [2, 4])
        self.config.refresh_from_db()
        self.assertEqual(self.config.last_error, "")
        self.assertIn("locations/1", self.config.credentials["regular_hours_hash"])

    @patch("core.services.google_business_sync.time.sleep")
    @patch("core.services.google_business_sync.requests.patch")
    def test_aanhoudende_storing_geeft_zachte_melding_en_bewaart_geen_hash(
        self, mock_patch: MagicMock, mock_sleep: MagicMock
    ) -> None:
        mock_patch.return_value = _response(503)
        sync_regular_hours(self.config)

        self.assertEqual(mock_patch.call_count, 4)  # 1 poging + 3 retries
        self.config.refresh_from_db()
        self.assertIn("tijdelijk niet bereikbaar", self.config.last_error)
        # Geen hash bewaard, zodat de volgende run het vanzelf opnieuw probeert.
        self.assertEqual(self.config.credentials["regular_hours_hash"], {})

    @patch("core.services.google_business_sync.time.sleep")
    @patch("core.services.google_business_sync.requests.patch")
    def test_timeout_telt_als_storing(self, mock_patch: MagicMock, mock_sleep: MagicMock) -> None:
        mock_patch.side_effect = requests.Timeout("te traag")
        sync_regular_hours(self.config)

        self.assertEqual(mock_patch.call_count, 4)
        self.config.refresh_from_db()
        self.assertIn("tijdelijk niet bereikbaar", self.config.last_error)

    @patch("core.services.google_business_sync.time.sleep")
    @patch("core.services.google_business_sync.requests.patch")
    def test_echte_fout_faalt_meteen_hard_zonder_retry(
        self, mock_patch: MagicMock, mock_sleep: MagicMock
    ) -> None:
        mock_patch.return_value = _response(403)
        sync_regular_hours(self.config)

        self.assertEqual(mock_patch.call_count, 1)  # 403 is geen storing
        mock_sleep.assert_not_called()
        self.config.refresh_from_db()
        self.assertIn("mislukt", self.config.last_error)

    @patch("core.services.google_business_sync.time.sleep")
    @patch("core.services.google_business_sync.requests.patch")
    def test_inline_trigger_wacht_niet_op_retries(
        self, mock_patch: MagicMock, mock_sleep: MagicMock
    ) -> None:
        mock_patch.return_value = _response(503)
        location = PickupLocation.objects.get(tenant=self.tenant, name="Winkel")
        sync_location_inline(self.tenant, location)

        self.assertEqual(mock_patch.call_count, 1)  # de bakker wacht op zijn opslaan
        mock_sleep.assert_not_called()


def _special_periods(mock_patch: MagicMock) -> list[dict[str, Any]]:
    """De specialHourPeriods van de (enige) specialHours-PATCH."""
    calls = [
        c for c in mock_patch.call_args_list if c.kwargs["params"]["updateMask"] == "specialHours"
    ]
    assert len(calls) == 1, calls
    periods: list[dict[str, Any]] = calls[0].kwargs["json"]["specialHours"]["specialHourPeriods"]
    return periods


DEC23 = {"year": 2026, "month": 12, "day": 23}
OPEN_DEC23 = {
    "startDate": DEC23,
    "openTime": {"hours": 8, "minutes": 0},
    "endDate": DEC23,
    "closeTime": {"hours": 13, "minutes": 0},
}


class SyncExtraOpenDayTests(FrozenTimeMixin, MadeFlowTestCase):
    """Extra open dagen gaan als open specialHours mee (voorbeeld: wo 23 dec 08:00-13:00)."""

    FIXED_NOW = datetime(2026, 11, 15, 9, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.config = _make_config(self.tenant)

    def _loc(self, extra: dict[str, dict[str, str]], **kwargs: Any) -> PickupLocation:
        return PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            google_location_name="locations/A",
            open_days=[4, 5, 6, 7],
            extra_open_days=extra,
            **kwargs,
        )

    @patch("core.services.google_business_sync.requests.patch")
    def test_extra_dag_zonder_sluitingen_pusht_open_period(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        self._loc({"2026-12-23": {"from": "08:00", "until": "13:00"}})
        sync_special_hours(self.config)

        self.assertEqual(_special_periods(mock_patch), [OPEN_DEC23])

    @patch("core.services.google_business_sync.requests.patch")
    def test_geblokkeerde_extra_dag_blijft_dicht(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        self._loc({"2026-12-23": {"from": "08:00", "until": "13:00"}})
        _closure(self.tenant, date(2026, 12, 23), date(2026, 12, 23))
        sync_special_hours(self.config)

        self.assertEqual(_special_periods(mock_patch), [{"startDate": DEC23, "closed": True}])

    @patch("core.services.google_business_sync.requests.patch")
    def test_extra_dag_buiten_venster_of_periode_valt_weg(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        hours = {"from": "08:00", "until": "13:00"}
        self._loc(
            {
                "2026-11-14": hours,  # gisteren
                "2026-12-23": hours,  # binnen venster en periode
                "2027-01-06": hours,  # na available_until
                "2027-03-16": hours,  # dag 121, buiten het venster
            },
            available_until=date(2027, 1, 1),
        )
        sync_special_hours(self.config)

        self.assertEqual(_special_periods(mock_patch), [OPEN_DEC23])

    @patch("core.services.google_business_sync.requests.patch")
    def test_alleen_extra_dag_buiten_venster_geeft_geen_patch(self, mock_patch: MagicMock) -> None:
        self._loc({"2027-03-16": {"from": "08:00", "until": "13:00"}})
        sync_special_hours(self.config)
        mock_patch.assert_not_called()

    @patch("core.services.google_business_sync.requests.patch")
    def test_inline_trigger_pusht_extra_dag(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        location = self._loc({"2026-12-23": {"from": "08:00", "until": "13:00"}})
        sync_location_inline(self.tenant, location)

        self.assertEqual(_special_periods(mock_patch), [OPEN_DEC23])

    @patch("core.services.google_business_sync.requests.patch")
    def test_locatie_opslaan_pusht_extra_dag_naar_google(self, mock_patch: MagicMock) -> None:
        mock_patch.return_value = _ok_response()
        location = self._loc({})
        resp = self.client.post(
            reverse("core:settings_tab", kwargs={"tab": "locaties"}),
            {
                "action": "update",
                "location_id": str(location.pk),
                "name": location.name,
                "type": "shop",
                "is_active": "on",
                "extra_date": ["2026-12-23"],
                "extra_from": ["08:00"],
                "extra_until": ["13:00"],
            },
        )

        self.assertEqual(resp.status_code, 302)
        location.refresh_from_db()
        self.assertIn("2026-12-23", location.extra_open_days)
        self.assertEqual(_special_periods(mock_patch), [OPEN_DEC23])
