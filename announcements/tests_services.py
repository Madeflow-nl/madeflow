from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from announcements.constants import (
    CHANNEL_INVOICE,
    CHANNEL_TO_FIELD,
    CHANNEL_WEBSITE_BANNER,
)
from announcements.models import Announcement
from announcements.services import (
    MAX_BLOCKED_LOOKAHEAD,
    active_announcements_for,
    blocked_dates_for,
    blocking_period_end_for,
    customer_visible_closure_message_for,
)
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import PickupLocation


def _make(tenant, **overrides) -> Announcement:  # type: ignore[no-untyped-def]
    defaults: dict[str, object] = {
        "tenant": tenant,
        "title": "T",
        "body": "Body",
        "start_date": date(2026, 5, 10),
        "end_date": date(2026, 5, 20),
        "is_active": True,
        "show_on_website": True,
    }
    defaults.update(overrides)
    return Announcement.objects.create(**defaults)


class ActiveAnnouncementsForTests(MadeFlowTestCase):
    def test_active_returns_only_within_period(self) -> None:
        _make(self.tenant, start_date=date(2026, 5, 1), end_date=date(2026, 5, 9))
        in_period = _make(self.tenant, start_date=date(2026, 5, 10), end_date=date(2026, 5, 20))
        _make(self.tenant, start_date=date(2026, 5, 21), end_date=date(2026, 5, 30))

        qs = active_announcements_for(
            self.tenant, CHANNEL_WEBSITE_BANNER, on_date=date(2026, 5, 15)
        )

        self.assertEqual(list(qs), [in_period])

    def test_active_returns_only_active(self) -> None:
        active = _make(self.tenant)
        _make(self.tenant, is_active=False)

        qs = active_announcements_for(
            self.tenant, CHANNEL_WEBSITE_BANNER, on_date=date(2026, 5, 15)
        )

        self.assertEqual(list(qs), [active])

    def test_active_returns_only_matching_channel(self) -> None:
        website = _make(self.tenant, show_on_website=True, show_in_invoice=False)
        _make(self.tenant, show_on_website=False, show_in_invoice=True)

        qs = active_announcements_for(
            self.tenant, CHANNEL_WEBSITE_BANNER, on_date=date(2026, 5, 15)
        )

        self.assertEqual(list(qs), [website])

    def test_active_sorts_by_created_at_oldest_first(self) -> None:
        first = _make(self.tenant, title="Oudste")
        second = _make(self.tenant, title="Nieuwste")
        Announcement.objects.filter(pk=first.pk).update(
            created_at=datetime(2026, 5, 1, 8, 0, tzinfo=UTC)
        )
        Announcement.objects.filter(pk=second.pk).update(
            created_at=datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
        )

        qs = active_announcements_for(
            self.tenant, CHANNEL_WEBSITE_BANNER, on_date=date(2026, 5, 15)
        )

        self.assertEqual([a.pk for a in qs], [first.pk, second.pk])

    def test_active_with_explicit_on_date(self) -> None:
        _make(self.tenant, start_date=date(2026, 7, 14), end_date=date(2026, 7, 14))

        self.assertEqual(
            active_announcements_for(
                self.tenant, CHANNEL_WEBSITE_BANNER, on_date=date(2026, 7, 14)
            ).count(),
            1,
        )
        self.assertEqual(
            active_announcements_for(
                self.tenant, CHANNEL_WEBSITE_BANNER, on_date=date(2026, 7, 15)
            ).count(),
            0,
        )

    def test_invoice_channel_uses_invoice_field(self) -> None:
        _make(self.tenant, show_on_website=False, show_in_invoice=True)

        qs = active_announcements_for(self.tenant, CHANNEL_INVOICE, on_date=date(2026, 5, 15))

        self.assertEqual(qs.count(), 1)


WIN_START = date(2026, 12, 1)
WIN_END = date(2026, 12, 31)


def _closure(tenant, **overrides) -> Announcement:  # type: ignore[no-untyped-def]
    defaults: dict[str, object] = {
        "tenant": tenant,
        "title": "Sluiting",
        "body": "Dicht",
        "start_date": date(2026, 12, 25),
        "end_date": date(2026, 12, 26),
        "is_active": True,
        "blocks_orders": True,
    }
    defaults.update(overrides)
    return Announcement.objects.create(**defaults)


class BlockedDatesForTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.loc_a = PickupLocation.objects.create(tenant=self.tenant, name="Winkel A")
        self.loc_b = PickupLocation.objects.create(tenant=self.tenant, name="Markt B")

    def test_tenant_wide_closure_blocks_all_locations_and_none(self) -> None:
        _closure(self.tenant, body="Kerst dicht")  # geen pickup_locations = alle locaties
        for loc in (self.loc_a, self.loc_b, None):
            blocked = blocked_dates_for(self.tenant, loc, start=WIN_START, end=WIN_END)
            self.assertEqual(set(blocked), {date(2026, 12, 25), date(2026, 12, 26)})
            self.assertEqual(blocked[date(2026, 12, 25)], "Kerst dicht")

    def test_location_specific_closure_only_that_location(self) -> None:
        closure = _closure(self.tenant, body="A dicht")
        closure.pickup_locations.add(self.loc_a)

        self.assertEqual(
            set(blocked_dates_for(self.tenant, self.loc_a, start=WIN_START, end=WIN_END)),
            {date(2026, 12, 25), date(2026, 12, 26)},
        )
        self.assertEqual(
            blocked_dates_for(self.tenant, self.loc_b, start=WIN_START, end=WIN_END), {}
        )
        # location=None toont alleen tenant-brede sluitingen, niet locatie-specifieke.
        self.assertEqual(blocked_dates_for(self.tenant, None, start=WIN_START, end=WIN_END), {})

    def test_non_contiguous_closures(self) -> None:
        _closure(self.tenant, start_date=date(2026, 12, 5), end_date=date(2026, 12, 5))
        _closure(self.tenant, start_date=date(2026, 12, 10), end_date=date(2026, 12, 10))

        blocked = blocked_dates_for(self.tenant, None, start=WIN_START, end=WIN_END)

        self.assertEqual(set(blocked), {date(2026, 12, 5), date(2026, 12, 10)})

    def test_silent_closure_reason_is_gesloten(self) -> None:
        _closure(self.tenant, body="", show_on_website=False)  # stille sluiting, geen kanaal

        blocked = blocked_dates_for(self.tenant, None, start=WIN_START, end=WIN_END)

        self.assertEqual(blocked[date(2026, 12, 25)], "Gesloten")

    def test_non_blocking_and_inactive_ignored(self) -> None:
        _closure(self.tenant, blocks_orders=False)
        _closure(self.tenant, is_active=False)

        self.assertEqual(blocked_dates_for(self.tenant, None, start=WIN_START, end=WIN_END), {})

    def test_window_clamps_closure_range(self) -> None:
        _closure(self.tenant, start_date=date(2026, 12, 20), end_date=date(2026, 12, 31))

        blocked = blocked_dates_for(
            self.tenant, None, start=date(2026, 12, 25), end=date(2026, 12, 27)
        )

        self.assertEqual(set(blocked), {date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 27)})


class ActiveAnnouncementsForTenantIsolationTests(TwoTenantTestCase):
    def test_tenant_isolation(self) -> None:
        _make(self.tenant)
        _make(self.tenant)

        qs_a = active_announcements_for(
            self.tenant, CHANNEL_WEBSITE_BANNER, on_date=date(2026, 5, 15)
        )
        qs_b = active_announcements_for(
            self.other_tenant, CHANNEL_WEBSITE_BANNER, on_date=date(2026, 5, 15)
        )

        self.assertEqual(qs_a.count(), 2)
        self.assertEqual(qs_b.count(), 0)


class BlockingPeriodEndForTests(MadeFlowTestCase):
    def test_day_inside_closure_returns_end_date(self) -> None:
        _closure(self.tenant, start_date=date(2026, 7, 30), end_date=date(2026, 8, 19))

        self.assertEqual(
            blocking_period_end_for(self.tenant, None, date(2026, 8, 1)),
            date(2026, 8, 19),
        )

    def test_day_outside_closure_returns_none(self) -> None:
        _closure(self.tenant, start_date=date(2026, 7, 30), end_date=date(2026, 8, 19))

        self.assertIsNone(blocking_period_end_for(self.tenant, None, date(2026, 8, 20)))

    def test_overlapping_closures_return_furthest_end_date(self) -> None:
        _closure(self.tenant, start_date=date(2026, 7, 30), end_date=date(2026, 8, 5))
        _closure(self.tenant, start_date=date(2026, 8, 3), end_date=date(2026, 8, 19))

        self.assertEqual(
            blocking_period_end_for(self.tenant, None, date(2026, 8, 4)),
            date(2026, 8, 19),
        )

    def test_location_specific_closure_does_not_leak_to_other_location(self) -> None:
        location_a = PickupLocation.objects.create(tenant=self.tenant, name="A")
        location_b = PickupLocation.objects.create(tenant=self.tenant, name="B")
        closure = _closure(self.tenant, start_date=date(2026, 8, 1), end_date=date(2026, 8, 5))
        closure.pickup_locations.add(location_a)

        self.assertEqual(
            blocking_period_end_for(self.tenant, location_a, date(2026, 8, 3)),
            date(2026, 8, 5),
        )
        self.assertIsNone(blocking_period_end_for(self.tenant, location_b, date(2026, 8, 3)))
        self.assertIsNone(blocking_period_end_for(self.tenant, None, date(2026, 8, 3)))

    def test_non_blocking_and_inactive_are_ignored(self) -> None:
        _closure(
            self.tenant, start_date=date(2026, 8, 1), end_date=date(2026, 8, 5), blocks_orders=False
        )
        _closure(
            self.tenant, start_date=date(2026, 8, 1), end_date=date(2026, 8, 5), is_active=False
        )

        self.assertIsNone(blocking_period_end_for(self.tenant, None, date(2026, 8, 3)))

    def test_closure_beyond_lookahead_horizon_is_still_found(self) -> None:
        far = date(2026, 5, 15) + timedelta(days=MAX_BLOCKED_LOOKAHEAD + 30)
        _closure(self.tenant, start_date=far, end_date=far + timedelta(days=3))

        self.assertEqual(
            blocking_period_end_for(self.tenant, None, far + timedelta(days=1)),
            far + timedelta(days=3),
        )


class BlockingPeriodEndForTenantIsolationTests(TwoTenantTestCase):
    def test_closure_of_other_tenant_never_counts(self) -> None:
        _closure(self.tenant, start_date=date(2026, 8, 1), end_date=date(2026, 8, 5))

        self.assertEqual(
            blocking_period_end_for(self.tenant, None, date(2026, 8, 3)),
            date(2026, 8, 5),
        )
        self.assertIsNone(blocking_period_end_for(self.other_tenant, None, date(2026, 8, 3)))


class CustomerVisibleClosureMessageForTests(MadeFlowTestCase):
    """De lek-test: een stille sluiting mag zijn body nooit aan klanten geven."""

    def test_visible_closure_returns_the_bakers_own_text(self) -> None:
        _closure(
            self.tenant,
            body="Wij zijn met zomervakantie, tot 20 augustus.",
            show_on_website=True,
            start_date=date(2026, 8, 1),
            end_date=date(2026, 8, 19),
        )

        self.assertEqual(
            customer_visible_closure_message_for(self.tenant, None, date(2026, 8, 5)),
            "Wij zijn met zomervakantie, tot 20 augustus.",
        )

    def test_silent_closure_never_leaks_its_body(self) -> None:
        _closure(
            self.tenant,
            body="Intern: Jan is ziek, niemand kan bakken.",
            start_date=date(2026, 8, 1),
            end_date=date(2026, 8, 19),
        )  # geen enkel show_*-kanaal aan

        self.assertIsNone(customer_visible_closure_message_for(self.tenant, None, date(2026, 8, 5)))

    def test_any_customer_channel_makes_it_visible(self) -> None:
        for field in CHANNEL_TO_FIELD.values():
            with self.subTest(channel=field):
                Announcement.objects.all().delete()
                _closure(
                    self.tenant,
                    body="Gesloten wegens verbouwing.",
                    start_date=date(2026, 8, 1),
                    end_date=date(2026, 8, 19),
                    **{field: True},
                )

                self.assertEqual(
                    customer_visible_closure_message_for(self.tenant, None, date(2026, 8, 5)),
                    "Gesloten wegens verbouwing.",
                )

    def test_empty_body_falls_back_to_none(self) -> None:
        _closure(
            self.tenant,
            body="",
            show_on_website=True,
            start_date=date(2026, 8, 1),
            end_date=date(2026, 8, 19),
        )

        self.assertIsNone(customer_visible_closure_message_for(self.tenant, None, date(2026, 8, 5)))

    def test_open_day_returns_none(self) -> None:
        _closure(
            self.tenant,
            body="Zomersluiting.",
            show_on_website=True,
            start_date=date(2026, 8, 1),
            end_date=date(2026, 8, 19),
        )

        self.assertIsNone(
            customer_visible_closure_message_for(self.tenant, None, date(2026, 8, 20))
        )

    def test_closure_for_another_location_does_not_leak(self) -> None:
        location_a = PickupLocation.objects.create(tenant=self.tenant, name="A")
        location_b = PickupLocation.objects.create(tenant=self.tenant, name="B")
        closure = _closure(
            self.tenant,
            body="Filiaal A dicht.",
            show_on_website=True,
            start_date=date(2026, 8, 1),
            end_date=date(2026, 8, 19),
        )
        closure.pickup_locations.add(location_a)

        self.assertEqual(
            customer_visible_closure_message_for(self.tenant, location_a, date(2026, 8, 5)),
            "Filiaal A dicht.",
        )
        self.assertIsNone(
            customer_visible_closure_message_for(self.tenant, location_b, date(2026, 8, 5))
        )


class CustomerVisibleClosureMessageTenantIsolationTests(TwoTenantTestCase):
    def test_message_of_another_tenant_never_leaks(self) -> None:
        _closure(
            self.tenant,
            body="Zomersluiting bij ons.",
            show_on_website=True,
            start_date=date(2026, 8, 1),
            end_date=date(2026, 8, 19),
        )

        self.assertIsNone(
            customer_visible_closure_message_for(self.other_tenant, None, date(2026, 8, 5))
        )
