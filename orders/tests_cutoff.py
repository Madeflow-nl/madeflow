"""Pure-function tests voor `orders/services/cutoff.py::is_cutoff_passed`.

De helper neemt sinds COMMIT_3 de geresolvede `cutoff_time` + `order_cutoff_days`
als parameters; setUp configureert de tenant en de tests geven die velden door.
"""

from __future__ import annotations

from datetime import date, datetime, time

from core.test_base import MadeFlowTestCase
from orders.services.cutoff import is_cutoff_passed, is_pickup_date_too_early


class IsCutoffPassedTests(MadeFlowTestCase):
    """Cutoff-helper checkt of pickup_date nog beschikbaar is gegeven now + tenant-config."""

    def setUp(self) -> None:
        super().setUp()
        # Standaard tenant-config voor tests: cutoff 18:00, 1 dag van tevoren
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])

    def test_is_cutoff_passed_before_cutoff_time(self) -> None:
        """15:00 < 18:00 op de dag voor pickup: cutoff niet gepasseerd."""
        now = datetime(2026, 5, 15, 15, 0)
        pickup = date(2026, 5, 16)  # morgen, voldoet aan cutoff_days=1
        self.assertFalse(
            is_cutoff_passed(pickup, now, self.tenant.cutoff_time, self.tenant.order_cutoff_days)
        )

    def test_is_cutoff_passed_after_cutoff_time(self) -> None:
        """20:00 > 18:00 op de dag voor pickup: cutoff gepasseerd."""
        now = datetime(2026, 5, 15, 20, 0)
        pickup = date(2026, 5, 16)
        self.assertTrue(
            is_cutoff_passed(pickup, now, self.tenant.cutoff_time, self.tenant.order_cutoff_days)
        )

    def test_is_cutoff_passed_pickup_too_close(self) -> None:
        """Pickup morgen + order_cutoff_days=2 = gepasseerd ongeacht tijd."""
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["order_cutoff_days"])
        now = datetime(2026, 5, 15, 10, 0)
        pickup = date(2026, 5, 16)  # morgen, maar minimaal overmorgen vereist
        self.assertTrue(
            is_cutoff_passed(pickup, now, self.tenant.cutoff_time, self.tenant.order_cutoff_days)
        )

    def test_is_cutoff_passed_no_cutoff_configured(self) -> None:
        """Tenant zonder cutoff_time: helper returnt False (geen tijd-grens)."""
        self.tenant.cutoff_time = None
        self.tenant.save(update_fields=["cutoff_time"])
        now = datetime(2026, 5, 15, 23, 59)
        pickup = date(2026, 5, 16)
        self.assertFalse(
            is_cutoff_passed(pickup, now, self.tenant.cutoff_time, self.tenant.order_cutoff_days)
        )

    def test_is_cutoff_passed_pickup_date_far_future(self) -> None:
        """Pickup-datum 30 dagen vooruit is altijd OK."""
        now = datetime(2026, 5, 15, 23, 59)
        pickup = date(2026, 6, 14)
        self.assertFalse(
            is_cutoff_passed(pickup, now, self.tenant.cutoff_time, self.tenant.order_cutoff_days)
        )

    def test_is_cutoff_passed_pickup_in_past(self) -> None:
        """Pickup-datum in verleden = altijd cutoff verstreken."""
        now = datetime(2026, 5, 15, 10, 0)
        pickup = date(2026, 5, 10)
        self.assertTrue(
            is_cutoff_passed(pickup, now, self.tenant.cutoff_time, self.tenant.order_cutoff_days)
        )

    def test_is_cutoff_passed_pickup_date_none(self) -> None:
        """Bezorgorder zonder pickup_date (None): helper returnt False, geen TypeError."""
        now = datetime(2026, 5, 15, 23, 59)
        self.assertFalse(
            is_cutoff_passed(None, now, self.tenant.cutoff_time, self.tenant.order_cutoff_days)
        )


class IsPickupDateTooEarlyTests(MadeFlowTestCase):
    """Pure-function tests voor de product-besteltijd-floor (COMMIT_4)."""

    def test_no_product_min_uses_context_days(self) -> None:
        """Zonder product-ondergrens telt de context-besteltijd (hier 1 dag)."""
        now = datetime(2026, 5, 15, 10, 0)
        self.assertTrue(is_pickup_date_too_early(date(2026, 5, 15), now, None, 1, None))
        self.assertFalse(is_pickup_date_too_early(date(2026, 5, 16), now, None, 1, None))

    def test_product_min_extends_beyond_context(self) -> None:
        """Product-ondergrens 7 verlengt de context van 1 dag: pas over 7 dagen mag het."""
        now = datetime(2026, 5, 15, 10, 0)
        self.assertTrue(is_pickup_date_too_early(date(2026, 5, 20), now, None, 1, 7))  # +5
        self.assertFalse(is_pickup_date_too_early(date(2026, 5, 22), now, None, 1, 7))  # +7

    def test_product_min_never_shortens_context(self) -> None:
        """Product-ondergrens 2 onder context 5: context (5) blijft leidend (max)."""
        now = datetime(2026, 5, 15, 10, 0)
        self.assertTrue(is_pickup_date_too_early(date(2026, 5, 18), now, None, 5, 2))  # +3
        self.assertFalse(is_pickup_date_too_early(date(2026, 5, 20), now, None, 5, 2))  # +5

    def test_cutoff_time_shifts_one_day_after_cutoff(self) -> None:
        """Na de cutoff-tijd schuift de vroegste datum een dag op (gedeeld met is_cutoff_passed)."""
        cutoff = time(18, 0)
        after = datetime(2026, 5, 15, 20, 0)
        before = datetime(2026, 5, 15, 15, 0)
        # context 1, geen product-min: vroegste = morgen, na cutoff = overmorgen.
        self.assertTrue(is_pickup_date_too_early(date(2026, 5, 16), after, cutoff, 1, None))
        self.assertFalse(is_pickup_date_too_early(date(2026, 5, 16), before, cutoff, 1, None))

    def test_pickup_date_none_is_not_too_early(self) -> None:
        """Bezorgorder zonder pickup_date (None): geen ophaal-floor, dus niet 'te vroeg'."""
        now = datetime(2026, 5, 15, 10, 0)
        self.assertFalse(is_pickup_date_too_early(None, now, None, 1, None))
