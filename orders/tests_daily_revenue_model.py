"""Tests for DailyRevenue model, Order.daily_revenue FK, and AccountingSyncLog extensions."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import IntegrityError
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import (
    AccountingSyncLog,
    DailyRevenue,
    Order,
    PickupLocation,
)


class DailyRevenueModelTests(MadeFlowTestCase):
    """Tests for DailyRevenue model creation and fields."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Centrum",
            type="shop",
        )

    def _create_daily_revenue(self, **kwargs: object) -> DailyRevenue:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "date": "2026-03-15",
            "location": self.location,
            "order_count": 12,
            "total_excl_vat": Decimal("890.00"),
            "total_vat": Decimal("80.10"),
            "total_incl_vat": Decimal("970.10"),
            "category_breakdown": [
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "890.00",
                    "tax": "80.10",
                },
            ],
            "vat_breakdown": [
                {"rate": "9.00", "base": "890.00", "amount": "80.10"},
            ],
            "payment_breakdown": [
                {"method": "mollie", "amount": "970.10"},
            ],
        }
        defaults.update(kwargs)
        return DailyRevenue.objects.create(**defaults)

    def test_create_daily_revenue(self) -> None:
        dr = self._create_daily_revenue()
        assert dr.pk is not None
        assert dr.tenant == self.tenant
        assert str(dr.date) == "2026-03-15"
        assert dr.location == self.location
        assert dr.is_correction is False
        assert dr.order_count == 12
        assert dr.total_excl_vat == Decimal("890.00")
        assert dr.total_vat == Decimal("80.10")
        assert dr.total_incl_vat == Decimal("970.10")
        assert dr.accounting_sync_status == "pending"
        assert dr.accounting_sync_attempts == 0

    def test_str_normal(self) -> None:
        dr = self._create_daily_revenue()
        assert str(dr) == "Dagomzet 2026-03-15 - Bakkerij Centrum"

    def test_str_correction(self) -> None:
        dr = self._create_daily_revenue(is_correction=True)
        assert str(dr) == "Correctie dagomzet 2026-03-15 - Bakkerij Centrum"

    def test_str_no_location(self) -> None:
        dr = self._create_daily_revenue(location=None)
        assert str(dr) == "Dagomzet 2026-03-15 - Overig"

    def test_unique_constraint_same_day_location(self) -> None:
        """Two non-correction records for same day+location should fail."""
        self._create_daily_revenue()
        with self.assertRaises(IntegrityError):
            self._create_daily_revenue()

    def test_unique_constraint_corrections_allowed(self) -> None:
        """Multiple correction records for same day+location should work."""
        self._create_daily_revenue()  # normal record
        dr1 = self._create_daily_revenue(is_correction=True)
        dr2 = self._create_daily_revenue(is_correction=True)
        assert dr1.pk != dr2.pk

    def test_unique_constraint_different_location(self) -> None:
        """Two non-correction records for same day but different location should work."""
        self._create_daily_revenue()
        other_loc = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt",
            type="market",
        )
        dr2 = self._create_daily_revenue(location=other_loc)
        assert dr2.pk is not None

    def test_null_location_allowed(self) -> None:
        """Records with location=None: SQL NULL != NULL, so constraint doesn't apply.
        Idempotency for NULL locations is handled by the generation service."""
        dr1 = self._create_daily_revenue(location=None)
        dr2 = self._create_daily_revenue(location=None, is_correction=True)
        assert dr1.pk != dr2.pk


class DailyRevenueSyncMethodTests(MadeFlowTestCase):
    """Tests for mark_synced, mark_sync_failed, reset_sync."""

    def setUp(self) -> None:
        super().setUp()
        self.dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )

    def test_mark_synced(self) -> None:
        self.dr.mark_synced("ext-123")
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "synced"
        assert self.dr.accounting_external_id == "ext-123"
        assert self.dr.accounting_synced_at is not None

    def test_mark_sync_failed(self) -> None:
        self.dr.mark_sync_failed()
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "failed"
        assert self.dr.accounting_sync_attempts == 1

    def test_mark_sync_failed_permanent_after_5(self) -> None:
        for _ in range(5):
            self.dr.mark_sync_failed()
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "failed_permanent"
        assert self.dr.accounting_sync_attempts == 5

    def test_reset_sync(self) -> None:
        self.dr.mark_sync_failed()
        self.dr.mark_sync_failed()
        self.dr.reset_sync()
        self.dr.refresh_from_db()
        assert self.dr.accounting_sync_status == "pending"
        assert self.dr.accounting_sync_attempts == 0


class DailyRevenueExportDictTests(MadeFlowTestCase):
    """Tests for to_export_dict() output format."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Centrum",
            type="shop",
        )

    def test_to_export_dict_normal(self) -> None:
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            location=self.location,
            order_count=12,
            total_excl_vat=Decimal("890.00"),
            total_vat=Decimal("80.10"),
            total_incl_vat=Decimal("970.10"),
            category_breakdown=[
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "890.00",
                    "tax": "80.10",
                }
            ],
            vat_breakdown=[{"rate": "9.00", "base": "890.00", "amount": "80.10"}],
            payment_breakdown=[{"method": "mollie", "amount": "970.10"}],
        )
        export = dr.to_export_dict()
        assert "MadeFlow" in export["description"]
        assert "12 bestellingen" in export["description"]
        assert "Bakkerij Centrum" in export["description"]
        assert export["date"] == "2026-03-15"
        assert export["is_correction"] is False
        assert export["total_excl_vat"] == "890.00"
        assert export["total_vat"] == "80.10"
        assert export["total_incl_vat"] == "970.10"
        assert export["currency"] == "EUR"
        assert len(export["category_breakdown"]) == 1
        assert len(export["vat_breakdown"]) == 1
        assert len(export["payment_breakdown"]) == 1

    def test_to_export_dict_correction(self) -> None:
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            location=self.location,
            is_correction=True,
            order_count=0,
            total_excl_vat=Decimal("-50.00"),
            total_vat=Decimal("-4.50"),
            total_incl_vat=Decimal("-54.50"),
        )
        export = dr.to_export_dict()
        assert "Correctie dagomzet MadeFlow" in export["description"]
        assert export["is_correction"] is True
        assert export["total_incl_vat"] == "-54.50"

    def test_to_export_dict_no_location(self) -> None:
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=3,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )
        export = dr.to_export_dict()
        assert "Overig" in export["description"]
        assert export["location"] == "Overig"


class OrderDailyRevenueFKTests(MadeFlowTestCase):
    """Tests for Order.daily_revenue FK."""

    def setUp(self) -> None:
        super().setUp()
        self.dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=1,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("109.00"),
            total_tax=Decimal("9.00"),
            payment_method="mollie",
        )

    def test_assign_daily_revenue_to_order(self) -> None:
        self.order.daily_revenue = self.dr
        self.order.save(update_fields=["daily_revenue"])
        self.order.refresh_from_db()
        assert self.order.daily_revenue == self.dr

    def test_order_daily_revenue_nullable(self) -> None:
        assert self.order.daily_revenue is None

    def test_daily_revenue_orders_reverse_relation(self) -> None:
        self.order.daily_revenue = self.dr
        self.order.save(update_fields=["daily_revenue"])
        assert self.order in self.dr.orders.all()

    def test_daily_revenue_delete_sets_null(self) -> None:
        self.order.daily_revenue = self.dr
        self.order.save(update_fields=["daily_revenue"])
        self.dr.delete()
        self.order.refresh_from_db()
        assert self.order.daily_revenue is None


class AccountingSyncLogRecordTypeTests(MadeFlowTestCase):
    """Tests for AccountingSyncLog.record_type and daily_revenue FK."""

    def test_default_record_type_is_invoice(self) -> None:
        log = AccountingSyncLog.objects.create(
            status="synced",
            provider="snelstart",
        )
        assert log.record_type == "invoice"

    def test_daily_revenue_record_type(self) -> None:
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=1,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )
        log = AccountingSyncLog.objects.create(
            daily_revenue=dr,
            record_type="daily_revenue",
            status="synced",
            provider="snelstart",
        )
        assert log.record_type == "daily_revenue"
        assert log.daily_revenue == dr
        assert log.invoice is None

    def test_sync_log_str_daily_revenue(self) -> None:
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=1,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )
        log = AccountingSyncLog.objects.create(
            daily_revenue=dr,
            record_type="daily_revenue",
            status="synced",
            provider="snelstart",
        )
        assert "Dagomzet 2026-03-15" in str(log)
